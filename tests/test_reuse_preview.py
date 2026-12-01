"""plan_run dry-run (cells + reuse hits + argv)."""

from __future__ import annotations

from bench_run.config import dump_toml
from bench_run.layers.cell import CellRun
from bench_run.reuse import plan_run


def test_plan_run_hit_and_miss(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    dump_toml(
        {"cell": {"name": "baseline", "fingerprint_keys": ["seed"]}, "params": {"seed": 1}},
        tmp_path / "configs" / "cell" / "baseline.toml",
    )

    def runner(run: CellRun) -> None:
        run.add_metric("score", 1.0)

    CellRun(
        {"cell": {"name": "baseline", "fingerprint_keys": ["seed"]}, "params": {"seed": 1}},
        code_ref="v1",
    ).execute(runner)

    hit = plan_run("baseline", root=tmp_path, code_ref="v1")
    assert hit["preview"]["summary"]["hits"] == 1
    assert hit["preview"]["cells"][0]["miss"] is False

    miss = plan_run("baseline", root=tmp_path, code_ref="v2")
    assert miss["preview"]["summary"]["misses"] == 1
    assert miss["preview"]["cells"][0]["miss"] is True

    planned = plan_run(
        "baseline", root=tmp_path, code_ref="v1", reuse="on", tags=["gpu", "big"]
    )
    assert planned["would_start"] is False
    assert "--config" in planned["argv"]
    assert "--tags" in planned["argv"]
    assert planned["argv"][planned["argv"].index("--tags") + 1] == "gpu,big"
    assert planned["preview"]["summary"]["hits"] == 1

    CellRun(
        {"cell": {"name": "baseline", "fingerprint_keys": ["seed"]}, "params": {"seed": 1}},
        code_ref="v1",
        inputs_fp="data:a",
        reuse="off",
    ).execute(runner)
    scoped_miss = plan_run(
        "baseline", root=tmp_path, code_ref="v1", inputs_fp="data:b", reuse="on"
    )
    assert scoped_miss["preview"]["summary"]["misses"] >= 1
    scoped_hit = plan_run(
        "baseline", root=tmp_path, code_ref="v1", inputs_fp="data:a", reuse="on"
    )
    assert scoped_hit["preview"]["summary"]["hits"] == 1
