"""Worker claim loop: claim CellSpec â†’ preflight â†’ runner â†’ push package."""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
import tomllib
from pathlib import Path
from typing import Any, Callable

from bench_run.fs import utc_now_iso
from bench_run.heartbeat import collect_env_block, maybe_restore_running
from bench_run.ledger.base import CellSpec
from bench_run.ledger.coordinator import CoordinatorLedger
from bench_run.layers.cell import CellRun, PreflightCancel
from bench_run.collector.worker import WorkerCollector
from bench_run.version import __version__


def default_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _heartbeat_loop(
    ledger: CoordinatorLedger,
    claim_id: str,
    interval_s: float,
    stop: threading.Event,
) -> None:
    while not stop.wait(interval_s):
        try:
            ledger.heartbeat_claim(claim_id)
        except Exception:
            break


def materialize_handoff(
    ledger: CoordinatorLedger,
    spec: CellSpec,
    run_dir: Path,
    cell_id: str,
) -> dict[str, Path]:
    out: dict[str, Path] = {}
    arts = spec.get("handoff_artifacts") or {}
    if not arts:
        return out
    for stem, info in arts.items():
        if not isinstance(info, dict):
            continue
        rel = info.get("path") or ""
        src_name = Path(rel).name or stem
        dest = run_dir / "handoff" / src_name
        try:
            if rel.startswith("http://") or rel.startswith("https://"):
                import httpx

                r = httpx.get(rel, timeout=60)
                r.raise_for_status()
                data = r.content
            else:
                data = ledger.fetch_artifact_bytes(rel)
            ledger.put_output(cell_id, f"handoff/{src_name}", data)
        except Exception:
            continue
        out[stem] = dest
    return out


def build_run_from_spec(
    spec: CellSpec,
    ledger: CoordinatorLedger,
    *,
    collector: Any | None = None,
    log_to_console: bool = False,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
) -> CellRun:
    """Create a CellRun bound to the claim's cell_id and local working dir."""
    cell_id = spec["cell_id"]
    config_data: dict[str, Any]
    if spec.get("config_toml"):
        config_data = tomllib.loads(spec["config_toml"])
    elif spec.get("config_data"):
        config_data = dict(spec["config_data"])
    else:
        config_data = {
            "cell": {"name": spec.get("config_stem") or "cell"},
            "params": dict(spec.get("params") or {}),
        }
    # overlay params from spec
    params = dict(config_data.get("params") or {})
    params.update(spec.get("params") or {})
    config_data["params"] = params

    name = (config_data.get("cell") or {}).get("name") or spec.get("config_stem")
    create_spec: CellSpec = {
        **spec,
        "cell_id": cell_id,
        "name": name,
        "config_stem": spec.get("config_stem") or name,
        "config_data": config_data,
    }
    handle = ledger.create_cell(create_spec)
    path = Path(handle["dir"])
    meta = ledger._get_json(path / "metadata.json")
    if spec.get("claim_id"):
        meta["claim_id"] = spec.get("claim_id")
        meta["updated_at"] = utc_now_iso()
        ledger._put_json(path / "metadata.json", meta)

    handoff_paths = materialize_handoff(ledger, spec, path, cell_id)

    run_collector = collector or ledger.collector
    run = CellRun(
        config_data,
        name=name,
        log_to_console=log_to_console,
        ledger=ledger,
        collector=run_collector,
        preflight_hook=preflight_hook,
        parent=spec.get("parent"),
        fingerprint=spec.get("fingerprint"),
        code_ref=spec.get("code_ref"),
        handoff_artifacts=handoff_paths or None,
    )
    run._id = cell_id
    run._dir = path
    run._status = "running"
    run._entered = True
    run._bind_scope()
    run.handoff_artifacts = handoff_paths
    run._cpu_t0 = time.process_time()
    run._wall_t0 = time.time()
    maybe_restore_running(path)
    # Stamp version / env on worker-created metadata when missing (local path seals in __enter__).
    try:
        dirty = False
        if "bench_run_version" not in meta:
            meta["bench_run_version"] = __version__
            dirty = True
        if "env" not in meta:
            meta["env"] = collect_env_block()
            dirty = True
        if dirty:
            meta["updated_at"] = utc_now_iso()
            ledger._put_json(path / "metadata.json", meta)
    except Exception:
        pass
    return run


def execute_claimed_run(
    spec: CellSpec,
    runner: Callable[[CellRun], None],
    ledger: CoordinatorLedger,
    *,
    log_to_console: bool = False,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
) -> str:
    """Run one claimed spec. Returns terminal status."""
    claim_id = spec.get("claim_id") or ""
    lease_s = int(spec.get("lease_s") or 300)
    stop = threading.Event()
    claim_hb = None
    if claim_id:
        interval = max(lease_s / 3.0, 1.0)
        claim_hb = threading.Thread(
            target=_heartbeat_loop,
            args=(ledger, claim_id, interval, stop),
            daemon=True,
        )
        claim_hb.start()

    run = build_run_from_spec(
        spec,
        ledger,
        log_to_console=log_to_console,
        preflight_hook=preflight_hook,
    )
    # Same result-dir heartbeat as local CellRun.__enter__ (pause/cpu/wall finalize on complete).
    run._heartbeat.start()
    status = "failed"
    try:
        try:
            run.preflight()
        except PreflightCancel as exc:
            run._mark_cancelled(str(exc) or "preflight cancel")
            status = "cancelled"
            return status
        try:
            runner(run)
            if run.status == "running":
                run.complete()
            status = run.status
        except Exception as exc:
            run.fail(exc)
            status = "failed"
    finally:
        # complete/fail/cancel already stop the heartbeat; stop again is a no-op snapshot.
        if run._heartbeat._thread is not None:
            run._heartbeat.stop()
        stop.set()
        if claim_id:
            try:
                ledger.release_claim(claim_id)
            except Exception:
                pass
    return status


