"""Build matrix path-level stats, compare, and figure bytes."""

from __future__ import annotations

from typing import Any

from bench_run.reporting.compare import build_compare
from bench_run.reporting.figures import render_ablation_figures
from bench_run.reporting.stats import build_stats


def build_matrix_reports(
    path_metrics: dict[str, list[dict[str, Any]]],
    *,
    baseline_path: str,
    figure_metrics: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[tuple[str, bytes]]]:
    """Build path-level stats/compare/figures.

    ``path_metrics`` maps path id (e.g. ``a+c``) → list of tip-cell metric dicts.
    """
    stats = build_stats(path_metrics)
    compare = build_compare(
        stats,
        baseline_cell=baseline_path,
        figure_metrics=figure_metrics,
    )
    figs = render_ablation_figures(compare)
    return stats, compare, figs
