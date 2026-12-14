"""Ablation compare.json from stats (baseline deltas + metric order)."""

from __future__ import annotations

from typing import Any

PREFERRED_FIGURE_METRICS = ["accuracy", "f1", "loss", "score"]

# Fields copied from stats into compare when present (mean drives delta).
_PASSTHROUGH = (
    "n",
    "n_missing",
    "reached_fraction",
    "censored",
    "mean",
    "std",
    "sem",
    "min",
    "max",
    "median",
    "q25",
    "q75",
    "ci95",
    "ci99",
    "ci95_boot",
    "ci99_boot",
    "mode",
    "counts",
    "kind",
    "values",
)


def build_compare(
    stats: dict[str, Any],
    *,
    baseline_cell: str,
    figure_metrics: list[str] | None = None,
) -> dict[str, Any]:
    cells = stats.get("cells") or {}
    metric_keys: set[str] = set()
    for cell_data in cells.values():
        for k, v in cell_data.items():
            if k == "n":
                continue
            if isinstance(v, dict) and (
                "mean" in v or "n" in v or "n_missing" in v or "kind" in v or "mode" in v
            ):
                metric_keys.add(k)

    ordered: list[str] = []
    pref = list(figure_metrics) if figure_metrics else []
    if not pref:
        pref = [m for m in PREFERRED_FIGURE_METRICS if m in metric_keys]
    for m in pref:
        if m in metric_keys and m not in ordered:
            ordered.append(m)
    for m in sorted(metric_keys):
        if m not in ordered:
            ordered.append(m)

    baseline = cells.get(baseline_cell) or {}
    out_cells: dict[str, Any] = {}
    structured_metrics: list[str] = []
    for cell_id, cell_data in cells.items():
        entry: dict[str, Any] = {}
        for m in ordered:
            raw = cell_data.get(m)
            if not isinstance(raw, dict):
                continue
            item: dict[str, Any] = {}
            for key in _PASSTHROUGH:
                if key in raw:
                    item[key] = raw[key]
            if "kind" in raw and m not in structured_metrics:
                structured_metrics.append(m)
            if "mean" in raw:
                mean = raw["mean"]
                b_raw = baseline.get(m)
                if isinstance(b_raw, dict) and "mean" in b_raw:
                    item["delta"] = mean - b_raw["mean"]
                else:
                    item["delta"] = mean
            if item:
                entry[m] = item
        out_cells[cell_id] = entry

    out: dict[str, Any] = {
        "baseline_cell": baseline_cell,
        "metrics": ordered,
        "cells": out_cells,
    }
    if structured_metrics:
        out["structured_metrics"] = structured_metrics
    return out
