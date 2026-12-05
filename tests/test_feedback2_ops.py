"""FEEDBACK-2 ops: version, root origin, progress, results ls/status, stale heal, plan nudge."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from bench_run import CellRun
from bench_run.config import ConfigError, dump_toml, resolve_config_path, workspace_root_info
from bench_run.heartbeat import maybe_restore_running
from bench_run.main import main
from bench_run.results_cli import list_results, status_running
from bench_run.reuse import plan_run
from bench_run.version import __version__


@pytest.fixture(autouse=True)
def _root(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    return tmp_path


def test_workspace_root_info_env(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    root, origin = workspace_root_info()
    assert root == tmp_path.resolve()
    assert origin == "env"


def test_config_miss_mentions_root_origin(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    with pytest.raises(ConfigError, match="BENCH_RUN_ROOT"):
        resolve_config_path("missing_stem_xyz")


def test_cell_metadata_has_bench_run_version(tmp_path):
    with CellRun({"cell": {"name": "v"}, "params": {}}) as run:
        meta = json.loads((run.dir / "metadata.json").read_text(encoding="utf-8"))
        assert meta["bench_run_version"] == __version__
        run.add_metric("x", 1.0)


def test_cell_progress_writes_json(tmp_path):
    with CellRun({"cell": {"name": "p"}, "params": {}}, log_to_console=False) as run:
        run.progress(3, total=10, rate=1.5)
        prog = json.loads((run.dir / "progress.json").read_text(encoding="utf-8"))
        assert prog["step"] == 3
        assert prog["total"] == 10
        assert prog["fraction"] == 0.3
        assert prog["rate"] == 1.5
    # Heartbeat.stop removes progress.json on finalize
    assert not (run.dir / "progress.json").exists()


def test_maybe_restore_running_from_stale(tmp_path):
    d = tmp_path / "results" / "cell" / "x"
    d.mkdir(parents=True)
    (d / "metadata.json").write_text(
        json.dumps({"id": "x", "status": "stale", "updated_at": "2020-01-01T00:00:00Z"}),
        encoding="utf-8",
    )
    assert maybe_restore_running(d) is True
    meta = json.loads((d / "metadata.json").read_text(encoding="utf-8"))
    assert meta["status"] == "running"
    assert "stale_restored_at" in meta


def test_results_ls_and_status(tmp_path, monkeypatch, capsys):
    with CellRun({"cell": {"name": "live"}, "params": {}}, log_to_console=False) as run:
        run.progress(1, total=2)
        run.write_to_log("hello from run")
        rows = list_results(tmp_path, layer="cell", status="running")
        assert any(r["id"] == run.id for r in rows)
        st = status_running(tmp_path)
        assert any(r["id"] == run.id and r.get("progress") for r in st)

        def runner(_r):
            pass

        capsys.readouterr()
        code = main(runner, argv=["results", "ls", "--layer", "cell"])
        assert code == 0
        printed = json.loads(capsys.readouterr().out)
        assert any(r["status"] == "running" for r in printed)

        code = main(runner, argv=["status"])
        assert code == 0
        printed = json.loads(capsys.readouterr().out)
        assert any(r["id"] == run.id for r in printed)


def test_show_timing_from_ablation_child_cells(tmp_path):
    from bench_run.results_cli import show_result

    ab = tmp_path / "results" / "ablation" / "ab1"
    ab.mkdir(parents=True)
    (ab / "metadata.json").write_text(
        json.dumps({"id": "ab1", "layer": "ablation", "status": "complete"}),
        encoding="utf-8",
    )
    (ab / "manifest.json").write_text(
        json.dumps(
            {
                "cells": [
                    {"id": "c1", "completed_cell_ids": ["cell_a"], "target_repeats": 1},
                ]
            }
        ),
        encoding="utf-8",
    )
    cell = tmp_path / "results" / "cell" / "cell_a"
    cell.mkdir(parents=True)
    (cell / "metadata.json").write_text(
        json.dumps({"id": "cell_a", "layer": "cell", "status": "complete"}),
        encoding="utf-8",
    )
    (cell / "metrics.json").write_text(
        json.dumps({"cell": {"cpu_s": 10.0, "wall_s": 5.0, "accuracy": 0.9}}),
        encoding="utf-8",
    )
    out = show_result(tmp_path, "ab1")
    assert out["timing"]["cpu_s"] == 10.0
    assert out["timing"]["wall_s"] == 5.0
    assert out["timing"]["timing_note"] == "threaded"
    assert out["timing"]["n_samples"] == 1


def test_plan_run_abandoned_nudge(tmp_path, monkeypatch, capsys):
    dump_toml({"cell": {"name": "c"}, "params": {}}, tmp_path / "configs" / "cell" / "c.toml")
    orphan = tmp_path / "results" / "cell" / "orphan"
    orphan.mkdir(parents=True)
    (orphan / "metadata.json").write_text(
        json.dumps(
            {
                "id": "orphan",
                "layer": "cell",
                "status": "running",
                "updated_at": "2020-01-01T00:00:00Z",
                "created_at": "2020-01-01T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    out = plan_run("c.toml", root=tmp_path)
    assert out["abandoned_running"] >= 1
    err = capsys.readouterr().err
    assert "abandoned" in err
    assert "results gc --stale" in err
