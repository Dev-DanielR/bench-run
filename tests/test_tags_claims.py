"""Resource tags on claim filters and composite layers."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("httpx")

from bench_run.execution.server.claims import ClaimQueue
from bench_run.layers.campaign import CampaignRun
from bench_run.layers.matrix import MatrixRun
from bench_run.mcp.drive import build_argv
from bench_run.persistence.local import LocalFsPersistence


def test_tags_subset_match(tmp_path: Path):
    q = ClaimQueue(tmp_path, persistence=LocalFsPersistence(tmp_path))
    q.enqueue({"cell_id": "a", "tags": ["gpu", "big"], "parent": {}})
    q.enqueue({"cell_id": "b", "tags": ["cpu"], "parent": {}})

    got = q.claim(worker_id="w1", filters={"tags": ["gpu"]})
    assert got is not None
    assert got["cell_id"] == "a"

    # cpu worker should not get gpu-only remaining... b is still pending
    got2 = q.claim(worker_id="w2", filters={"tags": ["gpu"]})
    assert got2 is None

    got3 = q.claim(worker_id="w3", filters={"tags": ["cpu"]})
    assert got3 is not None
    assert got3["cell_id"] == "b"


def test_campaign_matrix_tags_ctor(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    camp = CampaignRun(
        {"campaign": {"name": "c", "phases": []}},
        tags=["gpu", "big"],
    )
    assert camp._tags == ["gpu", "big"]
    mat = MatrixRun(
        {"matrix": {"name": "m", "tags": ["from-cfg"], "phases": []}},
    )
    assert mat._tags == ["from-cfg"]


def test_build_argv_tags():
    argv = build_argv(
        python="python",
        entry=Path("run.py"),
        config="baseline.toml",
        tags=["gpu", "big"],
    )
    assert "--tags" in argv
    assert argv[argv.index("--tags") + 1] == "gpu,big"
