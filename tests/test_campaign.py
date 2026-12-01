"""Campaign handoff params and pins."""

from __future__ import annotations

import pytest

from bench_run import CellRun, CampaignRun
from bench_run.fs import read_json
from bench_run.config import dump_toml


@pytest.fixture(autouse=True)
def _bench_root(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    for kind in ("cell", "ablation", "campaign"):
        (tmp_path / "configs" / kind).mkdir(parents=True)
    return tmp_path


def _setup_configs(tmp_path):
    dump_toml(
        {
            "cell": {"name": "cell_a", "fingerprint_keys": ["mode_a", "mode_b"]},
            "params": {"mode_a": "x", "mode_b": "keep"},
        },
        tmp_path / "configs" / "cell" / "cell_a.toml",
    )
    dump_toml(
        {
            "cell": {"name": "cell_b", "fingerprint_keys": ["mode_a", "mode_b"]},
            "params": {"mode_a": "y", "mode_b": "keep"},
        },
        tmp_path / "configs" / "cell" / "cell_b.toml",
    )
    dump_toml(
        {
            "ablation": {
                "name": "stage1",
                "repeats": 1,
                "cells": [
                    {"id": "a", "config": "cell_a.toml", "params": {"mode_a": "x"}},
                    {"id": "b", "config": "cell_b.toml", "params": {"mode_a": "y"}},
                ],
            }
        },
        tmp_path / "configs" / "ablation" / "stage1.toml",
    )
    dump_toml(
        {
            "ablation": {
                "name": "stage2",
                "repeats": 1,
                "cells": [
                    {"id": "a", "config": "cell_a.toml"},
                    {"id": "b", "config": "cell_b.toml"},
                ],
            }
        },
        tmp_path / "configs" / "ablation" / "stage2.toml",
    )
    dump_toml(
        {
            "campaign": {
                "name": "phased",
                "repeats": 1,
                "continue_on_fail": False,
                "phases": [
                    {
                        "id": 1,
                        "name": "stage_a",
                        "ablation": "stage1.toml",
                        "winner_metric": "accuracy",
                        "winner_direction": "max",
                        "handoff_keys": ["mode_a"],
                    },
                    {
                        "id": 2,
                        "name": "stage_b",
                        "ablation": "stage2.toml",
                        "winner_metric": "accuracy",
                        "winner_direction": "max",
                        "handoff_keys": ["mode_a"],
                    },
                ],
            }
        },
        tmp_path / "configs" / "campaign" / "phased.toml",
    )


def test_two_phase_handoff_params_and_pin(tmp_path):
    _setup_configs(tmp_path)
    seen_phase2_params = []

    def runner(run: CellRun) -> None:
        mode = run.params.get("mode_a")
        # phase1: a gets 0.9, b gets 0.5 → winner a, handoff mode_a=x
        score = 0.9 if mode == "x" else 0.5
        parent = run.parent or {}
        run.add_metric("accuracy", score)
        if str(parent.get("phase_id")) == "2":
            seen_phase2_params.append(dict(run.params))
        run.write_output("model.bin", b"weights")
        run.pin_artifact("model", "output/model.bin")

    campaign = CampaignRun("phased.toml")
    campaign.execute(runner)

    assert campaign.status == "complete"
    winners = read_json(campaign.dir / "winners.json")
    assert winners["phases"]["1"]["cell_id"] == "a"
    handoff = read_json(campaign.dir / "handoff.json")
    assert handoff["params"]["mode_a"] == "x"
    assert "model" in handoff["artifacts"]
    art_path = campaign.dir / handoff["artifacts"]["model"]
    assert art_path.is_file()
    assert art_path.read_bytes() == b"weights"

    # phase 2 cells should have seen handoff mode_a=x
    assert seen_phase2_params
    for p in seen_phase2_params:
        assert p.get("mode_a") == "x"


def test_handoff_outputs_without_pin(tmp_path):
    """Declared handoff_outputs copies stage files even when not pinned."""
    _setup_configs(tmp_path)
    dump_toml(
        {
            "campaign": {
                "name": "phased",
                "repeats": 1,
                "continue_on_fail": False,
                "phases": [
                    {
                        "id": 1,
                        "name": "stage_a",
                        "ablation": "stage1.toml",
                        "winner_metric": "accuracy",
                        "winner_direction": "max",
                        "handoff_keys": ["mode_a"],
                        "handoff_outputs": ["ckpt"],
                    },
                    {
                        "id": 2,
                        "name": "stage_b",
                        "ablation": "stage2.toml",
                        "winner_metric": "accuracy",
                        "winner_direction": "max",
                        "handoff_keys": ["mode_a"],
                    },
                ],
            }
        },
        tmp_path / "configs" / "campaign" / "phased.toml",
    )
    seen = []

    def runner(run: CellRun) -> None:
        mode = run.params.get("mode_a")
        score = 0.9 if mode == "x" else 0.5
        run.add_metric("accuracy", score)
        if str((run.parent or {}).get("phase_id")) == "1":
            run.write_output("ckpt.bin", b"STAGE")
        if str((run.parent or {}).get("phase_id")) == "2":
            seen.append(dict(run.handoff_artifacts))

    campaign = CampaignRun("phased.toml")
    campaign.execute(runner)
    assert campaign.status == "complete"
    handoff = read_json(campaign.dir / "handoff.json")
    assert "ckpt" in handoff["artifacts"]
    assert (campaign.dir / handoff["artifacts"]["ckpt"]).read_bytes() == b"STAGE"
    assert seen
    assert any("ckpt" in h for h in seen)


def test_cell_failure_halts_campaign(tmp_path):
    _setup_configs(tmp_path)

    def runner(run: CellRun) -> None:
        if run.params.get("mode_a") == "y":
            raise RuntimeError("boom")
        run.add_metric("accuracy", 0.9)
        run.write_output("model.bin", b"weights")
        run.pin_artifact("model", "output/model.bin")

    campaign = CampaignRun("phased.toml")
    campaign.execute(runner)

    assert campaign.status == "failed"
    phases = {str(p["id"]): p for p in campaign._manifest["phases"]}
    assert phases["1"]["status"] == "failed"
    assert phases["1"].get("winner_cell") is None
    assert phases["2"]["status"] == "pending"
    winners = read_json(campaign.dir / "winners.json")
    assert "1" not in winners.get("phases", {})
    handoff = read_json(campaign.dir / "handoff.json")
    assert handoff.get("artifacts") in (None, {})


def test_preflight_cancel_halts_campaign(tmp_path):

    _setup_configs(tmp_path)

    def runner(run: CellRun) -> None:
        run.add_metric("accuracy", 0.1)

    def hook(run: CellRun):
        raise __import__("bench_run").PreflightCancel("stop")

    # Inject cancel via monkeypatch on first run preflight — simpler: custom runner path
    # Use Ablation cell that fails preflight by missing data.root
    dump_toml(
        {
            "cell": {"name": "bad"},
            "data": {"root": "data/nope"},
            "params": {},
        },
        tmp_path / "configs" / "cell" / "cell_a.toml",
    )

    campaign = CampaignRun("phased.toml")
    campaign.execute(runner)
    assert campaign.status == "cancelled"
    phases = {str(p["id"]): p for p in campaign._manifest["phases"]}
    assert phases["1"]["status"] == "cancelled"
