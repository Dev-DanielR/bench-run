"""Lifecycle chaos: seal crash/ENOSPC, claim persist fail, job orphan/kill.

Covers external OS kill of a JobSupervisor child and unit-depth network-drop /
journal ENOSPC. Real disk-full volumes stay parked.
"""

from __future__ import annotations

import errno
import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from bench_run.execution.server.claims import ClaimQueue
from bench_run.execution.worker import worker_loop
from bench_run.fs import atomic_write_bytes
from bench_run.mcp.jobs import JobRecord, JobSupervisor
from bench_run.mcp.settings import McpSettings
from bench_run.persistence.local import LocalFsPersistence


def _mcp_settings(tmp_path: Path, entry: Path) -> McpSettings:
    return McpSettings(
        root=tmp_path,
        entry=entry,
        python=sys.executable,
        max_concurrent_jobs=4,
    )


def test_atomic_write_crash_before_replace_preserves_final(tmp_path, monkeypatch):
    target = tmp_path / "metadata.json"
    prior = b'{"status":"running"}\n'
    target.write_bytes(prior)

    def boom(_src: str | os.PathLike[str], _dst: str | os.PathLike[str]) -> None:
        raise RuntimeError("simulated crash mid-replace")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(RuntimeError):
        atomic_write_bytes(target, b'{"status":"complete"}\n')

    assert target.read_bytes() == prior
    assert list(tmp_path.glob("*.tmp.*")) == []


def test_atomic_write_enospc_preserves_final(tmp_path, monkeypatch):
    target = tmp_path / "metadata.json"
    prior = b'{"status":"running"}\n'
    target.write_bytes(prior)

    real_open = Path.open

    def open_fail(self: Path, *args: object, **kwargs: object):
        if ".tmp." in self.name:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_fail)
    with pytest.raises(OSError) as excinfo:
        atomic_write_bytes(target, b'{"status":"complete"}\n')
    assert excinfo.value.errno == errno.ENOSPC
    assert target.read_bytes() == prior
    assert list(tmp_path.glob("*.tmp.*")) == []


def test_persistence_put_fail_leaves_prior_bytes(tmp_path, monkeypatch):
    p = LocalFsPersistence(tmp_path)
    p.put("results/cell/a/metadata.json", b'{"status":"running"}\n')
    final = p.path("results/cell/a/metadata.json")

    def boom(_src: str | os.PathLike[str], _dst: str | os.PathLike[str]) -> None:
        raise OSError(errno.EIO, "simulated IO error")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        p.put("results/cell/a/metadata.json", b'{"status":"complete"}\n')
    assert final.read_bytes() == b'{"status":"running"}\n'


def _spec(cell_id: str = "c1") -> dict:
    return {
        "cell_id": cell_id,
        "config_stem": "baseline",
        "fingerprint": "fp1",
        "parent": {"layer": "ablation", "id": "ab1", "cell_id": cell_id},
    }


def test_claim_expire_persist_fail_disk_stale_memory_advanced(tmp_path):
    """expire_once mutates memory then _persist; a failed persist leaves disk stale.

    Reload from disk still shows the lease; a later successful expire requeues once.
    """
    q = ClaimQueue(tmp_path)
    q.enqueue(_spec("c1"))
    claimed = q.claim(worker_id="w1", lease_s=60)
    assert claimed is not None
    claim_id = claimed["claim_id"]
    q.leases[claim_id].expires_at = time.time() - 1.0

    calls = {"n": 0}
    real_persist = q._persist

    def fail_once() -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError(errno.EIO, "persist failed")
        real_persist()

    q._persist = fail_once  # type: ignore[method-assign]
    with pytest.raises(OSError):
        q.expire_once()

    # Memory advanced: lease gone, pending has the cell.
    assert claim_id not in q.leases
    assert len(q.pending) == 1
    assert q.pending[0]["cell_id"] == "c1"

    # Disk still has the pre-expire lease (persist never succeeded).
    on_disk = ClaimQueue(tmp_path)
    assert claim_id in on_disk.leases
    assert on_disk.pending == []

    # Successful expire on reload requeues once; no duplicate pending.
    on_disk.leases[claim_id].expires_at = time.time() - 1.0
    expired = on_disk.expire_once()
    assert len(expired) == 1
    assert len(on_disk.pending) == 1
    assert claim_id not in on_disk.leases
    assert on_disk.expire_once() == []


