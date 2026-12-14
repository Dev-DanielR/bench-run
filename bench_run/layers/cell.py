"""CellRun: lifecycle, preflight, metrics, pins, and owned repeats/retries."""

from __future__ import annotations

import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

import tomli_w

from bench_run.fs import utc_now_iso
from bench_run.heartbeat import (
    Heartbeat,
    apply_pause_snapshot,
    collect_env_block,
    maybe_restore_running,
)
from bench_run.config import (
    cell_section,
    load_toml,
    resolve_code_ref,
    resolve_config_path,
    resolve_inputs_fp,
    section_name,
    toml_bytes,
    workspace_root,
)
from bench_run.fingerprint import compute_fingerprint
from bench_run.ledger.local import LocalFsLedger
from bench_run.collector.base import LogLine, MetricSet, ProgressLine, Scope
from bench_run.collector.local import LocalCollector
from bench_run.reuse import resolve_reuse, reuse_enabled
from bench_run.version import __version__


class PreflightCancel(Exception):
    """Cancel a cell attempt before the runner body; does not count as runtime failure."""


def empty_cell_state(
    cell_id: str,
    *,
    target_repeats: int,
    config_stem: str | None = None,
    fingerprint: str | None = None,
) -> dict[str, Any]:
    return {
        "id": cell_id,
        "config_stem": config_stem,
        "fingerprint": fingerprint,
        "status": "pending",
        "target_repeats": target_repeats,
        "completed_cell_ids": [],
        "failed_cell_ids": [],
        "cancelled_cell_ids": [],
        "reused_cell_ids": [],
    }


def finalize_cell_status(cell_state: dict[str, Any], *, repeats: int, max_failures: int) -> None:
    if cell_state.get("status") == "cancelled":
        return
    if cell_state.get("cancelled_cell_ids") and cell_state.get("status") == "cancelled":
        return
    n_done = len(cell_state.get("completed_cell_ids") or [])
    n_fail = len(cell_state.get("failed_cell_ids") or [])
    if n_done >= repeats:
        cell_state["status"] = "ok"
    elif n_fail >= max_failures:
        cell_state["status"] = "failed"
    elif cell_state.get("cancelled_cell_ids"):
        cell_state["status"] = "cancelled"
    else:
        cell_state["status"] = "partial"


