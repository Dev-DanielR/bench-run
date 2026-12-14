"""Rebuild stats/compare/figures for an ablation or matrix result dir."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from bench_run.config import load_toml, workspace_root
from bench_run.ledger.local import LocalFsLedger
from bench_run.reporting.ablation import build_ablation_reports
from bench_run.reporting.matrix import build_matrix_reports
from bench_run.reporting.options import (
    StatsOptions,
    load_sealed_reporting_options,
    reporting_toml_bytes,
)
from bench_run.fs import utc_now_iso


def _detect_layer(result_dir: Path) -> str:
    meta_path = result_dir / "metadata.json"
    if meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        layer = meta.get("layer")
        if layer in ("ablation", "matrix"):
            return str(layer)
    # path heuristic: .../results/ablation/<id>
    parts = [p.lower() for p in result_dir.resolve().parts]
    if "ablation" in parts:
        return "ablation"
    if "matrix" in parts:
        return "matrix"
    raise ValueError(f"not an ablation or matrix result dir: {result_dir}")


def _load_cell_metrics(ledger: LocalFsLedger, rid: str) -> dict[str, Any]:
    try:
        path = ledger.cell_dir(rid)
        m = ledger._get_json(path / "metrics.json")
    except Exception:
        return {}
    return dict((m or {}).get("cell") or {})


def _ablation_cell_metrics(ledger: LocalFsLedger, ablation_id: str) -> tuple[dict[str, list[dict[str, Any]]], str]:
    manifest = ledger.get_manifest(ablation_id)
    cell_metrics: dict[str, list[dict[str, Any]]] = {}
    for cell in manifest.get("cells") or []:
        runs = [_load_cell_metrics(ledger, rid) for rid in cell.get("completed_cell_ids") or []]
        cell_metrics[str(cell["id"])] = runs
    baseline = manifest.get("baseline_cell") or (
        (manifest.get("cells") or [{}])[0].get("id") if manifest.get("cells") else ""
    )
    return cell_metrics, str(baseline or "")


def _matrix_path_metrics(ledger: LocalFsLedger, matrix_id: str) -> tuple[dict[str, list[dict[str, Any]]], str]:
    paths = ledger.get_matrix_paths(matrix_id)
    path_metrics: dict[str, list[dict[str, Any]]] = {}
    for entry in paths.get("paths") or []:
        if entry.get("status") != "ok":
            continue
        tip = entry.get("tip_metrics")
        if isinstance(tip, dict) and tip:
            path_metrics[str(entry["id"])] = [tip]
    if not path_metrics:
        raise ValueError(f"matrix {matrix_id} has no tip metrics to aggregate")
    baseline = (paths.get("paths") or [{}])[0].get("id")
    if baseline not in path_metrics:
        baseline = next(iter(path_metrics))
    return path_metrics, str(baseline)


def rebuild_layer_reports(
    result_dir: str | Path,
    *,
    write: bool = True,
    do_stats: bool = True,
    do_figures: bool = True,
    types: list[str] | None = None,
    error: str | None = None,
    bootstrap: int | None = None,
    missing_values: dict[str, Any] | None = None,
    exclude: list[str] | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Rebuild derived reports. Never mutates attempt ``metrics.json``.

    Returns a summary dict (stats/compare keys present when built; figure names; errors).
    """
    d = Path(result_dir).resolve()
    if not d.is_dir():
        raise FileNotFoundError(d)
    layer = _detect_layer(d)
    meta = json.loads((d / "metadata.json").read_text(encoding="utf-8"))
    layer_id = str(meta["id"])

    ledger = LocalFsLedger(root=root) if root is not None else LocalFsLedger()
    if layer == "ablation":
        ledger.register_ablation_dir(layer_id, d)
    else:
        ledger.register_matrix_dir(layer_id, d)

    msec_key = "ablation" if layer == "ablation" else "matrix"
    msec: dict[str, Any] = {}
    try:
        cfg = load_toml(d / "config.toml")
        msec = dict(cfg.get(msec_key) or {})
    except Exception:
        pass
    reporting = load_sealed_reporting_options(d, msec)
    stats_opts = reporting.stats
    fig_opts = reporting.figures
    sealed_raw = dict(reporting.raw) if reporting.raw else {"stats": {}, "figures": {}}
    if bootstrap is not None or missing_values is not None or exclude is not None:
        merged_missing = dict(stats_opts.missing_values or {})
        if missing_values:
            merged_missing.update(missing_values)
        boot = max(0, int(bootstrap)) if bootstrap is not None else stats_opts.bootstrap
        excl = tuple(stats_opts.exclude or ())
        if exclude:
            excl = tuple(dict.fromkeys([*excl, *[str(x) for x in exclude]]))
        stats_opts = StatsOptions(
            fields=stats_opts.fields,
            bootstrap=boot,
            bootstrap_seed=stats_opts.bootstrap_seed,
            missing_values=merged_missing,
            metrics=stats_opts.metrics,
            exclude=excl,
        )
        # Seal CLI overrides into reporting.toml so next rebuild matches this invocation.
        stats_sec = dict(sealed_raw.get("stats") or {})
        if missing_values:
            mv = dict(stats_sec.get("missing_values") or {})
            mv.update(missing_values)
            stats_sec["missing_values"] = mv
        if bootstrap is not None:
            stats_sec["bootstrap"] = boot
        if exclude:
            stats_sec["exclude"] = list(excl)
        sealed_raw["stats"] = stats_sec
    if types is not None:
        fig_opts = replace(fig_opts, types=list(types))
        fig_sec = dict(sealed_raw.get("figures") or {})
        fig_sec["types"] = list(types)
        sealed_raw["figures"] = fig_sec
    if error is not None:
        fig_opts = replace(fig_opts, error=str(error))
        fig_sec = dict(sealed_raw.get("figures") or {})
        fig_sec["error"] = str(error)
        sealed_raw["figures"] = fig_sec

    fig_errors: list[str] = []
    summary: dict[str, Any] = {
        "dir": str(d),
        "layer": layer,
        "id": layer_id,
        "write": write,
        "figures": [],
        "errors": [],
    }

    from bench_run.reporting.compare import build_compare
    from bench_run.reporting.stats import build_stats

    if layer == "ablation":
        cell_metrics, baseline = _ablation_cell_metrics(ledger, layer_id)
        stats = build_stats(cell_metrics, options=stats_opts)
        compare = build_compare(
            stats,
            baseline_cell=baseline,
            figure_metrics=list(fig_opts.metrics) or None,
        )
        figs: list[tuple[str, bytes]] = []
        if do_figures:
            _, _, figs = build_ablation_reports(
                cell_metrics,
                baseline_cell=baseline,
                figure_options=fig_opts,
                stats_options=stats_opts,
                figures_errors=fig_errors,
            )
        if do_stats and write:
            ledger.put_ablation_stats(layer_id, stats)
            ledger.put_ablation_compare(layer_id, compare)
            ledger._put_bytes(d / "reporting.toml", reporting_toml_bytes(sealed_raw))
        if do_figures and write:
            for name, png in figs:
                try:
                    ledger.put_ablation_figure(layer_id, name, png)
                except Exception as exc:
                    fig_errors.append(f"{name}: {exc}")
        summary["stats"] = stats if do_stats else None
        summary["compare"] = compare if do_stats else None
        summary["figures"] = [n for n, _ in figs]
    else:
        path_metrics, baseline = _matrix_path_metrics(ledger, layer_id)
        stats = build_stats(path_metrics, options=stats_opts)
        compare = build_compare(
            stats,
            baseline_cell=baseline,
            figure_metrics=list(fig_opts.metrics) or None,
        )
        figs = []
        if do_figures:
            _, _, figs = build_matrix_reports(
                path_metrics,
                baseline_path=baseline,
                figure_options=fig_opts,
                stats_options=stats_opts,
                figures_errors=fig_errors,
            )
        if do_stats and write:
            ledger.put_matrix_stats(layer_id, stats)
            ledger.put_matrix_compare(layer_id, compare)
            ledger._put_bytes(d / "reporting.toml", reporting_toml_bytes(sealed_raw))
        if do_figures and write:
            for name, png in figs:
                try:
                    ledger.put_matrix_figure(layer_id, name, png)
                except Exception as exc:
                    fig_errors.append(f"{name}: {exc}")
        summary["stats"] = stats if do_stats else None
        summary["compare"] = compare if do_stats else None
        summary["figures"] = [n for n, _ in figs]

    if fig_errors:
        summary["errors"] = list(fig_errors)
        if write:
            try:
                meta = ledger.get_layer_metadata(layer_id)
                meta["figures_error"] = "; ".join(fig_errors)
                meta["updated_at"] = utc_now_iso()
                ledger.put_layer_metadata(layer_id, meta)
            except Exception:
                pass

    # drop bulky payloads from stdout summary when present
    if isinstance(summary.get("stats"), dict):
        summary["stats_cells"] = list((summary["stats"].get("cells") or {}).keys())
        del summary["stats"]
    if isinstance(summary.get("compare"), dict):
        summary["compare_metrics"] = list(summary["compare"].get("metrics") or [])
        del summary["compare"]
    return summary
