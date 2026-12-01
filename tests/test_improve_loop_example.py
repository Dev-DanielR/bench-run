"""Smoke for examples/09_improve_loop patterns (no live MCP host)."""

from __future__ import annotations

from pathlib import Path

from bench_run.config import dump_toml
from bench_run.layers.cell import CellRun
from bench_run.mcp.mutation import validate_mutation


def test_reuse_on_second_fill(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    cfg = {
        "cell": {"name": "baseline", "fingerprint_keys": ["seed"], "repeats": 1},
        "params": {"seed": 0},
    }

    def runner(run: CellRun) -> None:
        run.add_metric("score", 0.70)

    CellRun(cfg, code_ref="toy").execute(runner)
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
    CellRun(cfg, code_ref="toy", reuse="on").fill_reuse(state)
    assert state["reused_cell_ids"]


def test_inputs_fp_scopes_via_fingerprint(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    cfg = {
        "cell": {"name": "baseline", "fingerprint_keys": ["seed"], "repeats": 1},
        "params": {"seed": 0},
    }

    def runner(run: CellRun) -> None:
        run.add_metric("score", 0.70)

    CellRun(cfg, code_ref="toy", inputs_fp="a").execute(runner)

    miss = {
        "id": "baseline",
        "config_stem": "baseline",
        "status": "pending",
        "target_repeats": 1,
        "completed_cell_ids": [],
        "failed_cell_ids": [],
        "cancelled_cell_ids": [],
        "reused_cell_ids": [],
    }
    CellRun(cfg, code_ref="toy", inputs_fp="b", reuse="on").fill_reuse(miss)
    assert miss["completed_cell_ids"] == []

    hit = dict(miss)
    CellRun(cfg, code_ref="toy", inputs_fp="a", reuse="on").fill_reuse(hit)
    assert len(hit["completed_cell_ids"]) == 1


def test_validate_mutation_allows_project(tmp_path):
    proj = tmp_path / "project"
    proj.mkdir()
    target = proj / "toy_score.py"
    target.write_text("BASE = 0.70\n", encoding="utf-8")
    out = validate_mutation(tmp_path, ["project/toy_score.py"], compile_check=True)
    assert out["ok"] is True
    assert out["errors"] == []


def test_example_09_runs(tmp_path, monkeypatch):
    """Minimal 09 cell execute under a temp workspace."""
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    dump_toml(
        {
            "cell": {"name": "baseline", "fingerprint_keys": ["seed"], "repeats": 1},
            "params": {"seed": 0},
        },
        tmp_path / "configs" / "cell" / "baseline.toml",
    )

    def runner(run: CellRun) -> None:
        base = 0.70
        seed = int(run.params.get("seed", 0))
        run.add_metric("score", base + seed * 0.01)

    CellRun(
        {
            "cell": {"name": "baseline", "fingerprint_keys": ["seed"], "repeats": 1},
            "params": {"seed": 0},
        }
    ).execute(runner)
    assert Path(tmp_path / "results" / "cell").is_dir()
