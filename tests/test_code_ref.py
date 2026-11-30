"""code_ref folded into fingerprints and metadata."""

from __future__ import annotations

from bench_run.fingerprint import compute_fingerprint
from bench_run.layers.cell import CellRun


def test_fingerprint_includes_code_ref():
    a = compute_fingerprint("stem", {"seed": 1}, ["seed"], code_ref="abc")
    b = compute_fingerprint("stem", {"seed": 1}, ["seed"], code_ref="xyz")
    c = compute_fingerprint("stem", {"seed": 1}, ["seed"], code_ref="abc")
    d = compute_fingerprint("stem", {"seed": 1}, ["seed"])
    assert a != b
    assert a == c
    assert a != d


def test_cellrun_metadata_stores_code_ref(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    cfg = {
        "cell": {"name": "baseline", "fingerprint_keys": ["seed"]},
        "params": {"seed": 1},
    }

    def runner(run: CellRun) -> None:
        run.add_metric("score", 1.0)

    with CellRun(cfg, code_ref="commit:deadbeef") as run:
        assert run.code_ref == "commit:deadbeef"
        runner(run)
    meta = (tmp_path / "results" / "cell").iterdir()
    # find the stamp dir
    dirs = list((tmp_path / "results" / "cell").iterdir())
    assert dirs
    import json

    metadata = json.loads((dirs[0] / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["code_ref"] == "commit:deadbeef"
    assert metadata["fingerprint"] == run.fingerprint


def test_code_ref_misses_reuse(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    cfg = {
        "cell": {"name": "baseline", "fingerprint_keys": ["seed"], "repeats": 1},
        "params": {"seed": 1},
    }

    def runner(run: CellRun) -> None:
        run.add_metric("score", 1.0)

    CellRun(cfg, code_ref="v1").execute(runner)
    state = {
        "id": "baseline",
        "config_stem": "baseline",
        "status": "pending",
        "target_repeats": 1,
        "completed_cell_ids": [],
        "failed_cell_ids": [],
        "cancelled_cell_ids": [],
        "reused_cell_ids": [],
    }
    # different code_ref → no reuse
    cell_b = CellRun(cfg, code_ref="v2")
    cell_b.fill_reuse(state)
    assert state["completed_cell_ids"] == []

    # same code_ref → reuse
    cell_c = CellRun(cfg, code_ref="v1")
    cell_c.fill_reuse(state)
    assert len(state["completed_cell_ids"]) == 1
