"""Liveness heartbeat for ``running`` result dirs (local filesystem only).

A daemon thread touches ``<result dir>/heartbeat`` every few seconds while a
cell or layer executes. ``results gc --stale`` treats the newest of
``metadata.updated_at`` and the heartbeat file's mtime as "last seen", so a
live job is never reported stale, while a killed one stops touching the file.

Why a sidecar file instead of rewriting ``metadata.json``: the heartbeat thread
would race the main thread's read-modify-write of ``metadata.json`` and could
lose updates. ``Path.touch`` is atomic enough, needs no lock, and behaves the
same on Windows and Linux (no pid probing, no host/pid bookkeeping).

``BENCH_RUN_HEARTBEAT_S`` sets the interval in seconds (default 30; ``0`` or
negative disables). Pause time is estimated with a dual clock: wall-clock
excess over monotonic (VM freeze / host pause) plus large monotonic gaps
(SIGSTOP). Cumulative ``paused_s`` is written to ``liveness.json`` while live
and should be copied into metadata/metrics before ``stop()`` removes sidecars.
"""

from __future__ import annotations

import functools
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from bench_run.fs import utc_now_iso

HEARTBEAT_NAME = "heartbeat"
PROGRESS_NAME = "progress.json"
LIVENESS_NAME = "liveness.json"
HEARTBEAT_ENV = "BENCH_RUN_HEARTBEAT_S"
DEFAULT_INTERVAL_S = 30.0
# Count monotonic time above this multiple of the interval as paused (SIGSTOP).
_PAUSE_GAP_FACTOR = 2.0
# Ignore tiny wall−mono skew (NTP step / scheduling); seconds.
_WALL_PAUSE_MIN_S = 3.0
# Call maybe_restore_running about once per this many seconds while beating.
_RESTORE_EVERY_S = 60.0


def heartbeat_interval() -> float:
    raw = os.environ.get(HEARTBEAT_ENV)
    if raw is None or not str(raw).strip():
        return DEFAULT_INTERVAL_S
    try:
        return float(raw)
    except ValueError:
        return DEFAULT_INTERVAL_S


def _unlink_quiet(path: Path) -> None:
    try:
        if path.is_file():
            path.unlink()
    except OSError:
        pass


