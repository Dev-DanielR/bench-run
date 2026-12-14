"""Ablation stats.json from per-cell run metrics."""

from __future__ import annotations

import math
import random
import statistics
from typing import Any

from bench_run.reporting.kinds import (
    is_categorical,
    is_numeric_scalar,
    is_structured,
    structured_kind,
)
from bench_run.reporting.options import DEFAULT_STATS_FIELDS, StatsOptions, resolve_stats_options

_Z95 = 1.959963984540054
_Z99 = 2.5758293035489004


def _is_metric_slot(v: Any) -> bool:
    """Present scalar, categorical, structured, or explicit null."""
    if v is None:
        return True
    if is_structured(v):
        return True
    if is_categorical(v):
        return True
    return is_numeric_scalar(v)


def _as_float(v: Any) -> float:
    return float(v)


def _quantiles(vals: list[float]) -> dict[str, float]:
    out: dict[str, float] = {}
    if not vals:
        return out
    out["min"] = min(vals)
    out["max"] = max(vals)
    out["median"] = statistics.median(vals)
    if len(vals) >= 2:
        try:
            qs = statistics.quantiles(vals, n=4, method="inclusive")
            out["q25"] = qs[0]
            out["q75"] = qs[2]
        except statistics.StatisticsError:
            pass
    return out


def _ci(mean: float, sem: float, z: float) -> dict[str, float]:
    return {"lo": mean - z * sem, "hi": mean + z * sem}


def _bootstrap_ci(
    vals: list[float],
    *,
    n_boot: int,
    seed: int,
    alpha: float,
) -> dict[str, float] | None:
    if len(vals) < 2 or n_boot <= 0:
        return None
    rng = random.Random(seed)
    means: list[float] = []
    n = len(vals)
    for i in range(n_boot):
        sample = [vals[rng.randrange(n)] for _ in range(n)]
        means.append(statistics.fmean(sample))
    means.sort()
    lo_i = max(0, int(math.floor(alpha / 2 * n_boot)))
    hi_i = min(n_boot - 1, int(math.ceil((1 - alpha / 2) * n_boot)) - 1)
    return {"lo": means[lo_i], "hi": means[hi_i]}


def _filter_fields(entry: dict[str, Any], opts: StatsOptions) -> dict[str, Any]:
    if opts.include_all_fields:
        return entry
    keep = {
        "n",
        "n_missing",
        "reached_fraction",
        "censored",
        "kind",
        "mode",
        "counts",
        "values",
    }
    keep.update(opts.fields)
    if "ci95_boot" in entry and opts.bootstrap > 0:
        keep.add("ci95_boot")
    if "ci99_boot" in entry and opts.bootstrap > 0:
        keep.add("ci99_boot")
    return {k: v for k, v in entry.items() if k in keep}


def _is_declared_missing(key: str, value: Any, missing_values: dict[str, Any]) -> bool:
    """True when ``value`` matches a reporting ``missing_values`` sentinel for ``key``."""
    if key not in missing_values:
        return False
    sentinel = missing_values[key]
    if value is None:
        return sentinel is None
    if isinstance(value, bool) or isinstance(sentinel, bool):
        return value == sentinel
    if isinstance(value, (int, float)) and isinstance(sentinel, (int, float)):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return False
        return float(value) == float(sentinel)
    return value == sentinel


def _with_reached(entry: dict[str, Any]) -> dict[str, Any]:
    n = int(entry.get("n") or 0)
    n_missing = int(entry.get("n_missing") or 0)
    total = n + n_missing
    if total > 0:
        entry["reached_fraction"] = n / total
    if n_missing > 0:
        entry["censored"] = True
    return entry


def _numeric_entry(vals: list[float], n_missing: int, opts: StatsOptions) -> dict[str, Any]:
    entry: dict[str, Any] = {"n": len(vals), "n_missing": n_missing}
    _with_reached(entry)
    if not vals:
        return _filter_fields(entry, opts)
    mean = statistics.fmean(vals)
    entry["mean"] = mean
    entry.update(_quantiles(vals))
    if len(vals) < 2:
        # n=1: mean is defined; dispersion is not — avoid fake std=0.0.
        entry["std"] = None
        entry["sem"] = None
        return _filter_fields(entry, opts)
    std = statistics.stdev(vals)
    sem = std / math.sqrt(len(vals))
    entry["std"] = std
    entry["sem"] = sem
    entry["ci95"] = _ci(mean, sem, _Z95)
    entry["ci99"] = _ci(mean, sem, _Z99)
    if opts.bootstrap > 0:
        b95 = _bootstrap_ci(vals, n_boot=opts.bootstrap, seed=opts.bootstrap_seed, alpha=0.05)
        b99 = _bootstrap_ci(
            vals, n_boot=opts.bootstrap, seed=opts.bootstrap_seed + 1, alpha=0.01
        )
        if b95:
            entry["ci95_boot"] = b95
        if b99:
            entry["ci99_boot"] = b99
    return _filter_fields(entry, opts)


