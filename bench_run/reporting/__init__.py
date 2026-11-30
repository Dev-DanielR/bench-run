"""Post-run reports: stats, compare, figures (pure transforms)."""

from bench_run.reporting.compare import PREFERRED_FIGURE_METRICS, build_compare
from bench_run.reporting.figures import render_ablation_figures
from bench_run.reporting.ablation import build_ablation_reports, build_compare_and_figures
from bench_run.reporting.matrix import build_matrix_reports
from bench_run.reporting.stats import build_stats

__all__ = [
    "PREFERRED_FIGURE_METRICS",
    "build_stats",
    "build_compare",
    "render_ablation_figures",
    "build_ablation_reports",
    "build_compare_and_figures",
    "build_matrix_reports",
]
