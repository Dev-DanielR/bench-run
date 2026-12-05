"""Reuse policy helpers and archive preview."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from bench_run.config import (
    ConfigError,
    cell_section,
    load_toml,
    resolve_code_ref,
    resolve_config_for_local,
    resolve_inputs_fp,
    workspace_root,
)
from bench_run.archive import apply_pin_flags
from bench_run.fingerprint import compute_fingerprint
from bench_run.ledger.local import LocalFsLedger

REUSE_VALUES = frozenset({"on", "off"})
REUSE_ENV = "BENCH_RUN_REUSE"


def normalize_reuse(value: Any | None) -> str:
    """Return ``on`` | ``off``. Default ``on``.

    - ``on``: archive consult by fingerprint match
    - ``off``: skip archive
    """
    if value is None or value == "":
        return "on"
    v = str(value).strip().lower()
    if v not in REUSE_VALUES:
        raise ConfigError(f"reuse must be on|off, got {value!r}")
    return v


def resolve_reuse(explicit: Any | None = None, config_value: Any | None = None) -> str:
    """Precedence: explicit arg → config → ``BENCH_RUN_REUSE`` → on."""
    if explicit is not None and explicit != "":
        return normalize_reuse(explicit)
    if config_value is not None and config_value != "":
        return normalize_reuse(config_value)
    env = os.environ.get(REUSE_ENV)
    if env is not None and str(env).strip():
        return normalize_reuse(env)
    return "on"


def reuse_enabled(policy: str | None) -> bool:
    return normalize_reuse(policy) != "off"


def coerce_fp_entries(raw: Any) -> list[dict[str, Any]]:
    """Normalize legacy ``cell_ids`` / bare lists into entry dicts."""
    if raw is None:
        return []
    if isinstance(raw, dict):
        if "cells" in raw:
            raw = raw.get("cells")
        elif "cell_ids" in raw:
            raw = raw.get("cell_ids")
        else:
            return []
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str):
            cid = item.strip()
            if cid:
                out.append({"cell_id": cid})
        elif isinstance(item, dict):
            cid = str(item.get("cell_id") or item.get("id") or "").strip()
            if not cid:
                continue
            entry = {
                "cell_id": cid,
                "result_rel": item.get("result_rel"),
                "code_ref": item.get("code_ref"),
                "inputs_fp": item.get("inputs_fp"),
                "completed_at": item.get("completed_at") or item.get("finished_at"),
            }
            apply_pin_flags(item, entry)
            out.append(entry)
    return out


def fp_entry_from_meta(
    meta: dict[str, Any],
    *,
    cell_id: str | None = None,
    result_rel: str | None = None,
) -> dict[str, Any]:
    """Build an enriched fingerprint-index entry from cell metadata."""
    cid = cell_id or str(meta.get("id") or meta.get("cell_id") or "").strip()
    return {
        "cell_id": cid,
        "result_rel": result_rel,
        "code_ref": meta.get("code_ref"),
        "inputs_fp": meta.get("inputs_fp"),
        "completed_at": meta.get("finished_at")
        or meta.get("completed_at")
        or meta.get("updated_at"),
    }


def select_fp_cell_ids(
    entries: list[dict[str, Any]],
    *,
    limit: int,
) -> list[str]:
    """Return cell ids from enriched fingerprint-index entries."""
    out: list[str] = []
    for entry in entries:
        cid = str(entry.get("cell_id") or "").strip()
        if not cid:
            continue
        out.append(cid)
        if len(out) >= limit:
            break
    return out


def _ablation_cell_plans(
    data: dict[str, Any],
    *,
    cell_ids: list[str] | None,
    code_ref: str | None,
    inputs_fp: str | None,
) -> list[dict[str, Any]]:
    msec = dict(data.get("ablation") or {})
    cells = list(msec.get("cells") or [])
    if cell_ids:
        want = set(cell_ids)
        cells = [c for c in cells if c.get("id") in want]
    plans: list[dict[str, Any]] = []
    for cell in cells:
        cfg_ref = cell.get("config")
        if cfg_ref is None:
            continue
        from bench_run.config import resolve_config_path

        path = resolve_config_path(cfg_ref)
        run_data = load_toml(path)
        params = dict(run_data.get("params") or {})
        params.update(dict(cell.get("params") or {}))
        keys = list(cell_section(run_data).get("fingerprint_keys") or [])
        fp = compute_fingerprint(
            path.stem, params, keys, code_ref=code_ref, inputs_fp=inputs_fp
        )
        plans.append(
            {
                "cell_id": cell.get("id"),
                "config_stem": path.stem,
                "fingerprint": fp,
                "layer": "ablation",
            }
        )
    return plans


def _cell_plan(
    data: dict[str, Any],
    stem: str,
    *,
    code_ref: str | None,
    inputs_fp: str | None,
) -> list[dict[str, Any]]:
    params = dict(data.get("params") or {})
    keys = list(cell_section(data).get("fingerprint_keys") or [])
    name = cell_section(data).get("name") or stem
    fp = compute_fingerprint(stem, params, keys, code_ref=code_ref, inputs_fp=inputs_fp)
    return [
        {
            "cell_id": name,
            "config_stem": stem,
            "fingerprint": fp,
            "layer": "cell",
        }
    ]


def _plan_cells(
    config: str | Path,
    *,
    root: Path | str | None = None,
    code_ref: str | None = None,
    inputs_fp: str | None = None,
    cell_ids: list[str] | None = None,
    phase_ids: list[str] | None = None,
    ledger: Any | None = None,
    limit_per_cell: int = 8,
    reuse: str | None = None,
) -> dict[str, Any]:
    """Plan cells for a config and report archive hits (engine for ``plan_run``).

    Matrix configs use a DAG dry-walk (``[cell_fp, inbound_fp]`` per node).
    Descendants of archive misses are ``inbound_unknown`` (counted in
    ``summary.unknown``, no ledger consult).

    ``reuse=off`` reports all planned cells as misses without consulting the archive.
    Hits are fingerprint matches (``inputs_fp`` is part of the fingerprint inbound half).
    """
    if root is not None:
        os.environ.setdefault("BENCH_RUN_ROOT", str(Path(root).resolve()))
    ws = Path(root).resolve() if root is not None else workspace_root()
    cref = resolve_code_ref(code_ref)
    ifp = resolve_inputs_fp(inputs_fp)
    policy = resolve_reuse(reuse)
    path, kind, data = resolve_config_for_local(str(config))
    led = ledger or LocalFsLedger(root=ws)

    cells_out: list[dict[str, Any]] = []
    hits = 0
    misses = 0
    unknowns = 0

    if kind == "matrix":
        from bench_run.layers.matrix import plan_matrix_nodes

        cells_out = plan_matrix_nodes(
            data,
            root=ws,
            code_ref=cref,
            inputs_fp=ifp,
            cell_ids=cell_ids,
            phase_ids=[str(p) for p in phase_ids] if phase_ids else None,
            ledger=led,
            limit_per_cell=limit_per_cell,
            reuse=policy,
        )
        for plan in cells_out:
            if plan.get("inbound_unknown"):
                unknowns += 1
                misses += 1
            elif plan.get("miss"):
                misses += 1
            else:
                hits += 1
        summary: dict[str, Any] = {
            "planned": len(cells_out),
            "hits": hits,
            "misses": misses,
            "unknown": unknowns,
            "matrix_preview": "dag",
        }
        return {
            "config": str(path),
            "kind": kind,
            "code_ref": cref,
            "inputs_fp": ifp,
            "reuse": policy,
            "cells": cells_out,
            "summary": summary,
        }

    plans: list[dict[str, Any]] = []
    if kind == "cell":
        plans = _cell_plan(data, path.stem, code_ref=cref, inputs_fp=ifp)
    elif kind == "ablation":
        plans = _ablation_cell_plans(
            data, cell_ids=cell_ids, code_ref=cref, inputs_fp=ifp
        )
    elif kind == "campaign":
        csec = dict(data.get("campaign") or {})
        phases = list(csec.get("phases") or [])
        if phase_ids:
            want = {str(p) for p in phase_ids}
            phases = [p for p in phases if str(p.get("id")) in want]
        from bench_run.config import resolve_ablation_config_path

        for ph in phases:
            aref = ph.get("ablation")
            if not aref:
                continue
            try:
                apath = resolve_ablation_config_path(aref)
            except ConfigError:
                apath = Path(aref)
                if not apath.is_absolute():
                    apath = ws / apath
            adata = load_toml(apath)
            sub = _ablation_cell_plans(
                adata, cell_ids=cell_ids, code_ref=cref, inputs_fp=ifp
            )
            for p in sub:
                p["phase_id"] = ph.get("id")
                p["layer"] = "campaign"
            plans.extend(sub)
    else:
        raise ConfigError(f"plan_run unsupported kind: {kind}")

    for plan in plans:
        fp = plan["fingerprint"]
        if not reuse_enabled(policy):
            found: list[str] = []
        else:
            found = list(led.find_completed_cells(fp, limit=limit_per_cell))
        hit = len(found) > 0
        if hit:
            hits += 1
        else:
            misses += 1
        cells_out.append(
            {
                **plan,
                "inputs_fp": ifp,
                "hits": len(found),
                "miss": not hit,
                "reused_ids": found,
            }
        )
    return {
        "config": str(path),
        "kind": kind,
        "code_ref": cref,
        "inputs_fp": ifp,
        "reuse": policy,
        "cells": cells_out,
        "summary": {"planned": len(cells_out), "hits": hits, "misses": misses},
    }


def plan_run(
    config: str | Path,
    *,
    root: Path | str | None = None,
    code_ref: str | None = None,
    inputs_fp: str | None = None,
    cell_ids: list[str] | None = None,
    phase_ids: list[str] | None = None,
    resume: str | None = None,
    name: str | None = None,
    reuse: str | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Dry-run plan: cell/DAG reuse indicators plus argv summary (does not start a job)."""
    preview = _plan_cells(
        config,
        root=root,
        code_ref=code_ref,
        inputs_fp=inputs_fp,
        cell_ids=cell_ids,
        phase_ids=phase_ids,
        reuse=reuse,
    )
    argv = ["--config", str(config)]
    if resume:
        argv.extend(["--resume", resume])
    if name:
        argv.extend(["--name", name])
    for cid in cell_ids or []:
        argv.extend(["--cell-id", cid])
    for pid in phase_ids or []:
        argv.extend(["--phase-id", pid])
    if code_ref:
        argv.extend(["--code-ref", code_ref])
    if inputs_fp:
        argv.extend(["--inputs-fp", inputs_fp])
    if reuse:
        argv.extend(["--reuse", normalize_reuse(reuse)])
    if tags:
        argv.extend(["--tags", ",".join(str(t) for t in tags)])
    ws = Path(root).resolve() if root is not None else workspace_root()
    abandoned = 0
    try:
        from bench_run.results_cli import count_abandoned_running

        abandoned = count_abandoned_running(ws)
    except Exception:
        abandoned = 0
    if abandoned:
        import sys

        print(
            f"note: {abandoned} running dir(s) look abandoned; "
            f"see `bench-run results gc --stale`",
            file=sys.stderr,
        )
    return {
        "preview": preview,
        "argv": argv,
        "would_start": False,
        "abandoned_running": abandoned,
    }
