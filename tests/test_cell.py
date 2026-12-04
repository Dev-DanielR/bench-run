"""CellRun happy path, preflight cancel, execute repeats/retries, __exit__ finalize."""

from __future__ import annotations

import pytest

from bench_run import CellRun, PreflightCancel
from bench_run.fs import read_metadata, read_metrics


@pytest.fixture(autouse=True)
def _bench_root(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    return tmp_path



def test_run_happy_path(tmp_path):
    cfg = {
        "cell": {"name": "baseline", "fingerprint_keys": ["seed"]},
        "params": {"seed": 1},
    }
    with CellRun(cfg) as run:
        run.preflight()
        run.add_metric("accuracy", 0.8)
        run.write_output("out.txt", "hello")
        run.pin_artifact("out", "output/out.txt")
    assert run.status == "complete"
    meta = read_metadata(run.dir)
    assert meta["status"] == "complete"
    assert meta["fingerprint"].startswith("sha256:")
    assert meta["pins"]["out"] == "output/out.txt"
    assert meta["params"] == {"seed": 1}
    assert meta["fingerprint_keys"] == ["seed"]
    metrics = read_metrics(run.dir)
    assert metrics["cell"]["accuracy"] == 0.8
    assert isinstance(metrics["cell"]["cpu_s"], float)
    assert metrics["cell"]["cpu_s"] >= 0.0
    assert (run.dir / "output" / "out.txt").read_text() == "hello"
    assert (run.dir / "config.toml").is_file()


def test_runner_cpu_s_not_overwritten(tmp_path):
    cfg = {"cell": {"name": "cpu"}, "params": {}}
    with CellRun(cfg) as run:
        run.preflight()
        run.add_metric("cpu_s", 12.5)
    metrics = read_metrics(run.dir)
    assert metrics["cell"]["cpu_s"] == 12.5


def test_preflight_cancel_hook(tmp_path):
    cfg = {"cell": {"name": "c"}, "params": {}}

    def hook(run):
        return False

    with CellRun(cfg, preflight_hook=hook) as run:
        with pytest.raises(PreflightCancel):
            run.preflight()
    assert run.status == "cancelled"
    meta = read_metadata(run.dir)
    assert meta["status"] == "cancelled"


def test_preflight_cancel_exception(tmp_path):
    cfg = {"cell": {"name": "c"}, "params": {}}

    def hook(run):
        raise PreflightCancel("nope")

    with CellRun(cfg, preflight_hook=hook) as run:
        with pytest.raises(PreflightCancel):
            run.preflight()
    assert run.status == "cancelled"


def test_exit_completes_if_still_running(tmp_path):
    cfg = {"cell": {"name": "auto"}, "params": {}}
    with CellRun(cfg) as run:
        run.add_metric("x", 1)
    assert run.status == "complete"


def test_exit_fails_on_exception(tmp_path):
    cfg = {"cell": {"name": "boom"}, "params": {}}
    with pytest.raises(RuntimeError):
        with CellRun(cfg) as run:
            run.preflight()
            raise RuntimeError("boom")
    assert run.status == "failed"


def test_data_root_missing_cancels(tmp_path):
    cfg = {
        "cell": {"name": "d"},
        "data": {"root": "data/missing_dataset"},
        "params": {},
    }
    with CellRun(cfg) as run:
        with pytest.raises(PreflightCancel):
            run.preflight()
    assert run.status == "cancelled"


def test_execute_owns_repeats(tmp_path):
    cfg = {"cell": {"name": "rep", "fingerprint_keys": ["seed"]}, "params": {"seed": 1}}
    calls = {"n": 0}

    def runner(run: CellRun) -> None:
        calls["n"] += 1
        run.add_metric("accuracy", 0.5)

    state = CellRun(cfg, repeats=3).execute(runner)
    assert state["status"] == "ok"
    assert len(state["completed_cell_ids"]) == 3
    assert calls["n"] == 3


def test_execute_owns_max_failures(tmp_path):
    cfg = {"cell": {"name": "flaky"}, "params": {}}

    def runner(run: CellRun) -> None:
        raise RuntimeError("always")

    state = CellRun(cfg, repeats=3, max_failures=2).execute(runner)
    assert state["status"] == "failed"
    assert len(state["failed_cell_ids"]) == 2
    assert len(state["completed_cell_ids"]) == 0


def test_execute_reads_repeats_from_config(tmp_path):
    cfg = {"cell": {"name": "cfg_rep", "repeats": 2}, "params": {}}
    calls = {"n": 0}

    def runner(run: CellRun) -> None:
        calls["n"] += 1

    state = CellRun(cfg).execute(runner)
    assert calls["n"] == 2
    assert state["status"] == "ok"


def test_main_forwards_preflight_hook(tmp_path):
    from bench_run.config import dump_toml
    from bench_run.main import main

    dump_toml(
        {"cell": {"name": "hooked"}, "params": {}},
        tmp_path / "configs" / "cell" / "hooked.toml",
    )
    seen: list[str] = []

    def hook(run):
        seen.append(run.config_stem)
        return False

    def runner(run):
        raise AssertionError("runner must not run after preflight cancel")

    code = main(runner, ["--config", "hooked"], preflight_hook=hook)
    assert code == 3
    assert seen == ["hooked"]


def test_resume_records_cpu_s_for_resumed_segment(tmp_path):
    """Resumed runs get a fresh CPU timer; cpu_s is that segment's process CPU time."""
    first = CellRun({"cell": {"name": "rs"}, "params": {}})
    first.__enter__()
    first._heartbeat.stop()  # simulate the process dying: no finalize
    run_dir = first.dir
    assert read_metadata(run_dir)["status"] == "running"

    run = CellRun.resume(run_dir)
    assert run is not None
    run.add_metric("accuracy", 0.9)
    run.complete()
    metrics = read_metrics(run.dir)
    assert isinstance(metrics["cell"]["cpu_s"], float)
    assert metrics["cell"]["cpu_s"] >= 0.0
    assert read_metadata(run.dir)["status"] == "complete"
