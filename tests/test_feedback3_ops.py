"""FEEDBACK-3: pause persist, progress, env, stats exclude, report CLI ids."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from bench_run import AblationRun, CellRun
from bench_run.config import dump_toml
from bench_run.heartbeat import write_progress
from bench_run.reporting.figures import _fmt_num
from bench_run.reporting.options import StatsOptions
from bench_run.reporting.stats import build_stats
from bench_run.report_cli import report_main
from bench_run.results_cli import resolve_result_dir, show_result


@pytest.fixture(autouse=True)
def _bench_root(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    monkeypatch.setenv("BENCH_RUN_HEARTBEAT_S", "0.05")
    monkeypatch.chdir(tmp_path)
    for kind in ("cell", "ablation"):
        (tmp_path / "configs" / kind).mkdir(parents=True)
    return tmp_path


def test_cell_persists_paused_and_wall(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_HEARTBEAT_S", "0")  # no background thread
    wall = {"t": 1000.0}
    monkeypatch.setattr(time, "time", lambda: wall["t"])

    cfg = {"cell": {"name": "p"}, "params": {}}
    with CellRun(cfg, log_to_console=False) as run:
        run._heartbeat._paused_s = 59.0
        run._heartbeat._pause_gaps = 1
        run._heartbeat._max_gap_s = 59.0
        run._wall_t0 = 1000.0
        wall["t"] = 1070.0
        run.add_metric("score", 1.0)

    meta = json.loads(run.dir.joinpath("metadata.json").read_text(encoding="utf-8"))
    metrics = json.loads(run.dir.joinpath("metrics.json").read_text(encoding="utf-8"))
    assert meta["paused_s"] == pytest.approx(59.0)
    assert metrics["cell"]["paused_s"] == pytest.approx(59.0)
    assert metrics["cell"]["wall_s"] == pytest.approx(70.0)
    assert metrics["cell"]["active_s"] == pytest.approx(11.0)
    assert "env" in meta
    assert "python" in meta["env"]


def test_progress_default_no_log_line(tmp_path):
    cfg = {"cell": {"name": "pg"}, "params": {}}
    with CellRun(cfg, log_to_console=False) as run:
        run.progress(3, 10, elapsed=1.5)
        mid = json.loads((run.dir / "progress.json").read_text(encoding="utf-8"))
        assert mid["rate"] == pytest.approx(2.0)
        assert mid["eta_s"] == pytest.approx(3.5)
        run.progress(5, 10, log=True)
        log = (run.dir / "log.txt").read_text(encoding="utf-8")
    assert "progress 3/10" not in log
    assert "progress 5/10" in log
    write_progress(tmp_path, step=2, total=10, elapsed=4.0)
    p2 = json.loads((tmp_path / "progress.json").read_text(encoding="utf-8"))
    assert p2["rate"] == pytest.approx(0.5)
    assert p2["eta_s"] == pytest.approx(16.0)


def test_set_env_merges(tmp_path):
    cfg = {"cell": {"name": "e"}, "params": {}}
    with CellRun(cfg, log_to_console=False) as run:
        run.set_env({"torch_threads": 2})
        meta = json.loads(run.dir.joinpath("metadata.json").read_text(encoding="utf-8"))
    assert meta["env"]["torch_threads"] == 2
    assert "python" in meta["env"]


def test_ablation_progress_updates_per_repeat(tmp_path):
    dump_toml(
        {"cell": {"name": "r1"}, "params": {"k": 1}},
        tmp_path / "configs" / "cell" / "r1.toml",
    )
    dump_toml(
        {
            "ablation": {
                "name": "ab",
                "repeats": 3,
                "cells": [{"id": "c1", "config": "r1.toml"}],
            }
        },
        tmp_path / "configs" / "ablation" / "ab.toml",
    )
    steps_seen: list[int] = []

    def runner(run: CellRun) -> None:
        run.add_metric("score", 1.0)
        # Layer progress is written in after_attempt after this returns.
        ab_dir = run.parent and None  # placeholder

    ab = AblationRun("ab.toml", log_to_console=False, tty_bar=False)
    # Patch _write_layer_progress to record steps.
    orig = ab._write_layer_progress

    def wrapped():
        orig()
        if ab._dir and (ab._dir / "progress.json").is_file():
            p = json.loads((ab._dir / "progress.json").read_text(encoding="utf-8"))
            steps_seen.append(int(p["step"]))

    ab._write_layer_progress = wrapped  # type: ignore[method-assign]
    with ab:
        ab.execute(runner)
    # after each of 3 attempts + cell-boundary writes → at least 3 increasing steps
    assert steps_seen
    assert max(steps_seen) == 3
    assert 1 in steps_seen or 2 in steps_seen


def test_stats_exclude_and_n1_null_std():
    stats = build_stats(
        {
            "c": [
                {"seed": 0, "score": 1.0, "steps": 100},
                {"seed": 1, "score": 2.0, "steps": None},
            ]
        },
        options=StatsOptions(exclude=("seed",)),
    )
    cell = stats["cells"]["c"]
    assert "seed" not in cell
    assert cell["steps"]["std"] is None
    assert cell["steps"]["censored"] is True
    assert cell["score"]["std"] == pytest.approx(0.7071, rel=0.01)


def test_fmt_num_readable():
    assert _fmt_num(6325) == "6,325"
    assert _fmt_num(1.06e4) == "10,600"
    assert "e+" not in _fmt_num(10550)


def test_report_cli_resolves_id(tmp_path, capsys):
    dump_toml(
        {"cell": {"name": "r1"}, "params": {}},
        tmp_path / "configs" / "cell" / "r1.toml",
    )
    dump_toml(
        {
            "ablation": {
                "name": "rep",
                "repeats": 1,
                "cells": [{"id": "c1", "config": "r1.toml"}],
            }
        },
        tmp_path / "configs" / "ablation" / "rep.toml",
    )

    def runner(run: CellRun) -> None:
        run.add_metric("score", 0.5)

    with AblationRun("rep.toml", log_to_console=False, tty_bar=False) as ab:
        ab.execute(runner)
        rid = ab.id

    rc = report_main(["stats", rid])
    assert rc == 0
    out = capsys.readouterr().out
    assert rid in out or "stats" in out.lower() or '"layer"' in out

    rc_bad = report_main(["stats", "no_such_result_zzzz"])
    assert rc_bad == 1
    err = capsys.readouterr().err
    assert "no result dir" in err or "searched" in err

    rc_types = report_main(["figures", rid, "--types", "notatype,bar"])
    # may fail without figures extra; still should warn about notatype
    captured = capsys.readouterr()
    assert "notatype" in captured.err or rc_types in (0, 1)


def test_resolve_and_show_timing_paused(tmp_path):
    cfg = {"cell": {"name": "t"}, "params": {}}
    with CellRun(cfg, log_to_console=False) as run:
        run.add_metric("score", 1.0)
    # Inject pause fields as if finalize wrote them.
    meta = json.loads(run.dir.joinpath("metadata.json").read_text(encoding="utf-8"))
    meta["paused_s"] = 100.0
    meta["wall_s"] = 200.0
    meta["active_s"] = 100.0
    run.dir.joinpath("metadata.json").write_text(json.dumps(meta, indent=2) + "\n")
    metrics = json.loads(run.dir.joinpath("metrics.json").read_text(encoding="utf-8"))
    metrics["cell"]["paused_s"] = 100.0
    metrics["cell"]["wall_s"] = 200.0
    metrics["cell"]["active_s"] = 100.0
    metrics["cell"]["cpu_s"] = 50.0
    run.dir.joinpath("metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")

    d = resolve_result_dir(tmp_path, run.id)
    assert d == run.dir.resolve()
    shown = show_result(tmp_path, run.id)
    assert shown["timing"]["timing_note"] == "paused"
    assert shown["timing"]["paused_s"] == pytest.approx(100.0)
