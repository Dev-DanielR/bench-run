"""MatrixRun cartesian paths, prefix reuse, handoff, prune."""

from __future__ import annotations

from pathlib import Path

import pytest

from bench_run import CellRun, MatrixRun
from bench_run.config import dump_toml
from bench_run.fs import read_json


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


def test_product_expansion_and_prefix_reuse(tmp_path):
    _setup_configs(tmp_path)
    phase1_runs: list[str] = []
    phase2_params: list[dict] = []

    def runner(run: CellRun) -> None:
        parent = run.parent or {}
        cell_id = parent.get("cell_id")
        phase_id = str(parent.get("phase_id"))
        if phase_id == "1":
            phase1_runs.append(str(cell_id))
            score = 0.9 if run.params.get("mode_a") == "x" else 0.5
        else:
            phase2_params.append(dict(run.params))
            score = 0.8
        run.add_metric("accuracy", score)
        run.write_output("model.bin", b"weights-" + str(cell_id).encode())
        run.pin_artifact("model", "output/model.bin")

    matrix = MatrixRun("grid.toml")
    matrix.execute(runner)

    assert matrix.status == "complete"
    paths = read_json(matrix.dir / "paths.json")["paths"]
    assert len(paths) == 4
    assert {p["id"] for p in paths} == {"a+c", "a+d", "b+c", "b+d"}
    assert all(p["status"] == "ok" for p in paths)

    nodes = {n["id"]: n for n in matrix._manifest["nodes"]}
    # 2 roots + 4 children = 6 nodes
    assert len(nodes) == 6
    phase1_nodes = [n for n in nodes.values() if str(n["phase_id"]) == "1"]
    assert len(phase1_nodes) == 2
    # each phase-1 cell runs once (prefix reuse)
    assert sorted(phase1_runs) == ["a", "b"]

    # phase-2 sees handoff mode_a from parent
    assert phase2_params
    for p in phase2_params:
        assert p.get("mode_a") in ("x", "y")

    # handoff artifacts on disk under matrix handoff/
    handoff_dirs = list((matrix.dir / "handoff").iterdir()) if (matrix.dir / "handoff").is_dir() else []
    assert handoff_dirs


def test_phase1_fail_prunes_descendants(tmp_path):
    _setup_configs(tmp_path)

    def runner(run: CellRun) -> None:
        parent = run.parent or {}
        if str(parent.get("phase_id")) == "1" and parent.get("cell_id") == "a":
            raise RuntimeError("boom")
        run.add_metric("accuracy", 0.9)
        run.write_output("model.bin", b"weights")
        run.pin_artifact("model", "output/model.bin")

    matrix = MatrixRun("grid.toml")
    matrix.execute(runner)

    assert matrix.status == "failed"
    paths = {p["id"]: p for p in read_json(matrix.dir / "paths.json")["paths"]}
    assert paths["a+c"]["status"] == "failed"
    assert paths["a+d"]["status"] == "failed"
    assert paths["b+c"]["status"] == "ok"
    assert paths["b+d"]["status"] == "ok"

    nodes = list(matrix._manifest["nodes"])
    # no children under failed parent a
    a_children = [
        n for n in nodes if n.get("parent_id") and n["parent_id"].startswith("1__a__")
    ]
    assert a_children == []
    b_children = [
        n for n in nodes if n.get("parent_id") and n["parent_id"].startswith("1__b__")
    ]
    assert len(b_children) == 2


def test_preflight_cancel_marks_matrix_cancelled(tmp_path):
    _setup_configs(tmp_path)

    def hook(run: CellRun) -> bool:
        if (run.parent or {}).get("cell_id") == "a":
            return False
        return True

    def runner(run: CellRun) -> None:
        run.add_metric("accuracy", 0.9)
        run.write_output("model.bin", b"weights")
        run.pin_artifact("model", "output/model.bin")

    matrix = MatrixRun("grid.toml", preflight_hook=hook)
    matrix.execute(runner)

    assert matrix.status == "cancelled"
    paths = {p["id"]: p for p in read_json(matrix.dir / "paths.json")["paths"]}
    assert paths["a+c"]["status"] == "cancelled"
    assert paths["b+c"]["status"] == "ok"


def test_handoff_artifact_visible_to_phase2(tmp_path):
    _setup_configs(tmp_path)
    seen_bytes: list[bytes] = []

    def runner(run: CellRun) -> None:
        parent = run.parent or {}
        if str(parent.get("phase_id")) == "1":
            payload = b"from-" + str(parent.get("cell_id")).encode()
            run.add_metric("accuracy", 0.9)
            run.write_output("model.bin", payload)
            run.pin_artifact("model", "output/model.bin")
        else:
            path = run.handoff_artifacts.get("model")
            assert path is not None
            seen_bytes.append(Path(path).read_bytes())
            run.add_metric("accuracy", 0.8)
            run.write_output("model.bin", b"phase2")
            run.pin_artifact("model", "output/model.bin")

    matrix = MatrixRun("grid.toml")
    matrix.execute(runner)
    assert matrix.status == "complete"
    assert b"from-a" in seen_bytes
    assert b"from-b" in seen_bytes


def test_resume_skips_ok_nodes(tmp_path):
    _setup_configs(tmp_path)
    calls: list[str] = []

    def runner(run: CellRun) -> None:
        parent = run.parent or {}
        key = f"{parent.get('phase_id')}:{parent.get('cell_id')}"
        calls.append(key)
        run.add_metric("accuracy", 0.9)
        run.write_output("model.bin", b"weights")
        run.pin_artifact("model", "output/model.bin")

    matrix = MatrixRun("grid.toml")
    matrix.execute(runner)
    assert matrix.status == "complete"
    first_calls = list(calls)

    # resume complete → execute again should reuse ok nodes (fill_reuse / skip)
    resumed = MatrixRun.resume(matrix.dir)
    # force non-terminal so execute runs
    resumed._status = "running"
    calls.clear()
    resumed.execute(runner)
    # CellRun.execute still called but reuse fills without runner body when complete
    # nodes already ok → _run_node returns before execute; no new runner calls
    assert calls == []
    assert resumed.status == "complete"
    assert len(first_calls) == 6  # 2 + 4 node runs
