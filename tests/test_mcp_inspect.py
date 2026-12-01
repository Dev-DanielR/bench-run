"""MCP inspect + compare_results helpers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bench_run.mcp.compare_runs import compare_results
from bench_run.mcp.inspect import (
    get_log,
    get_result,
    list_configs,
    list_results,
    read_artifact,
)


def _write_stats(d: Path, cells: dict) -> None:
    d.mkdir(parents=True, exist_ok=True)
    (d / "metadata.json").write_text(
        json.dumps({"id": d.name, "status": "complete", "layer": "ablation"}),
        encoding="utf-8",
    )
    (d / "stats.json").write_text(json.dumps({"cells": cells}), encoding="utf-8")
    (d / "log.txt").write_text("line1\nline2\n", encoding="utf-8")


def test_list_configs_and_results(tmp_path: Path):
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    (tmp_path / "configs" / "cell" / "baseline.toml").write_text("[cell]\nname='b'\n")
    a = tmp_path / "results" / "ablation" / "20260101_a"
    a.mkdir(parents=True)
    (tmp_path / "results" / "_index").mkdir(parents=True)

    cfgs = list_configs(tmp_path)
    assert "baseline" in cfgs["cell"]
    res = list_results(tmp_path)
    assert "20260101_a" in res["by_layer"]["ablation"]
    assert res["has_index"] is True
    assert res["has_coordinator"] is False


def test_get_result_log_artifact(tmp_path: Path):
    d = tmp_path / "results" / "ablation" / "run1"
    _write_stats(
        d,
        {"ok": {"accuracy": {"mean": 0.9, "std": 0.01}, "n": 1}},
    )
    (d / "manifest.json").write_text(
        json.dumps({"cells": [{"id": "ok", "status": "ok"}]}),
        encoding="utf-8",
    )
    got = get_result(tmp_path, str(d))
    assert got["metadata"]["id"] == "run1"
    assert got["manifest_summary"]["cells"]["by_status"]["ok"] == 1
    log = get_log(tmp_path, "run1", max_lines=10)
    assert log["lines"] == ["line1", "line2"]
    art = read_artifact(tmp_path, "results/ablation/run1/stats.json")
    assert art["json"]["cells"]["ok"]["accuracy"]["mean"] == 0.9


def test_read_artifact_jail(tmp_path: Path):
    with pytest.raises(ValueError, match="escapes"):
        read_artifact(tmp_path, "../outside.txt")


def test_compare_results(tmp_path: Path):
    a = tmp_path / "results" / "ablation" / "a"
    b = tmp_path / "results" / "ablation" / "b"
    _write_stats(a, {"c1": {"accuracy": {"mean": 0.5, "std": 0.0}, "n": 1}})
    _write_stats(b, {"c1": {"accuracy": {"mean": 0.8, "std": 0.0}, "n": 1}})
    out = compare_results(tmp_path, str(a), str(b))
    assert out["cells"]["c1"]["accuracy"]["delta_b_minus_a"] == pytest.approx(0.3)
