"""Build ablation stats, compare, and figure bytes from cell metrics."""

from __future__ import annotations

from typing import Any

from bench_run.reporting.compare import build_compare
from bench_run.reporting.figures import FigureOptions, render_ablation_figures
from bench_run.reporting.stats import build_stats


def build_ablation_reports(
    cell_metrics: dict[str, list[dict[str, Any]]],
    *,
    baseline_cell: str,
    figure_metrics: list[str] | None = None,
    figure_options: FigureOptions | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[tuple[str, bytes]]]:
    """Build stats/compare/figures. Returns (stats, compare, figures)."""
    opts = figure_options or FigureOptions(metrics=list(figure_metrics or []))
    metrics = opts.metrics or list(figure_metrics or [])
    stats = build_stats(cell_metrics)
    compare = build_compare(
        stats,
        baseline_cell=baseline_cell,
        figure_metrics=metrics or None,
    )
    figs = render_ablation_figures(compare, opts)
    return stats, compare, figs


def build_compare_and_figures(
    stats: dict[str, Any],
    *,
    baseline_cell: str,
    figure_metrics: list[str] | None = None,
    figure_options: FigureOptions | None = None,
) -> tuple[dict[str, Any], list[tuple[str, bytes]]]:
    """Rebuild compare and figures from existing stats."""
    opts = figure_options or FigureOptions(metrics=list(figure_metrics or []))
    metrics = opts.metrics or list(figure_metrics or [])
    compare = build_compare(
        stats,
        baseline_cell=baseline_cell,
        figure_metrics=metrics or None,
    )
    figs = render_ablation_figures(compare, opts)
    return compare, figs