class Heartbeat:
    """Touch ``<dir>/heartbeat`` periodically until ``stop()``.

    ``get_dir`` is called on every beat so a layer can start the heartbeat
    before its result dir exists. Errors are swallowed: liveness is advisory.
    """

    def __init__(self, get_dir: Callable[[], Path | None], interval_s: float | None = None) -> None:
        self._get_dir = get_dir
        self._interval = heartbeat_interval() if interval_s is None else float(interval_s)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_beat_mono: float | None = None
        self._last_beat_wall: float | None = None
        self._paused_s = 0.0
        self._pause_gaps = 0
        self._max_gap_s = 0.0
        self._beats = 0
        self._last_restore_mono: float | None = None
        self._lock = threading.Lock()

    @property
    def paused_s(self) -> float:
        with self._lock:
            return self._paused_s

    @property
    def pause_gaps(self) -> int:
        with self._lock:
            return self._pause_gaps

    def snapshot(self) -> dict[str, Any]:
        """Pause counters for finalize (copy into metadata/metrics before stop)."""
        with self._lock:
            return {
                "paused_s": round(self._paused_s, 3),
                "pause_gaps": self._pause_gaps,
                "max_gap_s": round(self._max_gap_s, 3),
                "interval_s": self._interval,
            }

    def _write_liveness(self, d: Path) -> None:
        with self._lock:
            payload = {
                "paused_s": round(self._paused_s, 3),
                "pause_gaps": self._pause_gaps,
                "max_gap_s": round(self._max_gap_s, 3),
                "interval_s": self._interval,
                "updated_at": utc_now_iso(),
            }
        from bench_run.fs import atomic_write_bytes

        atomic_write_bytes(
            Path(d) / LIVENESS_NAME,
            (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8"),
        )

    def _record_pause(self, amount: float) -> None:
        if amount <= 0:
            return
        with self._lock:
            self._paused_s += amount
            self._pause_gaps += 1
            if amount > self._max_gap_s:
                self._max_gap_s = amount

    def _beat(self) -> None:
        try:
            d = self._get_dir()
            if d is None or not Path(d).is_dir():
                return
            now_mono = time.monotonic()
            now_wall = time.time()
            if self._last_beat_mono is not None and self._last_beat_wall is not None and self._interval > 0:
                d_mono = now_mono - self._last_beat_mono
                d_wall = now_wall - self._last_beat_wall
                # VM / host freeze: wall advances, monotonic often does not.
                wall_excess = d_wall - d_mono
                if wall_excess >= _WALL_PAUSE_MIN_S:
                    self._record_pause(wall_excess)
                else:
                    # SIGSTOP / in-guest stop: both clocks stall; gap shows on resume.
                    threshold = self._interval * _PAUSE_GAP_FACTOR
                    if d_mono > threshold:
                        self._record_pause(d_mono - self._interval)
            self._last_beat_mono = now_mono
            self._last_beat_wall = now_wall
            self._beats += 1
            (Path(d) / HEARTBEAT_NAME).touch()
            with self._lock:
                has_pause = bool(self._pause_gaps or self._paused_s)
            if has_pause:
                self._write_liveness(Path(d))
            # Self-heal stale→running while still alive (throttled).
            if (
                self._last_restore_mono is None
                or (now_mono - self._last_restore_mono) >= _RESTORE_EVERY_S
            ):
                self._last_restore_mono = now_mono
                maybe_restore_running(Path(d))
        except Exception:
            pass

    def _loop(self) -> None:
        while True:
            self._beat()
            if self._stop.wait(self._interval):
                return

    def start(self) -> None:
        if self._interval <= 0 or self._thread is not None:
            return
        try:
            d = self._get_dir()
            if d is not None:
                maybe_restore_running(Path(d))
        except Exception:
            pass
        self._stop.clear()
        self._last_beat_mono = None
        self._last_beat_wall = None
        self._last_restore_mono = None
        self._thread = threading.Thread(target=self._loop, name="bench-run-heartbeat", daemon=True)
        self._thread.start()

    def stop(self) -> dict[str, Any]:
        """Stop the thread and remove heartbeat / progress / liveness sidecars.

        Returns the final pause ``snapshot()`` (callers should persist it first
        via :func:`apply_pause_snapshot` when they still have metrics open).
        """
        snap = self.snapshot()
        t = self._thread
        if t is None:
            return snap
        self._stop.set()
        t.join(timeout=5)
        self._thread = None
        try:
            d = self._get_dir()
            if d is not None:
                root = Path(d)
                _unlink_quiet(root / HEARTBEAT_NAME)
                _unlink_quiet(root / PROGRESS_NAME)
                _unlink_quiet(root / LIVENESS_NAME)
        except Exception:
            pass
        return snap


def last_heartbeat(result_dir: Path) -> float | None:
    """mtime (epoch seconds) of the heartbeat file, or ``None``."""
    try:
        return (Path(result_dir) / HEARTBEAT_NAME).stat().st_mtime
    except OSError:
        return None


def maybe_restore_running(result_dir: Path) -> bool:
    """If ``metadata.status`` is ``stale``, rewrite it to ``running`` (self-heal after GC).

    Returns True when a rewrite happened. Best-effort; never raises to callers.
    """
    meta_path = Path(result_dir) / "metadata.json"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if meta.get("status") != "stale":
        return False
    meta["status"] = "running"
    meta["updated_at"] = utc_now_iso()
    meta["stale_restored_at"] = meta["updated_at"]
    try:
        from bench_run.fs import atomic_write_bytes

        atomic_write_bytes(
            meta_path,
            (json.dumps(meta, indent=2, sort_keys=True) + "\n").encode("utf-8"),
        )
    except Exception:
        return False
    return True


def apply_pause_snapshot(
    meta: dict[str, Any],
    metrics_cell: dict[str, Any] | None,
    snap: dict[str, Any],
    *,
    wall_s: float | None = None,
) -> None:
    """Copy heartbeat pause fields into metadata and optional ``metrics.cell``.

    Sets ``paused_s``, ``active_s`` (wall − paused when wall known), and
    ``heartbeat_max_gap_s``. Writes ``metrics.cell.paused_s`` /
    ``active_s`` always when ``metrics_cell`` is given; ``wall_s`` only if
    absent (runner may have set it).
    """
    paused = float(snap.get("paused_s") or 0.0)
    meta["paused_s"] = round(paused, 3)
    meta["heartbeat_max_gap_s"] = snap.get("max_gap_s")
    meta["pause_gaps"] = snap.get("pause_gaps")
    active: float | None = None
    if wall_s is not None and wall_s >= 0:
        active = max(0.0, float(wall_s) - paused)
        meta["active_s"] = round(active, 3)
        meta["wall_s"] = round(float(wall_s), 3)
    if metrics_cell is not None:
        metrics_cell["paused_s"] = round(paused, 3)
        if active is not None:
            metrics_cell["active_s"] = round(active, 3)
        if wall_s is not None and "wall_s" not in metrics_cell:
            metrics_cell["wall_s"] = round(float(wall_s), 3)


def write_progress(
    result_dir: Path,
    *,
    step: int,
    total: int | None = None,
    rate: float | None = None,
    eta_s: float | None = None,
    elapsed: float | None = None,
    **extra: Any,
) -> None:
    """Atomically write ``progress.json`` beside the heartbeat file.

    When ``elapsed`` is set and ``rate``/``eta_s`` are omitted, derives
    ``rate = step/elapsed`` and ``eta_s`` from remaining steps.
    """
    payload: dict[str, Any] = {
        "step": int(step),
        "updated_at": utc_now_iso(),
    }
    if total is not None:
        payload["total"] = int(total)
        if int(total) > 0:
            payload["fraction"] = max(0.0, min(1.0, int(step) / int(total)))
    if elapsed is not None:
        payload["elapsed"] = float(elapsed)
    derived_rate = rate
    if derived_rate is None and elapsed is not None and float(elapsed) > 0 and int(step) > 0:
        derived_rate = float(step) / float(elapsed)
    if derived_rate is not None:
        payload["rate"] = float(derived_rate)
    derived_eta = eta_s
    if (
        derived_eta is None
        and derived_rate is not None
        and derived_rate > 0
        and total is not None
        and int(total) > int(step)
    ):
        derived_eta = (int(total) - int(step)) / float(derived_rate)
    if derived_eta is not None:
        payload["eta_s"] = float(derived_eta)
    for k, v in extra.items():
        if v is not None and k not in payload:
            payload[k] = v
    from bench_run.fs import atomic_write_bytes

    atomic_write_bytes(
        Path(result_dir) / PROGRESS_NAME,
        (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8"),
    )


def read_progress(result_dir: Path) -> dict[str, Any] | None:
    try:
        return json.loads((Path(result_dir) / PROGRESS_NAME).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def read_liveness(result_dir: Path) -> dict[str, Any] | None:
    try:
        return json.loads((Path(result_dir) / LIVENESS_NAME).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def collect_env_block(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Small reproducibility block for ``metadata.env``."""
    import platform
    import sys

    env: dict[str, Any] = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
    }
    for key in (
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
        "TORCH_NUM_THREADS",
    ):
        val = os.environ.get(key)
        if val is not None and str(val).strip():
            env[key] = val
    if extra:
        for k, v in extra.items():
            if v is not None:
                env[str(k)] = v
    return env


def with_heartbeat(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Decorate a layer's ``execute`` so ``self._dir`` is heartbeated while it runs."""

    @functools.wraps(fn)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        hb = Heartbeat(lambda: getattr(self, "_dir", None))
        self._dir_heartbeat = hb
        hb.start()
        try:
            return fn(self, *args, **kwargs)
        finally:
            snap = hb.snapshot()
            try:
                d = getattr(self, "_dir", None)
                if d is not None and Path(d).is_dir():
                    meta_path = Path(d) / "metadata.json"
                    try:
                        meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        meta = None
                    if isinstance(meta, dict):
                        wall = None
                        created = meta.get("created_at")
                        # Prefer wall from enter→now when layer has no metrics.cell wall.
                        try:
                            from datetime import datetime, timezone

                            if created:
                                # Accept second or subsecond ISO Z.
                                raw = str(created).replace("Z", "+00:00")
                                t0 = datetime.fromisoformat(raw)
                                wall = max(0.0, time.time() - t0.timestamp())
                        except Exception:
                            wall = None
                        apply_pause_snapshot(meta, None, snap, wall_s=wall)
                        meta["updated_at"] = utc_now_iso()
                        from bench_run.fs import atomic_write_bytes

                        atomic_write_bytes(
                            meta_path,
                            (json.dumps(meta, indent=2, sort_keys=True) + "\n").encode("utf-8"),
                        )
            except Exception:
                pass
            hb.stop()

    return wrapper
