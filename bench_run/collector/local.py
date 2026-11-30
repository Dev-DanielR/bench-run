"""Local Collector: gather, aggregate, and seal via Persistence in-process."""

from __future__ import annotations

import json
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from bench_run.fs import utc_now_iso
from bench_run.collector.base import (
    Event,
    LogLine,
    MetricSet,
    ProgressLine,
    Scope,
)
from bench_run.persistence.local import LocalFsPersistence


def _resolve_tty_bar(tty_bar: bool | None) -> bool:
    if tty_bar is None:
        return bool(sys.stderr.isatty())
    return bool(tty_bar)


class LocalCollector:
    """Gather telemetry and write durable records through Persistence."""

    def __init__(
        self,
        *,
        log_to_console: bool = True,
        tty_bar: bool | None = None,
        persistence: LocalFsPersistence | None = None,
    ) -> None:
        self._log_to_console = log_to_console
        self._tty_bar = _resolve_tty_bar(tty_bar)
        self._bar_depth = 0
        self.persistence = persistence

    def with_options(
        self,
        *,
        log_to_console: bool | None = None,
        tty_bar: bool | None = None,
    ) -> LocalCollector:
        return LocalCollector(
            log_to_console=self._log_to_console
            if log_to_console is None
            else bool(log_to_console),
            tty_bar=self._tty_bar if tty_bar is None else bool(tty_bar),
            persistence=self.persistence,
        )

    @property
    def _bar_active(self) -> bool:
        return self._bar_depth > 0

    def _key(self, scope: Scope, name: str) -> str | None:
        if scope.dir is None or self.persistence is None:
            return None
        try:
            return self.persistence.key_for(Path(scope.dir) / name)
        except ValueError:
            return None

    def emit(self, scope: Scope, event: Event) -> None:
        if isinstance(event, (LogLine, ProgressLine)):
            self.append_log_line(scope, event.msg)
        elif isinstance(event, MetricSet):
            self.write_metric_set(scope, event.metrics)

    def append_log_line(self, scope: Scope, msg: str) -> str:
        """Append ISO line to scope log.txt (+ optional console). Returns the line."""
        line = f"{utc_now_iso()} {msg}"
        key = self._key(scope, "log.txt")
        if key is not None and self.persistence is not None:
            self.persistence.append(key, (line + "\n").encode("utf-8"))
        if self._log_to_console and not self._bar_active:
            print(line, flush=True)
        return line

    def write_metric_set(self, scope: Scope, metrics: dict[str, Any]) -> None:
        if scope.dir is None or self.persistence is None:
            return
        payload = (json.dumps(metrics, indent=2, sort_keys=False, ensure_ascii=True) + "\n").encode(
            "utf-8"
        )
        key = self._key(scope, "metrics.json")
        if key is not None:
            self.persistence.put(key, payload)

    def seal(
        self,
        scope: Scope,
        *,
        metadata: dict[str, Any] | None = None,
        metrics: dict[str, Any] | None = None,
        config_toml: str | None = None,
        log: str | None = None,
    ) -> None:
        """Aggregate and write package fields into Persistence (local seal)."""
        if scope.dir is None or self.persistence is None:
            return
        if metadata is not None:
            payload = (
                json.dumps(metadata, indent=2, sort_keys=False, ensure_ascii=True) + "\n"
            ).encode("utf-8")
            key = self._key(scope, "metadata.json")
            if key is not None:
                self.persistence.put(key, payload)
        if metrics is not None:
            self.write_metric_set(scope, metrics)
        if config_toml is not None:
            key = self._key(scope, "config.toml")
            if key is not None:
                self.persistence.put(key, config_toml.encode("utf-8"))
        if log is not None:
            key = self._key(scope, "log.txt")
            if key is not None:
                self.persistence.put(key, log.encode("utf-8"))

    @contextmanager
    def progress_bar(
        self,
        scope: Scope,
        total: int | None = None,
        *,
        title: str | None = None,
        tty_bar: bool | None = None,
    ) -> Iterator[Any]:
        use_tty = self._tty_bar if tty_bar is None else bool(tty_bar)
        use_bar = bool(use_tty) and sys.stderr.isatty()
        if use_bar:
            from alive_progress import alive_bar

            kwargs: dict[str, Any] = {"file": sys.stderr}
            if title:
                kwargs["title"] = title
            self._bar_depth += 1
            try:
                with alive_bar(total, **kwargs) as bar:
                    yield bar
            finally:
                self._bar_depth -= 1
            return

        class _NoopBar:
            text = ""

            def __call__(self, *args: Any, **kwargs: Any) -> None:
                return None

        yield _NoopBar()

    def metrics_snapshot(self, scope: Scope) -> dict[str, Any] | None:
        return None

    def log_text(self, scope: Scope) -> str | None:
        key = self._key(scope, "log.txt")
        if key is not None and self.persistence is not None:
            if self.persistence.exists(key):
                return self.persistence.get(key).decode("utf-8")
        return None
