"""Background job supervisor for project entry subprocesses."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bench_run.fs import resolve_under_root
from bench_run.mcp.drive import (
    build_argv,
    classify_layer_from_config_hint,
    discover_result_dir,
)
from bench_run.mcp.settings import McpSettings

_TAIL = 80
DEFAULT_WAIT_TIMEOUT_S = 600.0
_WAIT_POLL_S = 0.1


def interpret_job_exit(
    *,
    kind: str,
    status: str,
    exit_code: int | None,
) -> dict[str, Any]:
    """Map job kind/status/exit_code to agent-facing ``ok`` / ``outcome``.

    Aligns with ``docs/cli.md`` exit codes. Workers treat exit 0 (idle) and
    exit 4 (coordinator unreachable after work) as success.
    """
    if status == "running":
        return {"ok": False, "outcome": "running"}
    if status == "cancelled":
        return {"ok": False, "outcome": "cancelled"}
    if status == "timed_out":
        return {"ok": False, "outcome": "timed_out"}

    code = exit_code
    if code is None:
        return {"ok": False, "outcome": "unknown"}

    if kind == "worker":
        if code == 0:
            return {"ok": True, "outcome": "worker_idle"}
        if code == 4:
            return {"ok": True, "outcome": "worker_coord_gone"}
        if code == 1:
            return {"ok": False, "outcome": "usage_error"}
        if code == 2:
            return {"ok": False, "outcome": "failed"}
        if code == 3:
            return {"ok": False, "outcome": "cancelled"}
        return {"ok": False, "outcome": f"exit_{code}"}

    # local run / coordinator / other
    if code == 0:
        return {"ok": True, "outcome": "complete"}
    if code == 1:
        return {"ok": False, "outcome": "usage_error"}
    if code == 2:
        return {"ok": False, "outcome": "failed"}
    if code == 3:
        return {"ok": False, "outcome": "cancelled"}
    if code == 4:
        return {"ok": False, "outcome": "ledger_error"}
    return {"ok": False, "outcome": f"exit_{code}"}


@dataclass
class JobRecord:
    job_id: str
    kind: str
    argv: list[str]
    pid: int | None
    started_at: float
    status: str = "running"  # running | exited | cancelled | timed_out
    exit_code: int | None = None
    finished_at: float | None = None
    config: str | None = None
    resume: str | None = None
    name: str | None = None
    result_dir: str | None = None
    candidates: list[str] = field(default_factory=list)
    stdout_path: str | None = None
    stderr_path: str | None = None
    error: str | None = None
    _proc: subprocess.Popen[Any] | None = field(default=None, repr=False, compare=False)
    _stdout_fh: Any = field(default=None, repr=False, compare=False)
    _stderr_fh: Any = field(default=None, repr=False, compare=False)

    def to_public(self, *, include_tails: bool = False) -> dict[str, Any]:
        interp = interpret_job_exit(
            kind=self.kind, status=self.status, exit_code=self.exit_code
        )
        out: dict[str, Any] = {
            "job_id": self.job_id,
            "kind": self.kind,
            "argv": self.argv,
            "pid": self.pid,
            "started_at": self.started_at,
            "status": self.status,
            "exit_code": self.exit_code,
            "finished_at": self.finished_at,
            "config": self.config,
            "resume": self.resume,
            "name": self.name,
            "result_dir": self.result_dir,
            "candidates": list(self.candidates),
            "error": self.error,
            "ok": interp["ok"],
            "outcome": interp["outcome"],
        }
        if include_tails:
            out["stdout_tail"] = _tail_file(self.stdout_path)
            out["stderr_tail"] = _tail_file(self.stderr_path)
        return out


def _tail_file(path: str | None, n: int = _TAIL) -> list[str]:
    if not path:
        return []
    p = Path(path)
    if not p.is_file():
        return []
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return lines[-n:] if n > 0 else lines


class JobSupervisor:
    def __init__(self, settings: McpSettings) -> None:
        self.settings = settings
        self._lock = threading.RLock()
        self._jobs: dict[str, JobRecord] = {}

    def _running_count(self) -> int:
        return sum(1 for j in self._jobs.values() if j.status == "running")

    def _journal_write(self, job: JobRecord) -> None:
        try:
            d = self.settings.journal_dir
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{job.job_id}.json"
            payload = job.to_public(include_tails=False)
            path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass

    def _poll(self, job: JobRecord) -> None:
        proc = job._proc
        if proc is None:
            return
        code = proc.poll()
        if code is None:
            return
        with self._lock:
            if job.status != "running":
                return
            job.exit_code = int(code)
            job.finished_at = time.time()
            job.status = "exited"
            layer = classify_layer_from_config_hint(job.config)
            disc = discover_result_dir(
                self.settings.root,
                started_at=job.started_at,
                resume=job.resume,
                config=job.config,
                name=job.name,
                layer_hint=layer,
            )
            job.result_dir = disc.get("result_dir")
            job.candidates = list(disc.get("candidates") or [])
            job._proc = None
            self._close_stdio(job)
            self._journal_write(job)

    @staticmethod
    def _close_stdio(job: JobRecord) -> None:
        for attr in ("_stdout_fh", "_stderr_fh"):
            fh = getattr(job, attr, None)
            if fh is not None:
                try:
                    fh.close()
                except OSError:
                    pass
                setattr(job, attr, None)

    def _refresh(self, job: JobRecord) -> None:
        if job.status == "running":
            self._poll(job)

    def start(
        self,
        *,
        kind: str = "run",
        config: str | None = None,
        resume: str | None = None,
        name: str | None = None,
        cell_ids: list[str] | None = None,
        phase_ids: list[str] | None = None,
        role: str | None = None,
        execution_config: str | None = None,
        experiment_config: str | None = None,
        until_done: bool = False,
        idle_polls: int | None = None,
        no_console_log: bool = False,
        no_progress: bool = False,
        code_ref: str | None = None,
        inputs_fp: str | None = None,
        reuse: str | None = None,
        tags: list[str] | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._running_count() >= self.settings.max_concurrent_jobs:
                raise RuntimeError(
                    f"max_concurrent_jobs={self.settings.max_concurrent_jobs} reached"
                )
            # Entry must live under workspace root
            try:
                resolve_under_root(self.settings.root, self.settings.entry)
            except ValueError as exc:
                raise ValueError(f"entry escapes workspace: {self.settings.entry}") from exc
            if not self.settings.entry.is_file():
                raise FileNotFoundError(
                    f"project entry not found: {self.settings.entry} "
                    f"(set BENCH_RUN_MCP_ENTRY or create run.py under {self.settings.root})"
                )
            if resume:
                resolve_under_root(self.settings.root, resume)
            argv = build_argv(
                python=self.settings.python,
                entry=self.settings.entry,
                config=config if role is None else None,
                resume=resume,
                name=name,
                cell_ids=cell_ids,
                phase_ids=phase_ids,
                role=role,
                execution_config=execution_config,
                experiment_config=experiment_config or (config if role else None),
                until_done=until_done,
                idle_polls=idle_polls,
                no_console_log=no_console_log,
                no_progress=no_progress,
                code_ref=code_ref,
                inputs_fp=inputs_fp,
                reuse=reuse,
                tags=tags,
            )
            job_id = uuid.uuid4().hex[:12]
            log_dir = self.settings.journal_dir
            log_dir.mkdir(parents=True, exist_ok=True)
            stdout_path = log_dir / f"{job_id}.stdout.log"
            stderr_path = log_dir / f"{job_id}.stderr.log"
            env = os.environ.copy()
            env["BENCH_RUN_ROOT"] = str(self.settings.root)
            if code_ref:
                from bench_run.config import CODE_REF_ENV

                env[CODE_REF_ENV] = code_ref
            if inputs_fp:
                from bench_run.config import INPUTS_FP_ENV

                env[INPUTS_FP_ENV] = inputs_fp
            if reuse:
                env["BENCH_RUN_REUSE"] = reuse
            if extra_env:
                env.update(extra_env)

            stdout_fh = stdout_path.open("w", encoding="utf-8")
            stderr_fh = stderr_path.open("w", encoding="utf-8")
            popen_kwargs: dict[str, Any] = {
                "args": argv,
                "cwd": str(self.settings.root),
                "env": env,
                "stdout": stdout_fh,
                "stderr": stderr_fh,
            }
            if os.name == "nt":
                popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                popen_kwargs["start_new_session"] = True

            started = time.time()
            proc = subprocess.Popen(**popen_kwargs)
            job = JobRecord(
                job_id=job_id,
                kind=kind,
                argv=argv,
                pid=proc.pid,
                started_at=started,
                config=config or experiment_config,
                resume=resume,
                name=name,
                stdout_path=str(stdout_path),
                stderr_path=str(stderr_path),
                _proc=proc,
                _stdout_fh=stdout_fh,
                _stderr_fh=stderr_fh,
            )
            self._jobs[job_id] = job
            self._journal_write(job)
            return job.to_public()

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            for job in self._jobs.values():
                self._refresh(job)
            return [j.to_public() for j in self._jobs.values()]

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(job_id)
            self._refresh(job)
            return job.to_public(include_tails=True)

    def wait_job(
        self,
        job_id: str,
        timeout_s: float = DEFAULT_WAIT_TIMEOUT_S,
    ) -> dict[str, Any]:
        """Block until the job leaves ``running``, or until ``timeout_s``.

        On timeout the job stays running; the returned dict includes
        ``timed_out: true`` and ``ok``/``outcome`` reflecting running state.
        """
        deadline = time.time() + max(0.0, float(timeout_s))
        while True:
            with self._lock:
                job = self._jobs.get(job_id)
                if job is None:
                    raise KeyError(job_id)
                self._refresh(job)
                if job.status != "running":
                    out = job.to_public(include_tails=True)
                    out["timed_out"] = False
                    return out
                remaining = deadline - time.time()
                if remaining <= 0:
                    out = job.to_public(include_tails=True)
                    out["timed_out"] = True
                    return out
            time.sleep(min(_WAIT_POLL_S, max(remaining, 0.01)))

    def start_distributed(
        self,
        *,
        execution_config: str,
        config: str | None = None,
        resume: str | None = None,
        name: str | None = None,
        cell_ids: list[str] | None = None,
        phase_ids: list[str] | None = None,
        until_done: bool = True,
        idle_polls: int | None = None,
        no_console_log: bool = False,
        no_progress: bool = True,
    ) -> dict[str, Any]:
        """Start worker first, then coordinator; return both job public dicts.

        Does not wait for completion. Ordering avoids fingerprint-reuse races
        where the coordinator finishes before a worker can claim.
        """
        worker = self.start(
            kind="worker",
            role="worker",
            execution_config=execution_config,
            until_done=until_done,
            idle_polls=idle_polls,
            no_console_log=no_console_log,
            no_progress=no_progress,
        )
        coordinator = self.start(
            kind="coordinator",
            role="coordinator",
            execution_config=execution_config,
            experiment_config=config,
            resume=resume,
            name=name,
            cell_ids=cell_ids,
            phase_ids=phase_ids,
            until_done=until_done,
            no_console_log=no_console_log,
            no_progress=no_progress,
        )
        return {"worker": worker, "coordinator": coordinator}

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(job_id)
            self._refresh(job)
            if job.status != "running" or job._proc is None:
                return job.to_public(include_tails=True)
            proc = job._proc
            try:
                if os.name == "nt":
                    proc.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (OSError, ProcessLookupError):
                try:
                    proc.terminate()
                except OSError:
                    pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    if os.name == "nt":
                        proc.kill()
                    else:
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except (OSError, ProcessLookupError):
                    proc.kill()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
            job.status = "cancelled"
            job.exit_code = proc.poll()
            job.finished_at = time.time()
            job._proc = None
            self._close_stdio(job)
            self._journal_write(job)
            return job.to_public(include_tails=True)