def _health_ok(health_url: str | None) -> bool:
    if not health_url:
        return True
    try:
        import httpx

        r = httpx.get(health_url, timeout=2.0)
        return r.status_code == 200
    except Exception:
        return False


def worker_loop(
    runner: Callable[[CellRun], None],
    ledger: CoordinatorLedger,
    *,
    worker_id: str | None = None,
    poll_s: float = 2.0,
    lease_s: int = 300,
    filters: dict | None = None,
    stop_event: threading.Event | None = None,
    max_claims: int | None = None,
    log_to_console: bool = False,
    until_done: bool = False,
    idle_polls: int = 5,
    health_url: str | None = None,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
) -> int:
    """Claim loop.

    Without until_done: returns number of claims executed.
    With until_done: returns process exit code (0 idle exit, 4 coord down).
    """
    wid = worker_id or default_worker_id()
    stop = stop_event or threading.Event()
    n = 0
    empty_streak = 0
    health_fail_streak = 0
    while not stop.is_set():
        if max_claims is not None and n >= max_claims:
            break
        try:
            spec = ledger.claim_cell(worker_id=wid, lease_s=lease_s, filters=filters)
        except Exception:
            if until_done:
                # Coord --until-done often closes right after the last package;
                # treat that as clean if we already ran work.
                if n > 0:
                    if log_to_console:
                        print(
                            f"{utc_now_iso()} worker: coordinator closed after work; exiting",
                            flush=True,
                        )
                    return 0
                health_fail_streak += 1
                if health_fail_streak >= idle_polls:
                    if log_to_console:
                        print(
                            f"{utc_now_iso()} worker: coordinator unreachable; exiting",
                            flush=True,
                        )
                    return 4
            if stop.wait(poll_s):
                break
            continue
        if spec is None:
            empty_streak += 1
            if until_done:
                if not _health_ok(health_url):
                    if n > 0 or empty_streak >= idle_polls:
                        if log_to_console:
                            print(
                                f"{utc_now_iso()} worker: coordinator down after idle/work; exiting",
                                flush=True,
                            )
                        return 0 if n > 0 else 4
                    health_fail_streak += 1
                    if health_fail_streak >= idle_polls:
                        if log_to_console:
                            print(
                                f"{utc_now_iso()} worker: coordinator down; exiting",
                                flush=True,
                            )
                        return 4
                else:
                    health_fail_streak = 0
                if empty_streak >= idle_polls:
                    if log_to_console:
                        print(
                            f"{utc_now_iso()} worker: idle after {idle_polls} empty polls; exiting",
                            flush=True,
                        )
                    return 0
            if stop.wait(poll_s):
                break
            continue
        empty_streak = 0
        health_fail_streak = 0
        rid = spec.get("cell_id")
        if log_to_console:
            print(f"{utc_now_iso()} worker: claim {rid}", flush=True)
        status = execute_claimed_run(
            spec,
            runner,
            ledger,
            log_to_console=log_to_console,
            preflight_hook=preflight_hook,
        )
        if log_to_console:
            print(f"{utc_now_iso()} worker: {status} {rid}", flush=True)
        n += 1
    return 0 if until_done else n

def run(
    execution_data: dict,
    runner: Callable,
    *,
    until_done: bool = False,
    idle_polls: int = 5,
    log_to_console: bool = True,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
) -> int:
    """Validate worker execution config and run the claim loop."""
    wsec = dict(execution_data.get("worker") or {})
    url = wsec.get("url")
    if not url:
        print("error: worker.url required", file=sys.stderr)
        return 1
    auth = wsec.get("auth") or {}
    token_env = auth.get("token_env")
    if token_env:
        token = os.environ.get(token_env)
        if not token or not str(token).strip():
            print(
                f"error: worker auth.token_env={token_env!r} is set but env var is empty",
                file=sys.stderr,
            )
            return 1
    else:
        token = None
        if auth.get("token"):
            token = str(auth.get("token"))
    claim = dict(wsec.get("claim") or {})
    poll_s = float(claim.get("poll_s") or 2.0)
    lease_s = int(claim.get("lease_s") or 300)
    filters: dict = {}
    for key in ("ablation_ids", "campaign_ids", "matrix_ids", "config_stems"):
        vals = claim.get(key) or []
        if vals:
            filters[key] = list(vals)
    worker_tags = list(wsec.get("tags") or claim.get("tags") or [])
    if worker_tags:
        filters["tags"] = worker_tags

    ledger = CoordinatorLedger(url, token=token)
    collector = WorkerCollector(
        log_to_console=log_to_console,
        tty_bar=False,
        persistence=ledger.persistence,
    )
    ledger.collector = collector
    try:
        code = worker_loop(
            runner,
            ledger,
            poll_s=poll_s,
            lease_s=lease_s,
            filters=filters or None,
            log_to_console=log_to_console,
            until_done=bool(until_done),
            idle_polls=int(idle_polls),
            health_url=url.rstrip("/") + "/health",
            preflight_hook=preflight_hook,
        )
        return int(code)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 4
    finally:
        ledger.close()