def test_job_orphan_no_proc_marked_partial(tmp_path: Path):
    entry = tmp_path / "run.py"
    entry.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    (tmp_path / "configs" / "cell" / "baseline.toml").write_text(
        "[cell]\nname='b'\n", encoding="utf-8"
    )
    settings = _mcp_settings(tmp_path, entry)
    sup = JobSupervisor(settings)
    job = JobRecord(
        job_id="orphan1",
        kind="run",
        argv=[sys.executable, str(entry)],
        pid=None,
        started_at=time.time(),
        status="running",
        config="baseline.toml",
    )
    assert job._proc is None
    with sup._lock:
        sup._jobs[job.job_id] = job
        assert sup._reap_orphan_locked(job) is True
    assert job.status == "exited"
    assert job.partial is True
    assert "orphan" in (job.error or "").lower()
    journal = settings.journal_dir / f"{job.job_id}.json"
    assert journal.is_file()
    payload = json.loads(journal.read_text(encoding="utf-8"))
    assert payload["status"] == "exited"
    assert payload["partial"] is True


def test_external_os_kill_reaped_by_supervisor(tmp_path: Path):
    """Child dies outside cancel/timeout; supervisor refresh reaps and journals."""
    entry = tmp_path / "run.py"
    entry.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    (tmp_path / "configs" / "cell" / "x.toml").write_text(
        "[cell]\nname='x'\n", encoding="utf-8"
    )
    settings = _mcp_settings(tmp_path, entry)
    sup = JobSupervisor(settings)
    public = sup.start(config="x.toml", no_progress=True)
    jid = public["job_id"]
    pid = public["pid"]
    assert pid is not None

    # External kill — not cancel_job / _stop_proc.
    sig = getattr(signal, "SIGKILL", signal.SIGTERM)
    os.kill(int(pid), sig)

    deadline = time.time() + 5
    got: dict[str, Any] | None = None
    while time.time() < deadline:
        got = sup.get_job(jid)
        if got["status"] != "running":
            break
        time.sleep(0.05)
    assert got is not None
    assert got["status"] == "exited"
    assert got["exit_code"] is not None
    journal = settings.journal_dir / f"{jid}.json"
    assert journal.is_file()
    payload = json.loads(journal.read_text(encoding="utf-8"))
    assert payload["status"] == "exited"
    h = sup.health()
    assert all(j["job_id"] != jid or j["status"] != "running" for j in h["jobs"])


class _EmptyFailLedger:
    """claim_cell always empty; used with failing health probe."""

    def claim_cell(self, **kwargs: Any) -> None:
        return None

    def release_claim(self, claim_id: str) -> None:
        return None


def test_worker_network_drop_health_fail_exits_4(monkeypatch):
    """Unit network-drop: empty claims + failed /health probe → exit 4."""
    monkeypatch.setattr(
        "bench_run.execution.worker._health_ok", lambda _url: False
    )
    code = worker_loop(
        lambda _run: None,
        _EmptyFailLedger(),  # type: ignore[arg-type]
        poll_s=0.01,
        lease_s=30,
        until_done=True,
        idle_polls=2,
        health_url="http://127.0.0.1:9/health",
        log_to_console=False,
    )
    assert code == 4


def test_journal_enospc_still_marks_terminal(tmp_path: Path, monkeypatch):
    """ENOSPC on journal write must not leave the job running."""
    entry = tmp_path / "run.py"
    entry.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    (tmp_path / "configs" / "cell" / "x.toml").write_text(
        "[cell]\nname='x'\n", encoding="utf-8"
    )
    settings = _mcp_settings(tmp_path, entry)
    sup = JobSupervisor(settings)
    public = sup.start(config="x.toml", no_progress=True)
    jid = public["job_id"]

    real_write = Path.write_text

    def write_fail(self: Path, *args: Any, **kwargs: Any):
        if self.suffix == ".json" and self.parent == settings.journal_dir:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_write(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", write_fail)
    cancelled = sup.cancel_job(jid)
    assert cancelled["status"] == "cancelled"
    assert cancelled["outcome"] == "cancelled"
    # Best-effort journal: may be missing or stale from start(); job is terminal.
    with sup._lock:
        assert sup._jobs[jid].status == "cancelled"
