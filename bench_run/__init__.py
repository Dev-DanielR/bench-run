"""bench-run: TOML-driven experiment harness."""

from bench_run.config import (
    persistence_root,
    resolve_campaign_config_path,
    resolve_config_path,
    resolve_ablation_config_path,
    resolve_matrix_config_path,
    workspace_root,
)
from bench_run.layers import CampaignRun, CellRun, AblationRun, MatrixRun, PreflightCancel
from bench_run.main import main
from bench_run.version import __version__

__all__ = [
    "CellRun",
    "AblationRun",
    "CampaignRun",
    "MatrixRun",
    "main",
    "PreflightCancel",
    "resolve_config_path",
    "resolve_ablation_config_path",
    "resolve_campaign_config_path",
    "resolve_matrix_config_path",
    "workspace_root",
    "persistence_root",
    "__version__",
]
