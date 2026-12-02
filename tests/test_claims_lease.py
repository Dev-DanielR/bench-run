"""ClaimQueue lease expiry requeues exactly once."""

from __future__ import annotations

import time

from bench_run.execution.server.claims import ClaimQueue


def _spec(cell_id: str = "c1") -> dict:
    return {
        "cell_id": cell_id,
        "config_stem": "baseline",
        "fingerprint": "fp1",
        "parent": {"layer": "ablation", "id": "ab1", "cell_id": cell_id},
    }


def test_expire_requeues_once_then_reclaimable(tmp_path):
    q = ClaimQueue(tmp_path)
    q.enqueue(_spec("c1"))
    claimed = q.claim(worker_id="w1", lease_s=60)
    assert claimed is not None
    claim_id = claimed["claim_id"]
    assert claim_id in q.leases
    assert q.pending == []

    q.leases[claim_id].expires_at = time.time() - 1.0
    expired = q.expire_once()
    assert len(expired) == 1
    assert expired[0]["cell_id"] == "c1"
    assert "claim_id" not in expired[0]
    assert claim_id not in q.leases
    assert len(q.pending) == 1
    assert q.pending[0]["cell_id"] == "c1"

    again = q.expire_once()
    assert again == []
    assert len(q.pending) == 1

    claimed2 = q.claim(worker_id="w2", lease_s=60)
    assert claimed2 is not None
    assert claimed2["cell_id"] == "c1"
    assert claimed2["claim_id"] != claim_id
    assert q.pending == []


def test_expire_during_claim_scan(tmp_path):
    q = ClaimQueue(tmp_path)
    q.enqueue(_spec("c1"))
    first = q.claim(worker_id="w1", lease_s=60)
    assert first is not None
    q.leases[first["claim_id"]].expires_at = time.time() - 5.0
    # claim() calls _expire_locked first
    second = q.claim(worker_id="w2", lease_s=60)
    assert second is not None
    assert second["cell_id"] == "c1"
    assert len(q.leases) == 1
    assert second["claim_id"] in q.leases
