"""Optional extras: figures hard-fail; core import without coord."""

from __future__ import annotations

import builtins
import sys

import pytest

from bench_run.extras import FIGURES_EXTRA_HINT
from bench_run.reporting.figures import render_ablation_figures


def test_import_core_without_loading_coord():
    """Fresh interpreter: core imports must not pull coord modules."""
    import subprocess

    script = """
import sys
import bench_run
from bench_run import CellRun, main
import bench_run.execution as execution
assert callable(main) and CellRun is not None
assert execution.local is not None
assert "bench_run.execution.worker" not in sys.modules
assert "bench_run.execution.server.coordinator" not in sys.modules
assert "bench_run.execution.server.app" not in sys.modules
print("ok")
"""
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "ok" in proc.stdout


def test_figures_missing_matplotlib(tmp_path, monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "matplotlib" or name.startswith("matplotlib."):
            raise ImportError("matplotlib denied for test")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(ImportError, match=r"bench-run\[figures\]") as ei:
        render_ablation_figures(
            {
                "metrics": ["accuracy"],
                "cells": {"c1": {"accuracy": {"mean": 0.5, "std": 0.0}}},
            },
        )
    assert FIGURES_EXTRA_HINT in str(ei.value)


def test_ablation_without_matplotlib_still_completes(tmp_path, monkeypatch):
    """Missing figures extra degrades: stats/compare written, status complete, error recorded."""
    import json

    from bench_run import AblationRun, CellRun
    from bench_run.config import dump_toml

    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    (tmp_path / "configs" / "ablation").mkdir(parents=True)
    dump_toml({"cell": {"name": "r1"}, "params": {"k": 1}}, tmp_path / "configs" / "cell" / "r1.toml")
    dump_toml(
        {
            "ablation": {
                "name": "nofig",
                "repeats": 2,
                "figure_metrics": ["accuracy"],
                "cells": [{"id": "c1", "config": "r1.toml"}],
            }
        },
        tmp_path / "configs" / "ablation" / "nofig.toml",
    )

    real_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "matplotlib" or name.startswith("matplotlib."):
            raise ImportError("matplotlib denied for test")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    def runner(run: CellRun) -> None:
        run.add_metric("accuracy", 0.5)

    ab = AblationRun("nofig.toml", log_to_console=False, tty_bar=False)
    ab.execute(runner)

    assert ab.status == "complete"
    meta = json.loads((ab.dir / "metadata.json").read_text())
    assert meta["status"] == "complete"
    assert meta["finished_at"]
    assert "bench-run[figures]" in meta["figures_error"]
    stats = json.loads((ab.dir / "stats.json").read_text())
    assert stats["cells"]["c1"]["accuracy"]["mean"] == 0.5
    compare = json.loads((ab.dir / "compare.json").read_text())
    assert compare["cells"]["c1"]["accuracy"]["mean"] == 0.5
    assert not (ab.dir / "figures").exists()
    assert "warning: figures skipped" in (ab.dir / "log.txt").read_text()


def test_build_reports_figures_errors_degrade_or_raise(monkeypatch):
    from bench_run.reporting.ablation import build_ablation_reports

    real_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "matplotlib" or name.startswith("matplotlib."):
            raise ImportError("matplotlib denied for test")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    metrics = {"c1": [{"accuracy": 0.5}]}
    with pytest.raises(ImportError):
        build_ablation_reports(metrics, baseline_cell="c1")
    errs: list[str] = []
    stats, compare, figs = build_ablation_reports(metrics, baseline_cell="c1", figures_errors=errs)
    assert figs == [] and errs and stats["cells"]["c1"]["accuracy"]["mean"] == 0.5
