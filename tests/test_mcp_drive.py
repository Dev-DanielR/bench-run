"""MCP argv builder and result discovery."""

from __future__ import annotations

import time
from pathlib import Path

from bench_run.mcp.drive import build_argv, discover_result_dir, config_stem


def test_build_argv_local():
    argv = build_argv(
        python="py",
        entry="run.py",
        config="factor_a.toml",
        name="x",
        cell_ids=["a"],
        no_progress=True,
    )
    assert argv[:4] == ["py", "run.py", "--config", "factor_a.toml"]
    assert "--name" in argv and "x" in argv
    assert "--cell-id" in argv and "a" in argv
    assert "--no-progress" in argv


def test_build_argv_coordinator():
    argv = build_argv(
        python="py",
        entry="run.py",
        role="coordinator",
        execution_config="lab.toml",
        experiment_config="factor_a.toml",
        until_done=True,
    )
    assert argv[2:6] == ["--role", "coordinator", "--config", "lab.toml"]
    assert "--config" in argv[6:] and "factor_a.toml" in argv
    assert "--until-done" in argv


def test_discover_result_dir(tmp_path: Path):
    layer = tmp_path / "results" / "ablation"
    layer.mkdir(parents=True)
    d = layer / "20260101_120000_factor_a"
    d.mkdir()
    # bump mtime to now
    now = time.time()
    Path(d).touch()
    out = discover_result_dir(
        tmp_path,
        started_at=now - 5,
        config="configs/ablation/factor_a.toml",
        layer_hint="ablation",
    )
    assert out["result_dir"]
    assert "factor_a" in out["result_dir"]


def test_config_stem():
    assert config_stem("configs/cell/baseline.toml") == "baseline"
    assert config_stem("x.toml", name="n") == "n"
