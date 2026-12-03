"""Ablation stats.json from per-cell run metrics."""

from __future__ import annotations

import math
import statistics
from typing import Any


def _is_numeric(v: Any) -> bool:
    if isinstance(v, bool):
        return True
    if isinstance(v, (int, float)):
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return False
        return True
    return False


def _as_float(v: Any) -> float:
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    return float(v)


def _is_metric_slot(v: Any) -> bool:
    """Numeric present value or explicit null (censored / missing)."""
    return v is None or _is_numeric(v)


def build_stats(cell_metrics: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Build stats.json structure from per-cell lists of metrics.run dicts.

    ``cell_metrics`` maps cell_id → list of ``metrics["cell"]`` dicts (one per completed run).

    Per metric, only finite numerics enter mean/std. ``None``, absent keys, and
    non-numeric values (including NaN/inf) count toward ``n_missing``. JSON
    ``null`` from ``run.add_metric(key, None)`` is the supported censored form;
    do not use sentinel numerics such as ``-1``.
    """
    cells_out: dict[str, Any] = {}
    for cell_id, runs in cell_metrics.items():
        n = len(runs)
        keys: set[str] = set()
        for r in runs:
            for k, v in r.items():
                if _is_metric_slot(v):
                    keys.add(k)
        cell_stats: dict[str, Any] = {"n": n}
        for key in sorted(keys):
            vals: list[float] = []
            n_missing = 0
            for r in runs:
                if key not in r or r[key] is None or not _is_numeric(r[key]):
                    n_missing += 1
                else:
                    vals.append(_as_float(r[key]))
            entry: dict[str, Any] = {"n": len(vals), "n_missing": n_missing}
            if vals:
                entry["mean"] = statistics.fmean(vals)
                entry["std"] = 0.0 if len(vals) < 2 else statistics.stdev(vals)
            cell_stats[key] = entry
        cells_out[cell_id] = cell_stats
    return {"cells": cells_out}
