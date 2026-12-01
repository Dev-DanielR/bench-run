"""Matrix plan_run DAG dry-walk."""

from __future__ import annotations

import pytest

from bench_run import CellRun, MatrixRun
from bench_run.config import dump_toml
from bench_run.reuse import plan_run


@pytest.fixture(autouse=True)
def _bench_root(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    for kind in ("cell", "ablation", "campaign", "matrix"):
        (tmp_path / "configs" / kind).mkdir(parents=True)
    return tmp_path


def _setup_configs(tmp_path):
    dump_toml(
        {
            "cell": {"name": "cell_a", "fingerprint_keys": ["mode_a", "mode_b"]},
            "params": {"mode_a": "x", "mode_b": "keep"},
        },
        tmp_path / "configs" / "cell" / "cell_a.toml",
    )
    dump_toml(
        {
            "cell": {"name": "cell_b", "fingerprint_keys": ["mode_a", "mode_b"]},
            "params": {"mode_a": "y", "mode_b": "keep"},
        },
        tmp_path / "configs" / "cell" / "cell_b.toml",
    )
    dump_toml(
        {
            "ablation": {
                "name": "stage1",
                "repeats": 1,
                "cells": [
                    {"id": "a", "config": "cell_a.toml", "params": {"mode_a": "x"}},
                    {"id": "b", "config": "cell_b.toml", "params": {"mode_a": "y"}},
                ],
            }
        },
        tmp_path / "configs" / "ablation" / "stage1.toml",
    )
    dump_toml(
        {
            "ablation": {
                "name": "stage2",
                "repeats": 1,
                "cells": [
                    {"id": "c", "config": "cell_a.toml", "params": {"stage": 2}},
                    {"id": "d", "config": "cell_b.toml", "params": {"stage": 2}},
                ],
            }
        },
        tmp_path / "configs" / "ablation" / "stage2.toml",
    )
    dump_toml(
        {
            "matrix": {
                "name": "grid",
                "repeats": 1,
                "figure_metrics": ["accuracy"],
                "phases": [
                    {
                        "id": 1,
                        "name": "stage_a",
                        "ablation": "stage1.toml",
                        "handoff_keys": ["mode_a"],
                    },
                    {
                        "id": 2,
                        "name": "stage_b",
                        "ablation": "stage2.toml",
                        "handoff_keys": ["mode_a"],
                    },
                ],
            }
        },
        tmp_path / "configs" / "matrix" / "grid.toml",
    )


def _runner(run: CellRun) -> None:
    parent = run.parent or {}
    cell_id = parent.get("cell_id")
    phase_id = str(parent.get("phase_id"))
    if phase_id == "1":
        score = 0.9 if run.params.get("mode_a") == "x" else 0.5
    else:
        score = 0.8
    run.add_metric("accuracy", score)
    run.write_output("model.bin", b"weights-" + str(cell_id).encode())
    run.pin_artifact("model", "output/model.bin")


def test_matrix_preview_cold_marks_descendants_unknown(tmp_path):
    _setup_configs(tmp_path)
    out = plan_run("grid", root=tmp_path, code_ref="v1")["preview"]
    assert out["kind"] == "matrix"
    assert out["summary"]["matrix_preview"] == "dag"
    assert out["summary"]["planned"] == 6  # 2 roots + 4 children
    phase1 = [c for c in out["cells"] if str(c["phase_id"]) == "1"]
    phase2 = [c for c in out["cells"] if str(c["phase_id"]) == "2"]
    assert len(phase1) == 2
    assert len(phase2) == 4
    assert all(c["miss"] and not c.get("inbound_unknown") for c in phase1)
    assert all(c.get("inbound_unknown") for c in phase2)
    assert out["summary"]["unknown"] == 4
    assert out["summary"]["hits"] == 0


def test_matrix_preview_matches_execute_archive(tmp_path):
    _setup_configs(tmp_path)
    matrix = MatrixRun("grid.toml", code_ref="v1")
    matrix.execute(_runner)
    assert matrix.status == "complete"

    out = plan_run("grid", root=tmp_path, code_ref="v1")["preview"]
    assert out["summary"]["matrix_preview"] == "dag"
    assert out["summary"]["unknown"] == 0
    assert out["summary"]["hits"] == out["summary"]["planned"]
    assert all(not c["miss"] for c in out["cells"])
    assert all(not c.get("inbound_unknown") for c in out["cells"])

    # node fingerprints from execute must appear as preview hits
    exec_fps = {n["fingerprint"] for n in matrix._manifest["nodes"]}
    preview_fps = {c["fingerprint"] for c in out["cells"]}
    assert exec_fps == preview_fps