class CellRun:
    def __init__(
        self,
        config: str | Path | dict,
        *,
        name: str | None = None,
        log_to_console: bool = True,
        tty_bar: bool | None = None,
        ledger: Any | None = None,
        collector: Any | None = None,
        preflight_hook: Callable[[CellRun], bool | None] | None = None,
        parent: dict | None = None,
        params_overlay: dict | None = None,
        handoff_artifacts: dict[str, Path] | None = None,
        fingerprint: str | None = None,
        code_ref: str | None = None,
        inputs_fp: str | None = None,
        reuse: str | None = None,
        repeats: int | None = None,
        max_failures: int | None = None,
        tags: list[str] | None = None,
        config_stem: str | None = None,
    ) -> None:
        self._preflight_hook = preflight_hook
        self._parent = parent
        self._params_overlay = dict(params_overlay or {})
        self._handoff_artifacts_in = dict(handoff_artifacts or {})
        self._fingerprint_override = fingerprint
        self._code_ref = resolve_code_ref(code_ref)
        self._inputs_fp = resolve_inputs_fp(inputs_fp)
        self._tags = list(tags) if tags is not None else []
        self.ledger: LocalFsLedger = ledger or LocalFsLedger()
        self.collector = collector or LocalCollector(
            log_to_console=log_to_console,
            tty_bar=tty_bar,
            persistence=getattr(self.ledger, "persistence", None),
        )

        self._config_path: Path | None = None
        self._config_data: dict[str, Any]
        self._config_stem: str

        if isinstance(config, dict):
            self._config_data = dict(config)
            self._config_stem = (
                config_stem
                or name
                or section_name(self._config_data, "cell")
                or "unnamed"
            )
        else:
            path = Path(config)
            if path.is_file() or (path.suffix == ".toml" and path.parent.exists()):
                resolved = path if path.is_absolute() else (workspace_root() / path)
                if not resolved.is_file():
                    resolved = resolve_config_path(config)
            else:
                resolved = resolve_config_path(config)
            self._config_path = resolved
            self._config_data = load_toml(resolved)
            self._config_stem = config_stem or resolved.stem

        run_sec = cell_section(self._config_data)
        self._name = name or run_sec.get("name") or self._config_stem
        base_params = dict(self._config_data.get("params") or {})
        base_params.update(self._params_overlay)
        self._params = base_params
        self._fingerprint_keys = list(run_sec.get("fingerprint_keys") or [])
        self._reuse = resolve_reuse(reuse, run_sec.get("reuse"))
        if not self._tags:
            self._tags = list(run_sec.get("tags") or [])

        if repeats is not None:
            self._repeats = int(repeats)
        elif "repeats" in run_sec:
            self._repeats = int(run_sec["repeats"])
        else:
            self._repeats = 1
        if max_failures is not None:
            self._max_failures = int(max_failures)
        elif "max_failures" in run_sec:
            self._max_failures = int(run_sec["max_failures"])
        else:
            self._max_failures = self._repeats

        self._id: str | None = None
        self._dir: Path | None = None
        self._status = "constructed"
        self._metrics: dict[str, Any] = {"cell": {}, "items": {}}
        self._pins: dict[str, str] = {}
        self._entered = False
        self._heartbeat = Heartbeat(lambda: self._dir)
        self._scope: Scope | None = None
        self.handoff_artifacts: dict[str, Path] = {}

        if self._fingerprint_override:
            self._fingerprint = self._fingerprint_override
        else:
            self._fingerprint = compute_fingerprint(
                self._config_stem,
                self._params,
                self._fingerprint_keys,
                code_ref=self._code_ref,
                inputs_fp=self._inputs_fp,
            )

    @property
    def repeats(self) -> int:
        return self._repeats

    @property
    def max_failures(self) -> int:
        return self._max_failures

    def _bind_scope(self) -> Scope:
        assert self._id is not None
        self._scope = Scope(layer="cell", id=self._id, dir=self._dir)
        return self._scope

    @property
    def scope(self) -> Scope:
        if self._scope is None:
            raise RuntimeError("CellRun not entered")
        return self._scope

    # --- properties ---

    @property
    def id(self) -> str:
        if self._id is None:
            raise RuntimeError("CellRun not entered")
        return self._id

    @property
    def dir(self) -> Path:
        if self._dir is None:
            raise RuntimeError("CellRun not entered")
        return self._dir

    @property
    def status(self) -> str:
        return self._status

    @property
    def params(self) -> dict:
        return self._params

    @property
    def fingerprint(self) -> str:
        return self._fingerprint

    @property
    def code_ref(self) -> str | None:
        return self._code_ref

    @property
    def inputs_fp(self) -> str | None:
        return self._inputs_fp

    @property
    def reuse(self) -> str:
        return self._reuse

    @property
    def tags(self) -> list[str]:
        return list(self._tags)

    @property
    def config_stem(self) -> str:
        return self._config_stem

    @property
    def config_data(self) -> dict[str, Any]:
        return self._config_data

    @property
    def parent(self) -> dict | None:
        return self._parent

    # --- context manager (one attempt) ---

    def __enter__(self) -> CellRun:
        rid, path = self.ledger.allocate_cell_dir(str(self._name))
        self._id = rid
        self._dir = path
        self._status = "running"
        self._bind_scope()
        now = utc_now_iso()

        snap = dict(self._config_data)
        snap_cell = dict(snap.get("cell") or {})
        snap_cell["name"] = self._name
        snap["cell"] = snap_cell
        snap["params"] = dict(self._params)

        meta = {
            "id": rid,
            "layer": "cell",
            "status": "running",
            "config_stem": self._config_stem,
            "name": self._name,
            "created_at": now,
            "updated_at": now,
            "finished_at": None,
            "paths": {
                "dir": self.ledger._rel(path),
                "config": "config.toml",
                "log": "log.txt",
            },
            "fingerprint": self._fingerprint,
            "code_ref": self._code_ref,
            "inputs_fp": self._inputs_fp,
            "params": dict(self._params),
            "fingerprint_keys": list(self._fingerprint_keys),
            "pins": {},
            "parent": self._parent,
            "bench_run_version": __version__,
            "env": collect_env_block(),
        }
        self.ledger._put_bytes(path / "config.toml", toml_bytes(snap))
        self.collector.seal(
            self.scope,
            metadata=meta,
            metrics=dict(self._metrics),
            log="",
        )
        self._cpu_t0 = time.process_time()
        self._wall_t0 = time.time()
        self._entered = True
        maybe_restore_running(path)
        self._heartbeat.start()

        if self._handoff_artifacts_in:
            for stem, src in self._handoff_artifacts_in.items():
                src_path = Path(src)
                dest_name = src_path.name if src_path.suffix else stem
                if not Path(dest_name).suffix and src_path.suffix:
                    dest_name = f"{stem}{src_path.suffix}"
                elif not Path(stem).suffix and src_path.suffix:
                    dest_name = f"{stem}{src_path.suffix}"
                else:
                    dest_name = Path(stem).name
                    if src_path.suffix and not Path(dest_name).suffix:
                        dest_name = f"{dest_name}{src_path.suffix}"
                try:
                    data = self.ledger.persistence.read_path_or_file(src_path)
                    self.ledger.put_output(rid, f"handoff/{dest_name}", data)
                except (FileNotFoundError, KeyError, ValueError):
                    pass
                self.handoff_artifacts[stem] = path / "handoff" / dest_name

        self.write_to_log(f"run started id={rid} fingerprint={self._fingerprint}")
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if not self._entered:
            return False
        if self._status == "running":
            if exc_type is PreflightCancel:
                self._mark_cancelled(str(exc) if exc else "preflight cancel")
                return True
            if exc_type is not None:
                self.fail(exc)
            else:
                self.complete()
        return False

    def _flush_meta(self, **updates: Any) -> None:
        meta = self.ledger._get_json(self.dir / "metadata.json")
        meta.update(updates)
        meta["updated_at"] = utc_now_iso()
        meta["pins"] = dict(self._pins)
        self.ledger._put_json(self.dir / "metadata.json", meta)

    def _require_running(self) -> None:
        if self._status != "running":
            raise RuntimeError(f"run is {self._status}, expected running")

    def _emit_metrics(self) -> None:
        self.collector.emit(self.scope, MetricSet(dict(self._metrics)))

    def _maybe_record_cpu_s(self) -> None:
        """Harness process-CPU seconds for this attempt; skip if the runner set ``cpu_s``."""
        t0 = getattr(self, "_cpu_t0", None)
        if t0 is None:
            return
        cell = self._metrics.setdefault("cell", {})
        if "cpu_s" in cell:
            return
        cell["cpu_s"] = time.process_time() - t0

    def _harness_wall_s(self) -> float | None:
        t0 = getattr(self, "_wall_t0", None)
        if t0 is None:
            return None
        return max(0.0, time.time() - t0)

    def _apply_timing_before_stop(self) -> None:
        """Persist pause/wall/active from the heartbeat into metrics + metadata."""
        snap = self._heartbeat.snapshot()
        wall = self._harness_wall_s()
        cell = self._metrics.setdefault("cell", {})
        # Build a meta patch via apply_pause_snapshot, then flush with status fields.
        meta_patch: dict[str, Any] = {}
        apply_pause_snapshot(meta_patch, cell, snap, wall_s=wall)
        self._timing_meta_patch = meta_patch

    # --- preflight ---

    def check_config(self) -> bool:
        """Structural defaults. Override for custom checks."""
        if not self._name:
            raise PreflightCancel("run name is required")
        data_sec = self._config_data.get("data") or {}
        root = data_sec.get("root")
        if root:
            p = Path(root)
            if not p.is_absolute():
                candidates = [
                    workspace_root() / p,
                    workspace_root() / "bench_run" / p,
                ]
                if not any(c.exists() for c in candidates):
                    raise PreflightCancel(f"data.root does not exist: {root}")
        return True

    def preflight(self) -> bool:
        self._require_running()
        try:
            ok = self.check_config()
            if ok is False:
                raise PreflightCancel("check_config returned False")
            if self._preflight_hook is not None:
                hook_ok = self._preflight_hook(self)
                if hook_ok is False:
                    raise PreflightCancel("preflight_hook returned False")
        except PreflightCancel as exc:
            self._mark_cancelled(str(exc) or "preflight cancel")
            raise
        return True

    def _mark_cancelled(self, reason: str = "") -> None:
        self._status = "cancelled"
        now = utc_now_iso()
        self._maybe_record_cpu_s()
        self._apply_timing_before_stop()
        self._emit_metrics()
        patch = getattr(self, "_timing_meta_patch", None) or {}
        self._flush_meta(status="cancelled", finished_at=now, error=reason or None, **patch)
        try:
            self.ledger.cancel_cell(self.id, reason)
        except Exception:
            pass
        self._heartbeat.stop()
        self.write_to_log(f"cancelled: {reason}")

    # --- telemetry ---

    def add_metric(self, key: str, value: Any) -> None:
        self._require_running()
        self._metrics.setdefault("cell", {})[key] = value
        self._emit_metrics()

    def add_item_metric(self, item_id: str, key: str, value: Any) -> None:
        self._require_running()
        items = self._metrics.setdefault("items", {})
        items.setdefault(item_id, {})[key] = value
        self._emit_metrics()

    def add_item_metrics(self, item_id: str, mapping: dict[str, Any]) -> None:
        self._require_running()
        items = self._metrics.setdefault("items", {})
        items.setdefault(item_id, {}).update(mapping)
        self._emit_metrics()

    def get_metrics(self) -> dict:
        return self._metrics

    def write_to_log(self, msg: str) -> None:
        if self._scope is None:
            return
        self.collector.emit(self._scope, LogLine(msg))

    def progress_line(self, msg: str) -> None:
        if self._scope is None:
            return
        self.collector.emit(self._scope, ProgressLine(msg))

    def progress(
        self,
        step: int,
        total: int | None = None,
        *,
        log: bool = False,
        rate: float | None = None,
        eta_s: float | None = None,
        elapsed: float | None = None,
        **extra: Any,
    ) -> None:
        """Write ``progress.json`` for ``bench-run results status`` (step/total/rate/ETA).

        Does not append to ``log.txt`` unless ``log=True``.
        """
        self._require_running()
        from bench_run.heartbeat import write_progress

        write_progress(
            self.dir,
            step=step,
            total=total,
            rate=rate,
            eta_s=eta_s,
            elapsed=elapsed,
            **extra,
        )
        if log:
            if total is not None:
                self.progress_line(f"progress {int(step)}/{int(total)}")
            else:
                self.progress_line(f"progress step={int(step)}")

    def set_env(self, mapping: dict[str, Any]) -> None:
        """Merge app-supplied keys into ``metadata.env`` (thread counts, etc.)."""
        self._require_running()
        meta = self.ledger._get_json(self.dir / "metadata.json")
        env = dict(meta.get("env") or {})
        for k, v in mapping.items():
            if v is not None:
                env[str(k)] = v
        meta["env"] = env
        meta["updated_at"] = utc_now_iso()
        self.ledger._put_json(self.dir / "metadata.json", meta)

    @contextmanager
    def progress_bar(
        self,
        total: int | None = None,
        *,
        title: str | None = None,
        console: bool | None = None,
        tty_bar: bool | None = None,
    ) -> Iterator[Any]:
        with self.collector.progress_bar(
            self.scope, total, title=title, tty_bar=tty_bar
        ) as bar:
            yield bar

    # --- orchestration IO (Ledger) ---

    def output_path(self, *parts: str) -> Path:
        self._require_running()
        out = self.dir.joinpath("output", *parts)
        out.parent.mkdir(parents=True, exist_ok=True)
        return out

    def write_output(self, name: str, data: bytes | str) -> Path:
        self._require_running()
        raw = data.encode("utf-8") if isinstance(data, str) else data
        self.ledger.put_output(self.id, f"output/{name}", raw)
        return self.dir / "output" / name

    def pin_artifact(self, stem: str, path: str | Path) -> None:
        self._require_running()
        p = Path(path)
        if p.is_absolute():
            try:
                rel = p.relative_to(self.dir)
            except ValueError:
                rel = p
            rel_s = str(rel).replace("\\", "/")
        else:
            rel_s = str(path).replace("\\", "/")
        self._pins[stem] = rel_s
        self._flush_meta()

    def complete(self) -> None:
        if self._status != "running":
            return
        self._status = "complete"
        now = utc_now_iso()
        self._maybe_record_cpu_s()
        self._apply_timing_before_stop()
        self._emit_metrics()
        patch = getattr(self, "_timing_meta_patch", None) or {}
        try:
            self._flush_meta(status="complete", finished_at=now, **patch)
            self.ledger.complete_cell(self.id)
        finally:
            self._heartbeat.stop()
        self.write_to_log("complete")

    def fail(self, exc: BaseException | None = None) -> None:
        if self._status != "running":
            return
        self._status = "failed"
        now = utc_now_iso()
        err = ""
        if exc is not None:
            err = f"{type(exc).__name__}: {exc}"
            self.write_to_log(err)
            self.write_to_log(traceback.format_exc())
        self._maybe_record_cpu_s()
        self._apply_timing_before_stop()
        self._emit_metrics()
        patch = getattr(self, "_timing_meta_patch", None) or {}
        try:
            self._flush_meta(status="failed", finished_at=now, error=err or None, **patch)
            self.ledger.fail_cell(self.id, err or "failed")
        finally:
            self._heartbeat.stop()
        self.write_to_log("failed")

    # --- repeats / retries ownership ---

    def fill_reuse(self, cell_state: dict[str, Any]) -> None:
        """Fill completed_cell_ids from ledger fingerprint matches."""
        cell_state["fingerprint"] = self._fingerprint
        if cell_state.get("config_stem") is None:
            cell_state["config_stem"] = self._config_stem
        cell_state["target_repeats"] = self._repeats
        if not reuse_enabled(self._reuse):
            return
        needed = self._repeats - len(cell_state.get("completed_cell_ids") or [])
        if needed <= 0:
            return
        found = self.ledger.find_completed_cells(
            self._fingerprint,
            limit=needed,
        )
        have = set(cell_state.get("completed_cell_ids") or [])
        for rid in found:
            if rid in have:
                continue
            cell_state.setdefault("completed_cell_ids", []).append(rid)
            cell_state.setdefault("reused_cell_ids", []).append(rid)
            have.add(rid)
            if len(cell_state["completed_cell_ids"]) >= self._repeats:
                break

    def enqueue_shortfall(
        self,
        cell_state: dict[str, Any],
        *,
        ablation_id: str,
        cell_id: str,
        parent_extra: dict[str, Any] | None = None,
    ) -> None:
        """Distributed: reuse then enqueue one CellSpec per remaining shortfall attempt."""
        self.fill_reuse(cell_state)
        if len(cell_state.get("completed_cell_ids") or []) >= self._repeats:
            cell_state["status"] = "ok"
            return

        cell_state["status"] = "running"
        in_flight = 0
        if hasattr(self.ledger, "queue"):
            try:
                in_flight = self.ledger.queue.in_flight_for_cell(ablation_id, cell_id)
            except Exception:
                in_flight = 0
        shortfall = (
            self._repeats
            - len(cell_state.get("completed_cell_ids") or [])
            - in_flight
        )
        config_toml = tomli_w.dumps(self._config_data)
        for i in range(max(0, shortfall)):
            if len(cell_state.get("failed_cell_ids") or []) >= self._max_failures:
                break
            repeat_index = (
                len(cell_state.get("completed_cell_ids") or [])
                + len(cell_state.get("failed_cell_ids") or [])
                + in_flight
                + i
            )
            parent = {
                "layer": "ablation",
                "id": ablation_id,
                "cell_id": cell_id,
                "repeat_index": repeat_index,
            }
            if parent_extra:
                parent.update(parent_extra)
            # Queue accounting keys stay authoritative; parent_extra may set layer / extras.
            parent["id"] = ablation_id
            parent["cell_id"] = cell_id
            parent["repeat_index"] = repeat_index
            stem = cell_state.get("config_stem") or self._config_stem
            rid, _path = self.ledger.allocate_cell_dir(str(stem))
            spec = {
                "cell_id": rid,
                "config_stem": stem,
                "config_toml": config_toml,
                "params": dict(self._params),
                "fingerprint": self._fingerprint,
                "code_ref": self._code_ref,
                "inputs_fp": self._inputs_fp,
                "tags": list(self._tags),
                "handoff_artifacts": {},
                "parent": parent,
                "lease_s": 300,
                "name": self._name or stem,
            }
            self.ledger.create_cell(spec)
            self.ledger.enqueue_cell(spec)

    def execute(
        self,
        runner: Callable[[CellRun], None],
        *,
        cell_state: dict[str, Any] | None = None,
        parent_base: dict[str, Any] | None = None,
        progress: Callable[[str], None] | None = None,
        after_attempt: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Own the shortfall loop: reuse → attempts until repeats or max_failures."""
        if self._entered:
            raise RuntimeError("CellRun.execute() cannot run on an entered attempt")

        state = cell_state or empty_cell_state(
            "cell",
            target_repeats=self._repeats,
            config_stem=self._config_stem,
            fingerprint=self._fingerprint,
        )
        cell_id = state.get("id") or "cell"
        self.fill_reuse(state)

        if len(state.get("completed_cell_ids") or []) >= self._repeats:
            state["status"] = "ok"
            if state.get("reused_cell_ids") and progress:
                progress(
                    f"cell={cell_id} reuse filled "
                    f"completed={len(state['completed_cell_ids'])}/{self._repeats}"
                )
            return state

        state["status"] = "running"
        if after_attempt:
            after_attempt(state)

        while (
            len(state.get("completed_cell_ids") or []) < self._repeats
            and len(state.get("failed_cell_ids") or []) < self._max_failures
            and state.get("status") != "cancelled"
        ):
            repeat_index = len(state["completed_cell_ids"]) + len(state["failed_cell_ids"])
            parent = dict(parent_base or self._parent or {})
            parent.setdefault("layer", parent.get("layer") or "cell")
            parent["repeat_index"] = repeat_index
            if "cell_id" not in parent:
                parent["cell_id"] = cell_id

            attempt = CellRun(
                self._config_data,
                name=self._name,
                config_stem=self._config_stem,
                ledger=self.ledger,
                collector=self.collector,
                preflight_hook=self._preflight_hook,
                parent=parent,
                params_overlay=self._params_overlay,
                handoff_artifacts=self._handoff_artifacts_in or None,
                fingerprint=self._fingerprint,
                code_ref=self._code_ref,
                inputs_fp=self._inputs_fp,
                reuse=self._reuse,
                tags=list(self._tags),
                repeats=1,
                max_failures=1,
            )
            attempt.__enter__()
            try:
                try:
                    attempt.preflight()
                except PreflightCancel:
                    state.setdefault("cancelled_cell_ids", []).append(attempt.id)
                    state["status"] = "cancelled"
                    attempt.__exit__(PreflightCancel, PreflightCancel(), None)
                    if progress:
                        progress(f"cell={cell_id} run={attempt.id} status=cancelled")
                    break
                try:
                    runner(attempt)
                except Exception as exc:
                    attempt.__exit__(type(exc), exc, exc.__traceback__)
                    if attempt.status == "cancelled":
                        state.setdefault("cancelled_cell_ids", []).append(attempt.id)
                        state["status"] = "cancelled"
                        if progress:
                            progress(f"cell={cell_id} run={attempt.id} status=cancelled")
                        break
                    state.setdefault("failed_cell_ids", []).append(attempt.id)
                    if progress:
                        progress(f"cell={cell_id} run={attempt.id} status=failed")
                    if after_attempt:
                        after_attempt(state)
                    continue
                attempt.__exit__(None, None, None)
                if attempt.status == "complete":
                    state.setdefault("completed_cell_ids", []).append(attempt.id)
                    if progress:
                        progress(
                            f"cell={cell_id} run={attempt.id} status=complete "
                            f"completed={len(state['completed_cell_ids'])}/{self._repeats}"
                        )
                elif attempt.status == "cancelled":
                    state.setdefault("cancelled_cell_ids", []).append(attempt.id)
                    state["status"] = "cancelled"
                    if progress:
                        progress(f"cell={cell_id} run={attempt.id} status=cancelled")
                    break
                elif attempt.status == "failed":
                    state.setdefault("failed_cell_ids", []).append(attempt.id)
                    if progress:
                        progress(f"cell={cell_id} run={attempt.id} status=failed")
                else:
                    state.setdefault("failed_cell_ids", []).append(attempt.id)
                    if progress:
                        progress(f"cell={cell_id} run={attempt.id} status={attempt.status}")
            except PreflightCancel:
                state["status"] = "cancelled"
                if attempt.id not in (state.get("cancelled_cell_ids") or []):
                    state.setdefault("cancelled_cell_ids", []).append(attempt.id)
                break

            if after_attempt:
                after_attempt(state)

        finalize_cell_status(state, repeats=self._repeats, max_failures=self._max_failures)
        return state

    @classmethod
    def resume(cls, results_dir: str | Path, **kwargs: Any) -> CellRun | None:
        """Reopen a running CellRun dir; terminal → return None (no-op)."""
        d = Path(results_dir)
        ledger = kwargs.get("ledger") or LocalFsLedger()
        try:
            meta = ledger._get_json(d / "metadata.json")
        except KeyError:
            return None
        status = meta.get("status")
        if status in ("complete", "failed", "cancelled"):
            return None
        try:
            import tomllib

            raw = ledger.persistence.get(ledger._key(d / "config.toml"))
            data = tomllib.loads(raw.decode("utf-8"))
        except Exception:
            data = {"cell": {"name": meta.get("name")}}
        run = cls(data, name=meta.get("name"), **kwargs)
        run.ledger = ledger
        run._id = meta["id"]
        run._dir = d
        run._status = "running"
        run._entered = True
        run._fingerprint = meta.get("fingerprint") or run._fingerprint
        if meta.get("code_ref"):
            run._code_ref = meta.get("code_ref")
        run._pins = dict(meta.get("pins") or {})
        run._bind_scope()
        run.ledger.register_cell_dir(run._id, d)
        # cpu_s / wall_s on a resumed run cover only this segment.
        run._cpu_t0 = time.process_time()
        run._wall_t0 = time.time()
        if "env" not in meta:
            try:
                meta["env"] = collect_env_block()
                meta["updated_at"] = utc_now_iso()
                ledger._put_json(d / "metadata.json", meta)
            except Exception:
                pass
        run._heartbeat.start()
        return run


