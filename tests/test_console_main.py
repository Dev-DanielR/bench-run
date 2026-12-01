"""Console script --runner entry."""

from __future__ import annotations

from bench_run.config import dump_toml
from bench_run.main import console_main


def test_console_main_requires_runner(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    assert console_main(argv=[]) == 1


def test_console_main_runs_cell(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    dump_toml(
        {"cell": {"name": "baseline"}, "params": {}},
        tmp_path / "configs" / "cell" / "baseline.toml",
    )
    runner_mod = tmp_path / "my_runner.py"
    runner_mod.write_text(
        "def run(cell):\n    cell.add_metric('score', 1.0)\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    code = console_main(
        argv=[
            "--runner",
            "my_runner:run",
            "--config",
            "baseline",
            "--no-progress",
        ]
    )
    assert code == 0
    cells = list((tmp_path / "results" / "cell").iterdir())
    assert cells
