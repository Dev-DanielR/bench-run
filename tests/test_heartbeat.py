"""Heartbeat sidecar: touched while running, removed on finish, GC-aware."""

from __future__ import annotations

import json
import os
import time
from datetime import timedelta
from pathlib import Path

import pytest

from bench_run import AblationRun, CellRun
from bench_run.config import dump_toml
from bench_run.heartbeat import HEARTBEAT_NAME, Heartbeat, heartbeat_interval
from bench_run.results_gc import list_stale_running


@pytest.fixture(autouse=True)
def _bench_root(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    monkeypatch.setenv("BENCH_RUN_HEARTBEAT_S", "0.05")
    monkeypatch.chdir(tmp_path)
    for kind in ("cell", "ablation"):
        (tmp_path / "configs" / kind).mkdir(parents=True)
    return tmp_path


def _wait_for(path: Path, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if path.is_file():
            return True
        time.sleep(0.01)
    return path.is_file()


def test_heartbeat_touches_and_stop_removes(tmp_path):
    hb = Heartbeat(lambda: tmp_path, interval_s=0.05)
    hb.start()
    assert _wait_for(tmp_path / HEARTBEAT_NAME)
    hb.stop()
    assert not (tmp_path / HEARTBEAT_NAME).exists()


def test_heartbeat_waits_for_dir_to_exist(tmp_path):
    late = tmp_path / "late"
    hb = Heartbeat(lambda: late, interval_s=0.05)
    hb.start()
    time.sleep(0.15)
    late.mkdir()
    assert _wait_for(late / HEARTBEAT_NAME)
    hb.stop()


def test_heartbeat_interval_env(monkeypatch):
    monkeypatch.setenv("BENCH_RUN_HEARTBEAT_S", "7")
    assert heartbeat_interval() == 7.0
    monkeypatch.setenv("BENCH_RUN_HEARTBEAT_S", "junk")
    assert heartbeat_interval() == 30.0
    monkeypatch.delenv("BENCH_RUN_HEARTBEAT_S")
    assert heartbeat_interval() == 30.0


def test_heartbeat_disabled_with_zero(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_HEARTBEAT_S", "0")
    cfg = {"cell": {"name": "hb"}, "params": {}}
    with CellRun(cfg) as run:
        time.sleep(0.1)
        assert not (run.dir / HEARTBEAT_NAME).exists()


def test_cell_heartbeat_while_running_removed_after(tmp_path):
    cfg = {"cell": {"name": "hb"}, "params": {}}
    with CellRun(cfg) as run:
        assert _wait_for(run.dir / HEARTBEAT_NAME)
        # Live run with an ancient updated_at must not be GC-eligible.
        meta_path = run.dir / "metadata.json"
        meta = json.loads(meta_path.read_text())
        meta["updated_at"] = "2020-01-01T00:00:00Z"
        meta_path.write_text(json.dumps(meta))
        assert list_stale_running(tmp_path, older_than=timedelta(hours=1)) == []
    assert run.status == "complete"
    assert not (run.dir / HEARTBEAT_NAME).exists()


def test_cell_failure_stops_heartbeat(tmp_path):
    cfg = {"cell": {"name": "hb"}, "params": {}}
    with pytest.raises(RuntimeError):
        with CellRun(cfg) as run:
            assert _wait_for(run.dir / HEARTBEAT_NAME)
            raise RuntimeError("boom")
    assert run.status == "failed"
    assert not (run.dir / HEARTBEAT_NAME).exists()


def test_ablation_heartbeat_during_execute(tmp_path):
    dump_toml({"cell": {"name": "r1"}, "params": {"k": 1}}, tmp_path / "configs" / "cell" / "r1.toml")
    dump_toml(
        {"ablation": {"name": "hb_ab", "repeats": 1, "cells": [{"id": "c1", "config": "r1.toml"}]}},
        tmp_path / "configs" / "ablation" / "hb_ab.toml",
    )
    seen: list[bool] = []
    ab = AblationRun("hb_ab.toml", log_to_console=False, tty_bar=False)

    def runner(run: CellRun) -> None:
        ab_dir = ab._dir
        assert ab_dir is not None
        seen.append(_wait_for(ab_dir / HEARTBEAT_NAME))
        seen.append(_wait_for(run.dir / HEARTBEAT_NAME))
        run.add_metric("accuracy", 0.5)

    ab.execute(runner)
    assert seen == [True, True]
    assert ab.status == "complete"
    assert not (ab.dir / HEARTBEAT_NAME).exists()


def _old_running(root: Path, name: str) -> Path:
    d = root / "results" / "ablation" / name
    d.mkdir(parents=True)
    (d / "metadata.json").write_text(
        json.dumps({"id": name, "layer": "ablation", "status": "running", "updated_at": "2020-01-01T00:00:00Z"})
    )
    return d


def test_gc_skips_dir_with_live_heartbeat(tmp_path):
    live = _old_running(tmp_path, "live")
    dead = _old_running(tmp_path, "dead")
    (live / HEARTBEAT_NAME).touch()  # fresh mtime: process is alive
    (dead / HEARTBEAT_NAME).touch()
    ancient = time.time() - 10 * 3600
    os.utime(dead / HEARTBEAT_NAME, (ancient, ancient))  # heartbeat stopped long ago

    victims = list_stale_running(tmp_path, older_than=timedelta(hours=1))
    assert [v["id"] for v in victims] == ["dead"]
