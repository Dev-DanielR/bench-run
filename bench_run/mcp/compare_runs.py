"""Cross-result stats comparison (no disk writes)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bench_run.mcp.inspect import get_compare, get_stats, resolve_result_dir


def _cell_means(stats: dict[str, Any]) -> dict[str, dict[str, dict[str, float]]]:
    """cell_id → metric → {mean, std}."""
    cells = stats.get("cells") or {}
    out: dict[str, dict[str, dict[str, float]]] = {}
    for cid, data in cells.items():
        metrics: dict[str, dict[str, float]] = {}
        if not isinstance(data, dict):
            continue
        for k, v in data.items():
            if k == "n":
                continue
            if isinstance(v, dict) and "mean" in v:
                metrics[k] = {
                    "mean": float(v["mean"]),
                    "std": float(v.get("std") or 0.0),
                }
        out[str(cid)] = metrics
    return out


def compare_results(
    root: Path,
    a: str,
    b: str,
    *,
    baseline_cell: str | None = None,
) -> dict[str, Any]:
    """Align metrics from two result dirs' ``stats.json`` (prefer) or ``compare.json``."""
    da = resolve_result_dir(root, a)
    db = resolve_result_dir(root, b)
    sa = get_stats(root, str(da))
    sb = get_stats(root, str(db))
    source = "stats"
    if sa is None or sb is None:
        ca = get_compare(root, str(da))
        cb = get_compare(root, str(db))
        if ca is None or cb is None:
            raise FileNotFoundError(
                "both results need stats.json (or both compare.json) for compare_results"
            )
        # compare.json already has mean/std/delta vs its own baseline — use means only
        sa = {"cells": {cid: mets for cid, mets in (ca.get("cells") or {}).items()}}
        sb = {"cells": {cid: mets for cid, mets in (cb.get("cells") or {}).items()}}
        source = "compare"

    ma = _cell_means(sa)
    mb = _cell_means(sb)
    cell_ids = sorted(set(ma) | set(mb))
    metric_keys: set[str] = set()
    for m in ma.values():
        metric_keys.update(m)
    for m in mb.values():
        metric_keys.update(m)
    metrics = sorted(metric_keys)

    cells_out: dict[str, Any] = {}
    for cid in cell_ids:
        entry: dict[str, Any] = {}
        for met in metrics:
            va = ma.get(cid, {}).get(met)
            vb = mb.get(cid, {}).get(met)
            if va is None and vb is None:
                continue
            mean_a = va["mean"] if va else None
            mean_b = vb["mean"] if vb else None
            delta = None
            if mean_a is not None and mean_b is not None:
                delta = mean_b - mean_a
            entry[met] = {
                "a": va,
                "b": vb,
                "delta_b_minus_a": delta,
            }
        cells_out[cid] = entry

    out: dict[str, Any] = {
        "a": str(da),
        "b": str(db),
        "source": source,
        "metrics": metrics,
        "cells": cells_out,
    }
    if baseline_cell:
        out["baseline_cell"] = baseline_cell
        base = cells_out.get(baseline_cell) or {}
        out["vs_baseline_cell"] = baseline_cell
        # optional: deltas of each cell's b-mean vs baseline cell's b-mean
        rel: dict[str, Any] = {}
        for cid, entry in cells_out.items():
            rel_entry: dict[str, Any] = {}
            for met, vals in entry.items():
                b_mean = (vals.get("b") or {}).get("mean") if vals.get("b") else None
                base_b = (base.get(met) or {}).get("b")
                base_mean = base_b.get("mean") if base_b else None
                if b_mean is not None and base_mean is not None:
                    rel_entry[met] = b_mean - base_mean
            if rel_entry:
                rel[cid] = rel_entry
        out["b_delta_vs_baseline_cell"] = rel
    return out
