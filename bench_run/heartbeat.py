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
negative disables).
"""

from __future__ import annotations

import functools
import os
import threading
from pathlib import Path
from typing import Any, Callable

HEARTBEAT_NAME = "heartbeat"
HEARTBEAT_ENV = "BENCH_RUN_HEARTBEAT_S"
DEFAULT_INTERVAL_S = 30.0


def heartbeat_interval() -> float:
    raw = os.environ.get(HEARTBEAT_ENV)
    if raw is None or not str(raw).strip():
        return DEFAULT_INTERVAL_S
    try:
        return float(raw)
    except ValueError:
        return DEFAULT_INTERVAL_S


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

    def _beat(self) -> None:
        try:
            d = self._get_dir()
            if d is not None and Path(d).is_dir():
                (Path(d) / HEARTBEAT_NAME).touch()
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
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="bench-run-heartbeat", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the thread and remove the heartbeat file (best effort)."""
        t = self._thread
        if t is None:
            return
        self._stop.set()
        t.join(timeout=5)
        self._thread = None
        try:
            d = self._get_dir()
            if d is not None:
                p = Path(d) / HEARTBEAT_NAME
                if p.is_file():
                    p.unlink()
        except Exception:
            pass


def last_heartbeat(result_dir: Path) -> float | None:
    """mtime (epoch seconds) of the heartbeat file, or ``None``."""
    try:
        return (Path(result_dir) / HEARTBEAT_NAME).stat().st_mtime
    except OSError:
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
