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
negative disables). Gaps between beats much larger than the interval are summed
into ``liveness.json`` ``paused_s`` (suspend / SIGSTOP estimate).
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
# Count time above this multiple of the interval as paused (machine sleep / freeze).
_PAUSE_GAP_FACTOR = 2.0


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
        self._paused_s = 0.0
        self._pause_gaps = 0

    def _write_liveness(self, d: Path) -> None:
        payload = {
            "paused_s": round(self._paused_s, 3),
            "pause_gaps": self._pause_gaps,
            "interval_s": self._interval,
            "updated_at": utc_now_iso(),
        }
        from bench_run.fs import atomic_write_bytes

        atomic_write_bytes(
            Path(d) / LIVENESS_NAME,
            (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8"),
        )

    def _beat(self) -> None:
        try:
            d = self._get_dir()
            if d is None or not Path(d).is_dir():
                return
            now = time.monotonic()
            if self._last_beat_mono is not None and self._interval > 0:
                gap = now - self._last_beat_mono
                threshold = self._interval * _PAUSE_GAP_FACTOR
                if gap > threshold:
                    # Attribute excess over one nominal interval to pause/suspend.
                    self._paused_s += gap - self._interval
                    self._pause_gaps += 1
            self._last_beat_mono = now
            (Path(d) / HEARTBEAT_NAME).touch()
            if self._pause_gaps or self._paused_s:
                self._write_liveness(Path(d))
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
        self._thread = threading.Thread(target=self._loop, name="bench-run-heartbeat", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the thread and remove heartbeat / progress / liveness sidecars (best effort)."""
        t = self._thread
        if t is None:
            return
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


def write_progress(
    result_dir: Path,
    *,
    step: int,
    total: int | None = None,
    **extra: Any,
) -> None:
    """Atomically write ``progress.json`` beside the heartbeat file."""
    payload: dict[str, Any] = {
        "step": int(step),
        "updated_at": utc_now_iso(),
    }
    if total is not None:
        payload["total"] = int(total)
        if int(total) > 0:
            payload["fraction"] = max(0.0, min(1.0, int(step) / int(total)))
    for k, v in extra.items():
        if v is not None:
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


def with_heartbeat(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Decorate a layer's ``execute`` so ``self._dir`` is heartbeated while it runs."""

    @functools.wraps(fn)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        hb = Heartbeat(lambda: getattr(self, "_dir", None))
        hb.start()
        try:
            return fn(self, *args, **kwargs)
        finally:
            hb.stop()

    return wrapper