def _categorical_entry(vals: list[Any], n_missing: int, opts: StatsOptions) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for v in vals:
        key = str(v)
        counts[key] = counts.get(key, 0) + 1
    mode = max(counts, key=counts.get) if counts else None  # type: ignore[arg-type]
    entry: dict[str, Any] = {
        "n": len(vals),
        "n_missing": n_missing,
        "counts": counts,
    }
    _with_reached(entry)
    if mode is not None:
        entry["mode"] = mode
    return _filter_fields(entry, opts)


def _structured_entry(values: list[dict[str, Any]], n_missing: int, kind: str) -> dict[str, Any]:
    entry = {
        "n": len(values),
        "n_missing": n_missing,
        "kind": kind,
        "values": values,
    }
    return _with_reached(entry)


def build_stats(
    cell_metrics: dict[str, list[dict[str, Any]]],
    *,
    options: StatsOptions | None = None,
) -> dict[str, Any]:
    """Build stats.json structure from per-cell lists of metrics.run dicts.

    ``cell_metrics`` maps cell_id → list of ``metrics["cell"]`` dicts (one per completed run).

    Per metric, only finite numerics enter mean/std. ``None``, absent keys, and
    non-numeric values (including NaN/inf) count toward ``n_missing`` for numeric
    keys. JSON ``null`` is the supported censored form. Values matching
    ``options.missing_values[key]`` (int/float tolerant) are also missing.
    Structured ``{kind:...}`` values are collected under ``values`` (not mean'd).
    bool/str get mode+counts. Each metric entry includes ``reached_fraction``.
    """
    opts = options or StatsOptions()
    missing_values = dict(opts.missing_values or {})
    exclude = set(opts.exclude or ())
    allow = set(opts.metrics) if opts.metrics else None
    cells_out: dict[str, Any] = {}
    for cell_id, runs in cell_metrics.items():
        n = len(runs)
        keys: set[str] = set()
        for r in runs:
            for k, v in r.items():
                if allow is not None and k not in allow:
                    continue
                if k in exclude:
                    continue
                if _is_metric_slot(v) or _is_declared_missing(k, v, missing_values):
                    keys.add(k)
        cell_stats: dict[str, Any] = {"n": n}
        for key in sorted(keys):
            numeric_vals: list[float] = []
            cat_vals: list[Any] = []
            struct_vals: list[dict[str, Any]] = []
            struct_kind: str | None = None
            n_missing = 0
            saw_numeric = False
            saw_cat = False
            saw_struct = False
            for r in runs:
                if key not in r or r[key] is None:
                    n_missing += 1
                    continue
                v = r[key]
                if _is_declared_missing(key, v, missing_values):
                    n_missing += 1
                    continue
                if is_structured(v):
                    saw_struct = True
                    sk = structured_kind(v) or "unknown"
                    if struct_kind is None:
                        struct_kind = sk
                    struct_vals.append(dict(v))
                elif is_categorical(v):
                    saw_cat = True
                    cat_vals.append(v)
                elif is_numeric_scalar(v):
                    saw_numeric = True
                    numeric_vals.append(_as_float(v))
                else:
                    n_missing += 1
            if saw_struct and not saw_numeric and not saw_cat:
                cell_stats[key] = _structured_entry(struct_vals, n_missing, struct_kind or "unknown")
            elif saw_cat and not saw_numeric:
                cell_stats[key] = _categorical_entry(cat_vals, n_missing, opts)
            else:
                # numeric (or mixed → prefer numeric finite values)
                cell_stats[key] = _numeric_entry(numeric_vals, n_missing, opts)
        cells_out[cell_id] = cell_stats
    return {"cells": cells_out}


# re-export for callers
__all__ = ["build_stats", "StatsOptions", "resolve_stats_options", "DEFAULT_STATS_FIELDS"]
