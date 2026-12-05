"""Recompute ablation stats/compare/figures when cells become terminal."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bench_run.fs import utc_now_iso
from bench_run.reporting.ablation import build_ablation_reports
from bench_run.reporting.figures import FigureOptions, resolve_figure_options


def load_cell_metrics_from_store(store: Any, cell_id: str) -> dict[str, Any]:
    """Load cell-level metrics dict via store Persistence."""
    try:
        path = store.cell_dir(cell_id)
        raw = store._get_json(path / "metrics.json")
        metrics = raw if isinstance(raw, dict) else {}
    except Exception:
        return {}
    return dict((metrics or {}).get("cell") or {})


def cell_is_terminal(cell: dict[str, Any], *, repeats: int, max_failures: int) -> bool:
    status = cell.get("status")
    if status in ("ok", "failed", "cancelled", "partial"):
        if status == "partial":
            return True
        return True
    if cell.get("cancelled_cell_ids"):
        return True
    if len(cell.get("completed_cell_ids") or []) >= repeats:
        return True
    if len(cell.get("failed_cell_ids") or []) >= max_failures:
        return True
    return False


def refresh_cell_status(cell: dict[str, Any], *, repeats: int, max_failures: int) -> None:
    if cell.get("cancelled_cell_ids") and cell.get("status") == "cancelled":
        return
    if cell.get("status") == "cancelled":
        return
    if len(cell.get("cancelled_cell_ids") or []) > 0 and cell.get("status") == "cancelled":
        return
    n_done = len(cell.get("completed_cell_ids") or [])
    n_fail = len(cell.get("failed_cell_ids") or [])
    if n_done >= repeats:
        cell["status"] = "ok"
    elif n_fail >= max_failures:
        cell["status"] = "failed"
    elif cell.get("cancelled_cell_ids"):
        cell["status"] = "cancelled"


def ablation_all_terminal(manifest: dict[str, Any]) -> bool:
    repeats = int(manifest.get("repeats") or 1)
    max_failures = int(manifest.get("max_failures") or repeats)
    cells = manifest.get("cells") or []
    if not cells:
        return True
    for cell in cells:
        refresh_cell_status(cell, repeats=repeats, max_failures=max_failures)
        if not cell_is_terminal(cell, repeats=repeats, max_failures=max_failures):
            if cell.get("status") in ("pending", "running"):
                return False
            if cell.get("status") not in ("ok", "failed", "cancelled", "partial"):
                return False
    return True


def build_ablation_aggregates(
    store: Any,
    ablation_id: str,
    manifest: dict[str, Any],
    *,
    figure_metrics: list[str] | None = None,
    figure_options: FigureOptions | None = None,
    figures_errors: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[tuple[str, bytes]]]:
    """Build stats/compare/figures (no FS writes). Returns (stats, compare, figures).

    ``figures_errors`` (a list) makes figure rendering degrade instead of raise.
    """
    cell_metrics: dict[str, list[dict[str, Any]]] = {}
    for cell in manifest.get("cells") or []:
        runs = []
        for rid in cell.get("completed_cell_ids") or []:
            runs.append(load_cell_metrics_from_store(store, rid))
        cell_metrics[cell["id"]] = runs

    baseline = manifest.get("baseline_cell") or (
        (manifest.get("cells") or [{}])[0].get("id") if manifest.get("cells") else ""
    )
    opts = figure_options
    stats_opts = None
    if opts is None:
        try:
            from bench_run.reporting.options import load_sealed_reporting_options

            mdir = store.ablation_dir(ablation_id)
            asec: dict[str, Any] = {}
            try:
                import tomllib

                raw = store.persistence.get(store._key(mdir / "config.toml"))
                cfg = tomllib.loads(raw.decode("utf-8"))
                asec = dict(cfg.get("ablation") or {})
            except Exception:
                pass
            rep = load_sealed_reporting_options(mdir, asec)
            opts = rep.figures
            stats_opts = rep.stats
            if figure_metrics:
                from dataclasses import replace

                opts = replace(opts, metrics=list(figure_metrics))
        except Exception:
            fig_m = list(figure_metrics or [])
            opts = resolve_figure_options(None, flat_metrics=fig_m or None)

    return build_ablation_reports(
        cell_metrics,
        baseline_cell=baseline or "",
        figure_options=opts,
        stats_options=stats_opts,
        figures_errors=figures_errors,
    )


def maybe_aggregate_ablation(store: Any, ablation_id: str) -> bool:
    """If all cells terminal, write aggregates and signal waiters. Returns True if terminal."""
    try:
        manifest = store.get_manifest(ablation_id)
    except KeyError:
        return False
    if not ablation_all_terminal(manifest):
        store.put_manifest(ablation_id, manifest)
        return False
    store.put_manifest(ablation_id, manifest)
    fig_errors: list[str] = []
    stats, compare, figs = build_ablation_aggregates(
        store, ablation_id, manifest, figures_errors=fig_errors
    )
    store.put_ablation_stats(ablation_id, stats)
    store.put_ablation_compare(ablation_id, compare)
    for name, png in figs:
        try:
            store.put_ablation_figure(ablation_id, name, png)
        except Exception:
            pass
    try:
        meta = store.get_layer_metadata(ablation_id)
        if meta.get("status") != "complete":
            meta["status"] = "complete"
            meta["finished_at"] = utc_now_iso()
            if fig_errors:
                meta["figures_error"] = "; ".join(fig_errors)
            store.put_layer_metadata(ablation_id, meta)
    except Exception:
        pass
    store.signal_ablation_terminal(ablation_id)
    return True
