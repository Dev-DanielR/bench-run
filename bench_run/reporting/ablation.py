"""Build ablation stats, compare, and figure bytes from cell metrics."""

from __future__ import annotations

from typing import Any

from bench_run.reporting.compare import build_compare
from bench_run.reporting.figures import render_ablation_figures
from bench_run.reporting.stats import build_stats


def build_ablation_reports(
    cell_metrics: dict[str, list[dict[str, Any]]],
    *,
    baseline_cell: str,
    figure_metrics: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[tuple[str, bytes]]]:
    """Build stats/compare/figures. Returns (stats, compare, figures)."""
    stats = build_stats(cell_metrics)
    compare = build_compare(
        stats,
        baseline_cell=baseline_cell,
        figure_metrics=figure_metrics,
    )
    figs = render_ablation_figures(compare)
    return stats, compare, figs


def build_compare_and_figures(
    stats: dict[str, Any],
    *,
    baseline_cell: str,
    figure_metrics: list[str] | None = None,
) -> tuple[dict[str, Any], list[tuple[str, bytes]]]:
    """Rebuild compare and figures from existing stats."""
    compare = build_compare(
        stats,
        baseline_cell=baseline_cell,
        figure_metrics=figure_metrics,
    )
    figs = render_ablation_figures(compare)
    return compare, figs
