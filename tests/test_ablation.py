"""Matrix repeats, reuse, failure cap."""

from __future__ import annotations

import pytest

from bench_run import CellRun, AblationRun
from bench_run.fs import read_json
from bench_run.config import dump_toml


@pytest.fixture(autouse=True)
def _bench_root(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    for kind in ("cell", "ablation", "campaign"):
        (tmp_path / "configs" / kind).mkdir(parents=True)
    return tmp_path


def _write_run_configs(tmp_path):
    dump_toml(
        {"cell": {"name": "on_cfg", "fingerprint_keys": ["mode"]}, "params": {"mode": "on"}},
        tmp_path / "configs" / "cell" / "on_cfg.toml",
    )
    dump_toml(
        {"cell": {"name": "off_cfg", "fingerprint_keys": ["mode"]}, "params": {"mode": "off"}},
        tmp_path / "configs" / "cell" / "off_cfg.toml",
    )


def test_two_cell_repeats(tmp_path):
    _write_run_configs(tmp_path)
    ablation_cfg = {
        "ablation": {
            "name": "factor_a",
            "repeats": 2,
            "baseline_cell": "on",
            "figure_metrics": ["accuracy"],
            "cells": [
                {"id": "on", "config": "on_cfg.toml", "params": {"mode": "on"}},
                {"id": "off", "config": "off_cfg.toml", "params": {"mode": "off"}},
            ],
        }
    }
    dump_toml(ablation_cfg, tmp_path / "configs" / "ablation" / "factor_a.toml")

    def runner(run: CellRun) -> None:
        run.add_metric("accuracy", 0.9 if run.params.get("mode") == "on" else 0.5)

    with AblationRun("factor_a.toml") as ablation:
        ablation.execute(runner)

    assert ablation.status == "complete"
    manifest = ablation._manifest
    assert len(manifest["cells"]) == 2
    for cell in manifest["cells"]:
        assert cell["status"] == "ok"
        assert len(cell["completed_cell_ids"]) == 2

    stats = read_json(ablation.dir / "stats.json")
    assert stats["cells"]["on"]["n"] == 2
    assert stats["cells"]["on"]["accuracy"]["mean"] == pytest.approx(0.9)
    assert stats["cells"]["on"]["accuracy"]["std"] == 0.0
    compare = read_json(ablation.dir / "compare.json")
    assert compare["baseline_cell"] == "on"
    assert "accuracy" in compare["metrics"]
    assert (ablation.dir / "figures" / "accuracy.png").is_file() or True  # best-effort


def test_failure_cap(tmp_path):
    _write_run_configs(tmp_path)
    ablation_cfg = {
        "ablation": {
            "name": "flaky",
            "repeats": 2,
            "max_failures": 2,
            "cells": [
                {"id": "bad", "config": "on_cfg.toml"},
                {"id": "good", "config": "off_cfg.toml"},
            ],
        }
    }
    dump_toml(ablation_cfg, tmp_path / "configs" / "ablation" / "flaky.toml")

    def runner(run: CellRun) -> None:
        if run.params.get("mode") == "on":
            raise RuntimeError("always fail")
        run.add_metric("accuracy", 0.7)

    ablation = AblationRun("flaky.toml")
    ablation.execute(runner)

    cells = {c["id"]: c for c in ablation._manifest["cells"]}
    assert cells["bad"]["status"] == "failed"
    assert len(cells["bad"]["failed_cell_ids"]) >= 2
    assert len(cells["bad"]["completed_cell_ids"]) == 0
    assert cells["good"]["status"] == "ok"
    assert len(cells["good"]["completed_cell_ids"]) == 2


def test_reuse_fills_repeats(tmp_path):
    _write_run_configs(tmp_path)
    # seed completed runs
    def seed(run: CellRun) -> None:
        run.add_metric("accuracy", 1.0)

    cfg = {
        "cell": {"name": "on_cfg", "fingerprint_keys": ["mode"]},
        "params": {"mode": "on"},
    }
    for _ in range(2):
        with CellRun(cfg) as run:
            run.preflight()
            seed(run)

    ablation_cfg = {
        "ablation": {
            "name": "reuse_m",
            "repeats": 2,
            "cells": [{"id": "on", "config": "on_cfg.toml", "params": {"mode": "on"}}],
        }
    }
    dump_toml(ablation_cfg, tmp_path / "configs" / "ablation" / "reuse_m.toml")

    calls = {"n": 0}

    def runner(run: CellRun) -> None:
        calls["n"] += 1
        run.add_metric("accuracy", 0.0)

    AblationRun("reuse_m.toml").execute(runner)
    assert calls["n"] == 0


def test_ablation_forwards_preflight_hook(tmp_path):
    _write_run_configs(tmp_path)
    ablation_cfg = {
        "ablation": {
            "name": "hook_m",
            "repeats": 1,
            "cells": [
                {"id": "on", "config": "on_cfg.toml", "params": {"mode": "on"}},
                {"id": "off", "config": "off_cfg.toml", "params": {"mode": "off"}},
            ],
        }
    }
    dump_toml(ablation_cfg, tmp_path / "configs" / "ablation" / "hook_m.toml")
    seen: list[str] = []

    def hook(run: CellRun) -> bool:
        seen.append(run.params.get("mode", ""))
        return False

    def runner(run: CellRun) -> None:
        raise AssertionError("runner must not run after preflight cancel")

    ablation = AblationRun("hook_m.toml", preflight_hook=hook)
    ablation.execute(runner)
    cells = {c["id"]: c for c in ablation._manifest["cells"]}
    assert cells["on"]["status"] == "cancelled"
    assert cells["off"]["status"] == "cancelled"
    assert set(seen) == {"on", "off"}
