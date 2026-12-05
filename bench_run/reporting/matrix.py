"""Build matrix path-level stats, compare, and figure bytes."""

from __future__ import annotations

from typing import Any

from bench_run.reporting.compare import build_compare
from bench_run.reporting.figures import FigureOptions, render_ablation_figures_safe
from bench_run.reporting.options import StatsOptions
from bench_run.reporting.stats import build_stats


def build_matrix_reports(
    path_metrics: dict[str, list[dict[str, Any]]],
    *,
    baseline_path: str,
    figure_metrics: list[str] | None = None,
    figure_options: FigureOptions | None = None,
    stats_options: StatsOptions | None = None,
    figures_errors: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[tuple[str, bytes]]]:
    """Build path-level stats/compare/figures.

    ``path_metrics`` maps path id (e.g. ``a+c``) → list of tip-cell metric dicts.
    """
    opts = figure_options or FigureOptions(metrics=list(figure_metrics or []))
    metrics = opts.metrics or list(figure_metrics or [])
    stats = build_stats(path_metrics, options=stats_options)
    compare = build_compare(
        stats,
        baseline_cell=baseline_path,
        figure_metrics=metrics or None,
    )
    figs = render_ablation_figures_safe(
        compare, opts, figures_errors, cell_metrics=path_metrics
    )
    return stats, compare, figs
