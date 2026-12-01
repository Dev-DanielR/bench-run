"""Cross-stamp fingerprint archive, inbound inputs, enriched index."""

from __future__ import annotations

import json

import pytest

from bench_run.config import ConfigError
from bench_run.fingerprint import (
    combine_fingerprints,
    compute_cell_fingerprint,
    compute_fingerprint,
    compute_inbound_fingerprint,
)
from bench_run.layers.cell import CellRun
from bench_run.ledger.local import LocalFsLedger
from bench_run.reuse import coerce_fp_entries, normalize_reuse


def test_inputs_fp_changes_fingerprint():
    a = compute_fingerprint("stem", {"seed": 1}, ["seed"], inputs_fp="data:v1")
    b = compute_fingerprint("stem", {"seed": 1}, ["seed"], inputs_fp="data:v2")
    c = compute_fingerprint("stem", {"seed": 1}, ["seed"], inputs_fp="data:v1")
    d = compute_fingerprint("stem", {"seed": 1}, ["seed"])
    e = compute_fingerprint("stem", {"seed": 1}, ["seed"], inputs_fp="")
    assert a == c
    assert a != b
    assert a != d
    assert d == e


def test_empty_inbound_omitted():
    cell = compute_cell_fingerprint("stem", {"seed": 1}, ["seed"], code_ref="v1")
    assert compute_inbound_fingerprint() is None
    assert compute_inbound_fingerprint(inputs_fp="") is None
    assert compute_inbound_fingerprint(handoff={"params": {}, "artifacts": {}}) is None
    assert combine_fingerprints(cell, None) == cell
    assert compute_fingerprint("stem", {"seed": 1}, ["seed"], code_ref="v1") == cell


def test_prefer_rejected():
    with pytest.raises(ConfigError, match="on\\|off"):
        normalize_reuse("prefer")


def test_cross_stamp_reuse(tmp_path, monkeypatch):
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
    cell = CellRun(cfg, code_ref="v1")
    cell.fill_reuse(state)
    assert len(state["completed_cell_ids"]) == 1
    assert state["reused_cell_ids"]


def test_reuse_off_skips_archive(tmp_path, monkeypatch):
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
    cell = CellRun(cfg, code_ref="v1", reuse="off")
    cell.fill_reuse(state)
    assert state["completed_cell_ids"] == []


def _state() -> dict:
    return {
        "id": "baseline",
        "config_stem": "baseline",
        "status": "pending",
        "target_repeats": 1,
        "completed_cell_ids": [],
        "failed_cell_ids": [],
        "cancelled_cell_ids": [],
        "reused_cell_ids": [],
    }


def test_different_inputs_fp_misses_archive(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    cfg = {
        "cell": {"name": "baseline", "fingerprint_keys": ["seed"], "repeats": 1},
        "params": {"seed": 1},
    }

    def runner(run: CellRun) -> None:
        run.add_metric("score", 1.0)

    CellRun(cfg, code_ref="v1", inputs_fp="data:a").execute(runner)

    miss = _state()
    CellRun(cfg, code_ref="v1", inputs_fp="data:b", reuse="on").fill_reuse(miss)
    assert miss["completed_cell_ids"] == []

    hit = _state()
    CellRun(cfg, code_ref="v1", inputs_fp="data:a", reuse="on").fill_reuse(hit)
    assert len(hit["completed_cell_ids"]) == 1


def test_enriched_fp_index_on_complete(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    cfg = {
        "cell": {"name": "baseline", "fingerprint_keys": ["seed"], "repeats": 1},
        "params": {"seed": 1},
    }

    def runner(run: CellRun) -> None:
        run.add_metric("score", 1.0)

    cell = CellRun(cfg, code_ref="v1", inputs_fp="data:a")
    cell.execute(runner)
    fp = cell.fingerprint
    safe = fp[7:] if fp.startswith("sha256:") else fp
    safe = "".join(c if c.isalnum() else "_" for c in safe)[:128]
    doc_path = tmp_path / "results" / "_index" / "fingerprints" / safe / "cells.json"
    assert doc_path.is_file()
    doc = json.loads(doc_path.read_text(encoding="utf-8"))
    assert doc["fingerprint"] == fp
    assert "cells" in doc
    assert doc["cells"][0]["inputs_fp"] == "data:a"
    assert doc["cells"][0]["code_ref"] == "v1"
    assert doc["cells"][0]["cell_id"]
    assert doc["cells"][0].get("completed_at")


def test_legacy_cell_ids_index_loads(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    cfg = {
        "cell": {"name": "baseline", "fingerprint_keys": ["seed"], "repeats": 1},
        "params": {"seed": 1},
    }

    def runner(run: CellRun) -> None:
        run.add_metric("score", 1.0)

    cell = CellRun(cfg, code_ref="v1", inputs_fp="data:a")
    state = cell.execute(runner)
    fp = cell.fingerprint
    cid = (state.get("completed_cell_ids") or [None])[0]
    assert cid

    # Overwrite index with legacy shape
    safe = fp[7:] if fp.startswith("sha256:") else fp
    safe = "".join(c if c.isalnum() else "_" for c in safe)[:128]
    doc_path = tmp_path / "results" / "_index" / "fingerprints" / safe / "cells.json"
    doc_path.write_text(json.dumps({"cell_ids": [cid]}), encoding="utf-8")

    assert coerce_fp_entries({"cell_ids": [cid]})[0]["cell_id"] == cid

    led = LocalFsLedger(root=tmp_path)
    found = led.find_completed_cells(fp, limit=1)
    assert found == [cid]
