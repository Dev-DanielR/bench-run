"""Claim queue: enqueue, claim, heartbeat, release, lease expiry."""

from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bench_run.fs import json_bytes
from bench_run.ledger.base import CellSpec
from bench_run.persistence.local import LocalFsPersistence

_PENDING_KEY = "queue/pending.jsonl"
_LEASES_KEY = "queue/leases.json"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso() -> str:
    return _utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(s: str) -> datetime:
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.fromisoformat(s)


@dataclass
class Lease:
    claim_id: str
    cell_id: str
    worker_id: str
    lease_s: int
    expires_at: float  # epoch seconds
    spec: CellSpec


@dataclass
class ClaimQueue:
    """In-memory claim queue with Persistence under queue/."""

    data_dir: Path
    persistence: LocalFsPersistence | None = None
    lock: threading.RLock = field(default_factory=threading.RLock)
    pending: list[CellSpec] = field(default_factory=list)
    leases: dict[str, Lease] = field(default_factory=dict)  # claim_id → Lease
    by_cell: dict[str, str] = field(default_factory=dict)  # cell_id → claim_id

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir)
        if self.persistence is None:
            self.persistence = LocalFsPersistence(self.data_dir)
        self._load()

    def _load(self) -> None:
        assert self.persistence is not None
        if self.persistence.exists(_PENDING_KEY):
            pending: list[CellSpec] = []
            text = self.persistence.get(_PENDING_KEY).decode("utf-8")
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    pending.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
            self.pending = pending
        if self.persistence.exists(_LEASES_KEY):
            try:
                raw = json.loads(self.persistence.get(_LEASES_KEY).decode("utf-8"))
            except Exception:
                raw = {}
            for cid, entry in (raw or {}).items():
                spec = entry.get("spec") or {}
                lease = Lease(
                    claim_id=cid,
                    cell_id=entry["cell_id"],
                    worker_id=entry.get("worker_id", ""),
                    lease_s=int(entry.get("lease_s", 300)),
                    expires_at=float(entry.get("expires_at", 0)),
                    spec=spec,
                )
                self.leases[cid] = lease
                self.by_cell[lease.cell_id] = cid

    def _persist(self) -> None:
        assert self.persistence is not None
        pending_lines = "".join(
            json.dumps(spec, ensure_ascii=True) + "\n" for spec in self.pending
        )
        self.persistence.put(_PENDING_KEY, pending_lines.encode("utf-8"))
        leases_out: dict[str, Any] = {}
        for cid, lease in self.leases.items():
            leases_out[cid] = {
                "cell_id": lease.cell_id,
                "worker_id": lease.worker_id,
                "lease_s": lease.lease_s,
                "expires_at": lease.expires_at,
                "spec": dict(lease.spec),
            }
        self.persistence.put(_LEASES_KEY, json_bytes(leases_out))

    def enqueue(self, spec: CellSpec) -> None:
        with self.lock:
            # avoid duplicate pending for same cell_id
            rid = spec.get("cell_id")
            if rid:
                self.pending = [s for s in self.pending if s.get("cell_id") != rid]
                if rid in self.by_cell:
                    # already leased — leave lease
                    self._persist()
                    return
            self.pending.append(dict(spec))
            self._persist()

    def _matches_filters(self, spec: CellSpec, filters: dict | None) -> bool:
        if not filters:
            return True
        parent = spec.get("parent") or {}
        ablation_ids = filters.get("ablation_ids") or []
        campaign_ids = filters.get("campaign_ids") or []
        matrix_ids = filters.get("matrix_ids") or []
        config_stems = filters.get("config_stems") or []
        fp_prefixes = filters.get("fingerprint_prefixes") or []
        tags = filters.get("tags") or []
        if tags:
            # Worker filter tags must be a subset of spec tags (spec satisfies worker).
            spec_tags = set(spec.get("tags") or [])
            if not set(tags).issubset(spec_tags):
                return False
        if ablation_ids:
            if parent.get("layer") == "ablation":
                mid = parent.get("id")
            else:
                mid = parent.get("ablation_id")
            if not mid or mid not in ablation_ids:
                return False
        if campaign_ids:
            if parent.get("layer") == "campaign":
                cid = parent.get("id")
            else:
                cid = parent.get("campaign_id")
            if not cid or cid not in campaign_ids:
                return False
        if matrix_ids:
            if parent.get("layer") == "matrix":
                xid = parent.get("id")
            else:
                xid = parent.get("matrix_id")
            if not xid or xid not in matrix_ids:
                return False
        if config_stems:
            stem = spec.get("config_stem")
            if stem not in config_stems:
                return False
        if fp_prefixes:
            fp = str(spec.get("fingerprint") or "")
            if not any(fp.startswith(p) for p in fp_prefixes):
                return False
        return True

    def claim(
        self,
        *,
        worker_id: str,
        lease_s: int = 300,
        filters: dict | None = None,
    ) -> CellSpec | None:
        with self.lock:
            self._expire_locked(time.time())
            for i, spec in enumerate(self.pending):
                if not self._matches_filters(spec, filters):
                    continue
                claim_id = uuid.uuid4().hex
                now = time.time()
                out = dict(spec)
                out["claim_id"] = claim_id
                out["lease_s"] = lease_s
                lease = Lease(
                    claim_id=claim_id,
                    cell_id=str(out.get("cell_id")),
                    worker_id=worker_id,
                    lease_s=lease_s,
                    expires_at=now + lease_s,
                    spec=out,
                )
                self.pending.pop(i)
                self.leases[claim_id] = lease
                self.by_cell[lease.cell_id] = claim_id
                self._persist()
                return out
            return None

    def heartbeat(self, claim_id: str) -> None:
        with self.lock:
            lease = self.leases.get(claim_id)
            if lease is None:
                raise KeyError(claim_id)
            if time.time() > lease.expires_at:
                raise KeyError(claim_id)
            lease.expires_at = time.time() + lease.lease_s
            self._persist()

    def release(self, claim_id: str, *, requeue: bool = True) -> CellSpec | None:
        with self.lock:
            lease = self.leases.pop(claim_id, None)
            if lease is None:
                return None
            self.by_cell.pop(lease.cell_id, None)
            spec = dict(lease.spec)
            spec.pop("claim_id", None)
            if requeue:
                self.pending.append(spec)
            self._persist()
            return spec

    def drop_claim(self, claim_id: str) -> None:
        """Remove lease without re-queue (run terminal)."""
        with self.lock:
            lease = self.leases.pop(claim_id, None)
            if lease is None:
                return
            self.by_cell.pop(lease.cell_id, None)
            self.pending = [s for s in self.pending if s.get("cell_id") != lease.cell_id]
            self._persist()

    def snapshot(self, *, now: float | None = None) -> dict[str, Any]:
        """Operator view: pending, leases, and leases already past expiry."""
        ts = time.time() if now is None else now
        with self.lock:
            leases_out: list[dict[str, Any]] = []
            stuck = 0
            for cid, lease in self.leases.items():
                expired = lease.expires_at <= ts
                if expired:
                    stuck += 1
                leases_out.append(
                    {
                        "claim_id": cid,
                        "cell_id": lease.cell_id,
                        "worker_id": lease.worker_id,
                        "lease_s": lease.lease_s,
                        "expires_at": lease.expires_at,
                        "expired": expired,
                    }
                )
            return {
                "pending": len(self.pending),
                "leases": len(self.leases),
                "stuck_leases": stuck,
                "lease_details": leases_out,
            }

    def expire_once(self) -> list[CellSpec]:
        with self.lock:
            return self._expire_locked(time.time())

    def _expire_locked(self, now: float) -> list[CellSpec]:
        expired: list[CellSpec] = []
        dead = [cid for cid, lease in self.leases.items() if lease.expires_at <= now]
        for cid in dead:
            lease = self.leases.pop(cid)
            self.by_cell.pop(lease.cell_id, None)
            spec = dict(lease.spec)
            spec.pop("claim_id", None)
            self.pending.append(spec)
            expired.append(spec)
        if dead:
            self._persist()
        return expired

    def in_flight_for_cell(self, ablation_id: str, cell_id: str) -> int:
        with self.lock:
            n = 0
            for spec in self.pending:
                parent = spec.get("parent") or {}
                if parent.get("id") == ablation_id and parent.get("cell_id") == cell_id:
                    n += 1
            for lease in self.leases.values():
                parent = (lease.spec.get("parent") or {})
                if parent.get("id") == ablation_id and parent.get("cell_id") == cell_id:
                    n += 1
            return n

    def start_expiry_scanner(self, interval_s: float, on_expire=None) -> threading.Event:
        stop = threading.Event()

        def loop() -> None:
            while not stop.wait(interval_s):
                expired = self.expire_once()
                if on_expire and expired:
                    on_expire(expired)

        t = threading.Thread(target=loop, name="lease-scan", daemon=True)
        t.start()
        return stop
