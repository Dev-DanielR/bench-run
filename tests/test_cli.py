"""CLI arity and local ablation smoke."""

from __future__ import annotations

import sys

import pytest

from bench_run import CellRun, main
from bench_run.config import dump_toml
from bench_run.extras import COORD_EXTRA_HINT


@pytest.fixture(autouse=True)
def _bench_root(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    for kind in ("cell", "ablation", "campaign", "execution"):
        (tmp_path / "configs" / kind).mkdir(parents=True)
    return tmp_path


def test_bad_arity_no_config():
    def runner(run: CellRun) -> None:
        pass

    assert main(runner, argv=[]) == 1


def test_bad_arity_two_configs(tmp_path):
    dump_toml(
        {"cell": {"name": "a"}, "params": {}},
        tmp_path / "configs" / "cell" / "a.toml",
    )
    dump_toml(
        {"cell": {"name": "b"}, "params": {}},
        tmp_path / "configs" / "cell" / "b.toml",
    )

    def runner(run: CellRun) -> None:
        pass

    assert main(runner, argv=["--config", "a.toml", "--config", "b.toml"]) == 1


def test_role_worker_requires_url(tmp_path):
    dump_toml(
        {"worker": {}},
        tmp_path / "configs" / "execution" / "lab.toml",
    )

    def runner(run: CellRun) -> None:
        pass

    assert main(runner, argv=["--role", "worker", "--config", "lab.toml"]) == 1


def test_role_coordinator_requires_bind(tmp_path):
    dump_toml(
        {"coordinator": {"name": "lab"}},
        tmp_path / "configs" / "execution" / "lab.toml",
    )

    def runner(run: CellRun) -> None:
        pass

    assert main(runner, argv=["--role", "coordinator", "--config", "lab.toml"]) == 1


def test_role_worker_missing_coord_extra(tmp_path, monkeypatch, capsys):
    dump_toml(
        {"worker": {"url": "http://127.0.0.1:9"}},
        tmp_path / "configs" / "execution" / "lab.toml",
    )

    def _missing():
        print(f"error: {COORD_EXTRA_HINT}\n(no httpx)", file=sys.stderr)
        return None

    import importlib

    main_mod = importlib.import_module("bench_run.main")
    monkeypatch.setattr(main_mod, "_load_worker", _missing)

    def runner(run: CellRun) -> None:
        pass

    assert main(runner, argv=["--role", "worker", "--config", "lab.toml"]) == 1
    assert "bench-run[coord]" in capsys.readouterr().err


def test_local_ablation_smoke(tmp_path):
    dump_toml(
        {"cell": {"name": "r1"}, "params": {"k": 1}},
        tmp_path / "configs" / "cell" / "r1.toml",
    )
    dump_toml(
        {
            "ablation": {
                "name": "m1",
                "repeats": 1,
                "cells": [{"id": "c1", "config": "r1.toml"}],
            }
        },
        tmp_path / "configs" / "ablation" / "m1.toml",
    )

    def runner(run: CellRun) -> None:
        run.add_metric("accuracy", 0.42)

    code = main(runner, argv=["--config", "m1.toml", "--no-console-log"])
    assert code == 0


def test_local_cell_honours_repeats_and_repeat_index(tmp_path):
    dump_toml(
        {"cell": {"name": "rep", "repeats": 3}, "params": {"seed": 0}},
        tmp_path / "configs" / "cell" / "rep.toml",
    )
    seen: list[int] = []

    def runner(run: CellRun) -> None:
        seen.append(int((run.parent or {}).get("repeat_index", -1)))
        run.add_metric("accuracy", 0.5 + 0.01 * seen[-1])

    assert main(runner, argv=["--config", "rep.toml", "--no-console-log"]) == 0
    assert seen == [0, 1, 2]

    cell_dirs = list((tmp_path / "results" / "cell").iterdir())
    assert len(cell_dirs) == 3

    # Second launch should reuse all three (no new attempts).
    seen.clear()
    assert main(runner, argv=["--config", "rep.toml", "--no-console-log"]) == 0
    assert seen == []
    assert len(list((tmp_path / "results" / "cell").iterdir())) == 3
