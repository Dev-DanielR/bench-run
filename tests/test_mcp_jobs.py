"""Job supervisor start / get / cancel / wait / interpret / distributed."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from bench_run.mcp.jobs import JobSupervisor, interpret_job_exit
from bench_run.mcp.settings import McpSettings


def _settings(tmp_path: Path, entry: Path) -> McpSettings:
    return McpSettings(
        root=tmp_path,
        entry=entry,
        python=sys.executable,
        max_concurrent_jobs=4,
    )


def test_interpret_job_exit_table():
    assert interpret_job_exit(kind="run", status="running", exit_code=None) == {
        "ok": False,
        "outcome": "running",
    }
    assert interpret_job_exit(kind="run", status="cancelled", exit_code=1) == {
        "ok": False,
        "outcome": "cancelled",
    }
    assert interpret_job_exit(kind="run", status="exited", exit_code=0) == {
        "ok": True,
        "outcome": "complete",
    }
    assert interpret_job_exit(kind="run", status="exited", exit_code=2) == {
        "ok": False,
        "outcome": "failed",
    }
    assert interpret_job_exit(kind="coordinator", status="exited", exit_code=4) == {
        "ok": False,
        "outcome": "ledger_error",
    }
    assert interpret_job_exit(kind="worker", status="exited", exit_code=0) == {
        "ok": True,
        "outcome": "worker_idle",
    }
    assert interpret_job_exit(kind="worker", status="exited", exit_code=4) == {
        "ok": True,
        "outcome": "worker_coord_gone",
    }
    assert interpret_job_exit(kind="worker", status="exited", exit_code=2) == {
        "ok": False,
        "outcome": "failed",
    }


def test_start_get_exit(tmp_path: Path):
    entry = tmp_path / "run.py"
    entry.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    (tmp_path / "configs" / "cell" / "baseline.toml").write_text("[cell]\nname='b'\n")

    sup = JobSupervisor(_settings(tmp_path, entry))
    job = sup.start(config="baseline.toml", no_progress=True)
    assert job["status"] == "running"
    assert job["ok"] is False
    assert job["outcome"] == "running"
    jid = job["job_id"]

    got = sup.wait_job(jid, timeout_s=10)
    assert got["status"] == "exited"
    assert got["exit_code"] == 0
    assert got["ok"] is True
    assert got["outcome"] == "complete"
    assert got["timed_out"] is False


def test_wait_job_timeout(tmp_path: Path):
    entry = tmp_path / "run.py"
    entry.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    (tmp_path / "configs" / "cell" / "x.toml").write_text("[cell]\nname='x'\n")

    sup = JobSupervisor(_settings(tmp_path, entry))
    job = sup.start(config="x.toml", no_progress=True)
    jid = job["job_id"]
    got = sup.wait_job(jid, timeout_s=0.3)
    assert got["timed_out"] is True
    assert got["status"] == "running"
    assert got["ok"] is False
    assert got["outcome"] == "running"
    sup.cancel_job(jid)


def test_wait_job_kill_on_timeout(tmp_path: Path):
    entry = tmp_path / "run.py"
    entry.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    (tmp_path / "configs" / "cell" / "x.toml").write_text("[cell]\nname='x'\n")

    sup = JobSupervisor(_settings(tmp_path, entry))
    job = sup.start(config="x.toml", no_progress=True)
    jid = job["job_id"]
    got = sup.wait_job(jid, timeout_s=0.3, kill_on_timeout=True)
    assert got["timed_out"] is True
    assert got["status"] == "timed_out"
    assert got["outcome"] == "timed_out"


def test_start_timeout_s_reaper(tmp_path: Path):
    entry = tmp_path / "run.py"
    entry.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    (tmp_path / "configs" / "cell" / "x.toml").write_text("[cell]\nname='x'\n")

    sup = JobSupervisor(_settings(tmp_path, entry))
    job = sup.start(config="x.toml", no_progress=True, timeout_s=0.4)
    assert job["timeout_s"] == 0.4
    jid = job["job_id"]
    deadline = time.time() + 5
    while time.time() < deadline:
        got = sup.get_job(jid)
        if got["status"] == "timed_out":
            break
        time.sleep(0.1)
    assert got["status"] == "timed_out"
    assert got["outcome"] == "timed_out"


def test_jobs_health(tmp_path: Path):
    entry = tmp_path / "run.py"
    entry.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    (tmp_path / "configs" / "cell" / "x.toml").write_text("[cell]\nname='x'\n")
    sup = JobSupervisor(_settings(tmp_path, entry))
    job = sup.start(config="x.toml", no_progress=True)
    h = sup.health()
    assert h["ok"] is True
    assert h["running"] >= 1
    assert any(j["job_id"] == job["job_id"] for j in h["jobs"])
    sup.cancel_job(job["job_id"])


def test_cancel_long_job(tmp_path: Path):
    entry = tmp_path / "run.py"
    entry.write_text(
        "import time\ntime.sleep(60)\n",
        encoding="utf-8",
    )
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    (tmp_path / "configs" / "cell" / "x.toml").write_text("[cell]\nname='x'\n")

    sup = JobSupervisor(_settings(tmp_path, entry))
    job = sup.start(config="x.toml", no_progress=True)
    jid = job["job_id"]
    time.sleep(0.2)
    cancelled = sup.cancel_job(jid)
    assert cancelled["status"] == "cancelled"
    assert cancelled["ok"] is False
    assert cancelled["outcome"] == "cancelled"


def test_start_distributed_ordering(tmp_path: Path):
    """Worker starts before coordinator; both get --until-done when True."""
    entry = tmp_path / "run.py"
    entry.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    (tmp_path / "configs" / "execution").mkdir(parents=True)
    (tmp_path / "configs" / "execution" / "lab.toml").write_text(
        "[coordinator]\nbind='127.0.0.1:9'\n"
    )
    (tmp_path / "configs" / "ablation").mkdir(parents=True)
    (tmp_path / "configs" / "ablation" / "factor_a.toml").write_text(
        "[ablation]\nname='a'\n"
    )

    sup = JobSupervisor(_settings(tmp_path, entry))
    pair = sup.start_distributed(
        execution_config="lab.toml",
        config="factor_a.toml",
        until_done=True,
        no_progress=True,
        timeout_s=30,
        worker_timeout_s=40,
    )
    assert "worker" in pair and "coordinator" in pair
    wjid = pair["worker"]["job_id"]
    cjid = pair["coordinator"]["job_id"]
    assert wjid != cjid
    # Worker was registered first (dict insertion / started_at).
    assert pair["worker"]["started_at"] <= pair["coordinator"]["started_at"]
    assert pair["worker"]["timeout_s"] == 40
    assert pair["coordinator"]["timeout_s"] == 30
    assert "--until-done" in pair["worker"]["argv"]
    assert "--until-done" in pair["coordinator"]["argv"]
    wi = pair["worker"]["argv"].index("--role")
    assert pair["worker"]["argv"][wi + 1] == "worker"
    ci = pair["coordinator"]["argv"].index("--role")
    assert pair["coordinator"]["argv"][ci + 1] == "coordinator"

    for jid in (wjid, cjid):
        got = sup.wait_job(jid, timeout_s=10)
        assert got["timed_out"] is False


def test_max_jobs(tmp_path: Path):
    entry = tmp_path / "run.py"
    entry.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    (tmp_path / "configs" / "cell" / "x.toml").write_text("[cell]\nname='x'\n")
    settings = _settings(tmp_path, entry)
    settings.max_concurrent_jobs = 1
    sup = JobSupervisor(settings)
    sup.start(config="x.toml")
    with pytest.raises(RuntimeError, match="max_concurrent"):
        sup.start(config="x.toml")
    for j in sup.list_jobs():
        if j["status"] == "running":
            sup.cancel_job(j["job_id"])
