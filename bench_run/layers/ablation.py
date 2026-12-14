"""AblationRun: cell shortfall, reuse, stats/compare/figures."""

from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from bench_run.config import (
    ConfigError,
    load_toml,
    resolve_code_ref,
    resolve_config_path,
    resolve_ablation_config_path,
    resolve_inputs_fp,
    section_name,
    toml_bytes,
    workspace_root,
)
from bench_run.fingerprint import compute_fingerprint
from bench_run.fs import utc_now_iso
from bench_run.ledger.local import LocalFsLedger
from bench_run.layers.cell import CellRun
from bench_run.reporting.ablation import build_ablation_reports, build_compare_and_figures
from bench_run.reporting.figures import resolve_figure_options
from bench_run.reporting.options import (
    load_sealed_reporting_options,
    reporting_options_from_layer_section,
    reporting_toml_bytes,
)
from bench_run.heartbeat import with_heartbeat, write_progress
from bench_run.collector.base import LogLine, ProgressLine, Scope
from bench_run.collector.local import LocalCollector
from bench_run.reuse import resolve_reuse
from bench_run.version import __version__


def _is_distributed_ledger(ledger: Any) -> bool:
    return bool(getattr(ledger, "distributed", False))


class AblationRun:
    def __init__(
        self,
        config: str | Path | dict,
        *,
        name: str | None = None,
        cell_ids: list[str] | None = None,
        ledger: Any | None = None,
        repeats: int | None = None,
        max_failures: int | None = None,
        log_to_console: bool = True,
        tty_bar: bool | None = None,
        collector: Any | None = None,
        preflight_hook: Callable[[CellRun], bool | None] | None = None,
        code_ref: str | None = None,
        inputs_fp: str | None = None,
        reuse: str | None = None,
        tags: list[str] | None = None,
    ) -> None:
        self.ledger = ledger or LocalFsLedger()
        self.collector = collector or LocalCollector(
            log_to_console=log_to_console,
            tty_bar=tty_bar,
            persistence=getattr(self.ledger, "persistence", None),
        )
        self._preflight_hook = preflight_hook
        self._cell_ids_filter = list(cell_ids) if cell_ids is not None else None
        self._config_path: Path | None = None
        self._scope: Scope | None = None
        self._code_ref = resolve_code_ref(code_ref)
        self._inputs_fp = resolve_inputs_fp(inputs_fp)

        if isinstance(config, dict):
            self._config_data = dict(config)
            self._config_stem = name or section_name(self._config_data, "ablation") or "ablation"
        else:
            try:
                resolved = resolve_ablation_config_path(config)
            except ConfigError:
                p = Path(config)
                resolved = p if p.is_absolute() else (workspace_root() / p)
                if not resolved.is_file():
                    raise
            self._config_path = resolved
            self._config_data = load_toml(resolved)
            self._config_stem = resolved.stem

        msec = dict(self._config_data.get("ablation") or {})
        self._name = name or msec.get("name") or self._config_stem
        self._repeats = int(repeats if repeats is not None else msec.get("repeats", 1))
        if max_failures is not None:
            self._max_failures = int(max_failures)
        elif "max_failures" in msec:
            self._max_failures = int(msec["max_failures"])
        else:
            self._max_failures = self._repeats
        self._reuse = resolve_reuse(reuse, msec.get("reuse"))
        self._tags = list(tags) if tags is not None else list(msec.get("tags") or [])
        _rep = reporting_options_from_layer_section(msec)
        self._reporting = _rep
        self._stats_options = _rep.stats
        self._figure_options = _rep.figures
        self._figure_metrics = list(self._figure_options.metrics)
        cells = list(msec.get("cells") or [])
        self._cells_cfg = cells
        self._baseline_cell = msec.get("baseline_cell") or (cells[0]["id"] if cells else None)

        self._id: str | None = None
        self._dir: Path | None = None
        self._status = "constructed"
        self._manifest: dict[str, Any] = {}
        self._resuming = False

    @property
    def id(self) -> str:
        if self._id is None:
            raise RuntimeError("AblationRun not opened")
        return self._id

    @property
    def dir(self) -> Path:
        if self._dir is None:
            raise RuntimeError("AblationRun not opened")
        return self._dir

    @property
    def status(self) -> str:
        return self._status

    def __enter__(self) -> AblationRun:
        self._open_new()
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def _bind_scope(self) -> Scope:
        assert self._id is not None
        self._scope = Scope(layer="ablation", id=self._id, dir=self._dir)
        return self._scope

    def _open_new(self) -> None:
        mid, path = self.ledger.allocate_ablation_dir(str(self._name))
        self._id = mid
        self._dir = path
        self._status = "running"
        self._bind_scope()
        now = utc_now_iso()
        self.ledger._put_bytes(path / "config.toml", toml_bytes(self._config_data))
        self.ledger._put_bytes(path / "reporting.toml", reporting_toml_bytes(self._reporting))
        self.ledger._put_bytes(path / "log.txt", b"")
        meta = {
            "id": mid,
            "layer": "ablation",
            "status": "running",
            "config_stem": self._config_stem,
            "name": self._name,
            "code_ref": self._code_ref,
            "inputs_fp": self._inputs_fp,
            "created_at": now,
            "updated_at": now,
            "finished_at": None,
            "paths": {
                "dir": self.ledger._rel(path),
                "config": "config.toml",
                "reporting": "reporting.toml",
                "log": "log.txt",
            },
            "bench_run_version": __version__,
        }
        self.ledger.put_layer_metadata(mid, meta)
        cells_out = []
        for cell in self._cells_cfg:
            cid = cell["id"]
            if self._cell_ids_filter is not None and cid not in self._cell_ids_filter:
                continue
            cells_out.append(
                {
                    "id": cid,
                    "config_stem": Path(str(cell.get("config", ""))).stem,
                    "fingerprint": None,
                    "status": "pending",
                    "target_repeats": self._repeats,
                    "completed_cell_ids": [],
                    "failed_cell_ids": [],
                    "cancelled_cell_ids": [],
                    "reused_cell_ids": [],
                }
            )
        self._manifest = {
            "ablation_id": mid,
            "config_stem": self._config_stem,
            "repeats": self._repeats,
            "max_failures": self._max_failures,
            "baseline_cell": self._baseline_cell,
            "cells": cells_out,
            "updated_at": now,
        }
        self.ledger.put_manifest(mid, self._manifest)

    def _save_manifest(self) -> None:
        self._manifest["updated_at"] = utc_now_iso()
        self.ledger.put_manifest(self.id, self._manifest)

    def write_to_log(self, msg: str) -> None:
        if self._scope is None:
            return
        self.collector.emit(self._scope, LogLine(msg))

    def progress_line(self, msg: str) -> None:
        if self._scope is None:
            return
        self.collector.emit(self._scope, ProgressLine(msg))

    @contextmanager
    def progress_bar(
        self,
        total: int | None = None,
        *,
        title: str | None = None,
        console: bool | None = None,
        tty_bar: bool | None = None,
    ) -> Iterator[Any]:
        assert self._scope is not None
        with self.collector.progress_bar(
            self._scope, total, title=title, tty_bar=tty_bar
        ) as bar:
            yield bar

    def _cell_terminal_count(self, cell: dict[str, Any]) -> int:
        return (
            len(cell.get("completed_cell_ids") or [])
            + len(cell.get("failed_cell_ids") or [])
            + len(cell.get("cancelled_cell_ids") or [])
        )

    def _progress_done(self) -> int:
        return sum(self._cell_terminal_count(c) for c in self._manifest.get("cells") or [])

    def _progress_total_target(self) -> int:
        """Upper bound: target_repeats per active cell (cancellations may finish early)."""
        n = 0
        for cell in self._manifest.get("cells") or []:
            if cell.get("status") == "cancelled" and not cell.get("completed_cell_ids"):
                n += max(1, self._cell_terminal_count(cell))
                continue
            n += int(cell.get("target_repeats") or self._repeats)
        return max(n, self._progress_done())

    def _write_layer_progress(self) -> None:
        """Mirror repeat k/n into ``progress.json`` for ``results status``."""
        if self._dir is None:
            return
        done = self._progress_done()
        total = self._progress_total_target()
        try:
            write_progress(
                self._dir,
                step=done,
                total=total,
                layer="ablation",
                cells_ok=sum(
                    1 for c in (self._manifest.get("cells") or []) if c.get("status") == "ok"
                ),
                cells_n=len(self._manifest.get("cells") or []),
            )
        except Exception:
            pass

    def _cell_cfg(self, cell_id: str) -> dict[str, Any]:
        for c in self._cells_cfg:
            if c["id"] == cell_id:
                return c
        raise KeyError(cell_id)

    def _resolve_cell_run_config(self, cell: dict[str, Any]) -> tuple[Path | dict, str, dict]:
        cfg_ref = cell.get("config")
        if cfg_ref is None:
            raise ConfigError(f"cell {cell.get('id')} missing config")
        path = resolve_config_path(cfg_ref)
        data = load_toml(path)
        return path, path.stem, data

    def _cell_params(self, cell: dict[str, Any], run_data: dict[str, Any]) -> dict[str, Any]:
        params = dict(run_data.get("params") or {})
        overlay = dict(cell.get("params") or {})
        params.update(overlay)
        return params

    def _cell_fingerprint(self, cell: dict[str, Any]) -> tuple[str, dict, dict, list[str]]:
        path, stem, data = self._resolve_cell_run_config(cell)
        params = self._cell_params(cell, data)
        from bench_run.config import cell_section

        keys = list(cell_section(data).get("fingerprint_keys") or [])
        fp = compute_fingerprint(
            stem,
            params,
            keys,
            code_ref=self._code_ref,
            inputs_fp=self._inputs_fp,
        )
        return fp, data, params, keys

    def _cell_run(
        self,
        cell_cfg: dict[str, Any],
        run_data: dict[str, Any],
        fp: str,
        *,
        handoff_artifacts: dict[str, Path] | None = None,
    ) -> CellRun:
        cell_tags = list(cell_cfg.get("tags") or self._tags or [])
        return CellRun(
            run_data,
            name=(run_data.get("cell") or {}).get("name")
            or Path(str(cell_cfg.get("config", ""))).stem,
            config_stem=Path(str(cell_cfg.get("config", ""))).stem or None,
            ledger=self.ledger,
            collector=self.collector.with_options(tty_bar=False),
            preflight_hook=self._preflight_hook,
            params_overlay=dict(cell_cfg.get("params") or {}),
            fingerprint=fp,
            code_ref=self._code_ref,
            inputs_fp=self._inputs_fp,
            reuse=self._reuse,
            tags=cell_tags,
            handoff_artifacts=handoff_artifacts,
            repeats=self._repeats,
            max_failures=self._max_failures,
        )

    @with_heartbeat
    def execute(
        self,
        runner: Callable[[CellRun], None] | None = None,
        *,
        distributed: bool = False,
    ) -> AblationRun:
        if self._dir is None:
            self._open_new()
        assert self._dir is not None and self._id is not None

        use_dist = (
            distributed
            or runner is None
            or _is_distributed_ledger(self.ledger)
        )
        if use_dist:
            return self._execute_distributed()

        assert runner is not None
        self.progress_line(
            f"ablation start id={self.id} cells={len(self._manifest['cells'])} "
            f"repeats={self._repeats}"
        )
        total = self._progress_total_target()
        with self.progress_bar(total, title=f"ablation:{self._name}") as bar:
            done = self._progress_done()
            for _ in range(done):
                bar()
            for cell_entry in self._manifest["cells"]:
                before = self._cell_terminal_count(cell_entry)
                self._drive_cell(cell_entry, runner)
                self._save_manifest()
                after = self._cell_terminal_count(cell_entry)
                for _ in range(max(0, after - before)):
                    bar()
                self._write_layer_progress()
                self.progress_line(
                    f"cell={cell_entry['id']} → {cell_entry['status']} "
                    f"completed={len(cell_entry['completed_cell_ids'])}/{self._repeats}"
                )

        self._write_aggregates()
        self._status = "complete"
        now = utc_now_iso()
        meta = self.ledger.get_layer_metadata(self.id)
        meta["status"] = "complete"
        meta["finished_at"] = now
        if getattr(self, "_figures_error", None):
            meta["figures_error"] = self._figures_error
        self.ledger.put_layer_metadata(self.id, meta)
        self.progress_line(f"ablation complete id={self.id}")
        return self

    def _all_cells_terminal(self) -> bool:
        for cell in self._manifest["cells"]:
            st = cell.get("status")
            if st in ("ok", "failed", "cancelled", "partial"):
                continue
            if len(cell.get("completed_cell_ids") or []) >= self._repeats:
                continue
            if len(cell.get("failed_cell_ids") or []) >= self._max_failures:
                continue
            if cell.get("cancelled_cell_ids"):
                continue
            return False
        return True

    def _enqueue_cell_shortfall(self, cell_entry: dict[str, Any]) -> None:
        cell_id = cell_entry["id"]
        cell_cfg = self._cell_cfg(cell_id)
        fp, run_data, _params, _keys = self._cell_fingerprint(cell_cfg)
        cell_entry["fingerprint"] = fp
        cell_entry["config_stem"] = Path(str(cell_cfg.get("config", ""))).stem
        cell = self._cell_run(cell_cfg, run_data, fp)
        cell.enqueue_shortfall(cell_entry, ablation_id=self.id, cell_id=cell_id)

    def _execute_distributed(self) -> AblationRun:
        self.progress_line(
            f"ablation start (distributed) id={self.id} "
            f"cells={len(self._manifest['cells'])} repeats={self._repeats}"
        )
        for cell_entry in self._manifest["cells"]:
            if cell_entry.get("status") in ("ok", "cancelled"):
                continue
            self._enqueue_cell_shortfall(cell_entry)
            self._save_manifest()

        total = self._progress_total_target()
        last_line_at = 0.0
        with self.progress_bar(total, title=f"ablation:{self._name}") as bar:
            reported = 0
            done = self._progress_done()
            while reported < done:
                bar()
                reported += 1

            if not self._all_cells_terminal():
                while not self._all_cells_terminal():
                    self.ledger.wait_ablation_terminal(self.id, timeout_s=2.0)
                    try:
                        self._manifest = self.ledger.get_manifest(self.id)
                    except Exception:
                        pass
                    done = self._progress_done()
                    while reported < done:
                        bar()
                        reported += 1
                    self._write_layer_progress()
                    now = time.monotonic()
                    if now - last_line_at >= 1.0:
                        last_line_at = now
                        cells = self._manifest.get("cells") or []
                        ok_n = sum(1 for c in cells if c.get("status") == "ok")
                        self.progress_line(
                            f"waiting cells_ok={ok_n}/{len(cells)} "
                            f"runs_done={done}/{total}"
                        )
                    if self._all_cells_terminal():
                        break

        try:
            self._manifest = self.ledger.get_manifest(self.id)
        except Exception:
            pass

        for cell_entry in self._manifest.get("cells") or []:
            self.progress_line(
                f"cell={cell_entry['id']} → {cell_entry.get('status')} "
                f"completed={len(cell_entry.get('completed_cell_ids') or [])}/{self._repeats}"
            )

        try:
            self.ledger.get_ablation_stats(self.id)
        except Exception:
            self._write_aggregates()

        self._status = "complete"
        now = utc_now_iso()
        meta = self.ledger.get_layer_metadata(self.id)
        meta["status"] = "complete"
        meta["finished_at"] = now
        if getattr(self, "_figures_error", None):
            meta["figures_error"] = self._figures_error
        self.ledger.put_layer_metadata(self.id, meta)
        if hasattr(self.ledger, "signal_ablation_terminal"):
            self.ledger.signal_ablation_terminal(self.id)
        self.progress_line(f"ablation complete id={self.id}")
        return self

    def _drive_cell(
        self,
        cell_entry: dict[str, Any],
        runner: Callable[[CellRun], None],
    ) -> None:
        cell_id = cell_entry["id"]
        cell_cfg = self._cell_cfg(cell_id)
        fp, run_data, _params, _keys = self._cell_fingerprint(cell_cfg)
        cell_entry["fingerprint"] = fp
        cell_entry["config_stem"] = Path(str(cell_cfg.get("config", ""))).stem
        cell = self._cell_run(cell_cfg, run_data, fp)
        cell.execute(
            runner,
            cell_state=cell_entry,
            parent_base={"layer": "ablation", "id": self.id, "cell_id": cell_id},
            progress=self.progress_line,
            after_attempt=lambda _state: (
                self._save_manifest(),
                self._write_layer_progress(),
            ),
        )

    def _load_cell_metrics(self, rid: str) -> dict[str, Any]:
        try:
            path = self.ledger.cell_dir(rid)
            m = self.ledger._get_json(path / "metrics.json")
        except Exception:
            return {}
        return dict((m or {}).get("cell") or {})

    def _note_figures_error(self, errors: list[str]) -> None:
        """Warn and remember (``metadata.figures_error``) that figures were skipped."""
        if not errors:
            return
        msg = "; ".join(errors)
        self._figures_error = msg
        self.write_to_log(f"warning: figures skipped: {msg}")

    def _write_aggregates(self) -> None:
        cell_metrics: dict[str, list[dict[str, Any]]] = {}
        for cell in self._manifest["cells"]:
            runs = [self._load_cell_metrics(rid) for rid in cell["completed_cell_ids"]]
            cell_metrics[cell["id"]] = runs
        baseline = self._baseline_cell or (
            self._manifest["cells"][0]["id"] if self._manifest["cells"] else ""
        )
        fig_errors: list[str] = []
        stats, compare, figs = build_ablation_reports(
            cell_metrics,
            baseline_cell=baseline,
            figure_options=self._figure_options,
            stats_options=getattr(self, "_stats_options", None),
            figures_errors=fig_errors,
        )
        # Tables first: figures are best-effort and never block aggregates or status.
        self.ledger.put_ablation_stats(self.id, stats)
        self.ledger.put_ablation_compare(self.id, compare)
        self._note_figures_error(fig_errors)
        for name, png in figs:
            try:
                self.ledger.put_ablation_figure(self.id, name, png)
            except Exception:
                pass

    def compare(self) -> dict[str, Any]:
        """Rebuild compare and figures from existing stats."""
        stats = self.ledger.get_ablation_stats(self.id)
        baseline = self._baseline_cell or (
            self._manifest.get("baseline_cell")
            or (self._manifest["cells"][0]["id"] if self._manifest.get("cells") else "")
        )
        fig_errors: list[str] = []
        compare, figs = build_compare_and_figures(
            stats,
            baseline_cell=baseline,
            figure_options=self._figure_options,
            figures_errors=fig_errors,
        )
        self.ledger.put_ablation_compare(self.id, compare)
        self._note_figures_error(fig_errors)
        for name, png in figs:
            try:
                self.ledger.put_ablation_figure(self.id, name, png)
            except Exception:
                pass
        return compare

    @classmethod
    def resume(
        cls,
        dir: str | Path,
        *,
        ledger: Any | None = None,
        collector: Any | None = None,
        log_to_console: bool = True,
        tty_bar: bool | None = None,
        preflight_hook: Callable[[CellRun], bool | None] | None = None,
    ) -> AblationRun:
        d = Path(dir)
        led = ledger or LocalFsLedger()
        meta = led._get_json(d / "metadata.json")
        led.register_ablation_dir(meta["id"], d)

        def _finish(m: AblationRun) -> AblationRun:
            m.collector = collector or LocalCollector(
                log_to_console=log_to_console,
                tty_bar=tty_bar,
                persistence=getattr(m.ledger, "persistence", None),
            )
            m._preflight_hook = preflight_hook
            m._bind_scope()
            return m

        def _restore_identity(m: AblationRun, meta: dict, msec: dict) -> None:
            m._code_ref = resolve_code_ref(meta.get("code_ref"))
            m._inputs_fp = resolve_inputs_fp(meta.get("inputs_fp"))
            m._reuse = resolve_reuse(None, msec.get("reuse"))
            m._tags = list(meta.get("tags") or msec.get("tags") or [])

        if meta.get("status") in ("complete", "cancelled"):
            m = cls.__new__(cls)
            m.ledger = led
            m._id = meta["id"]
            m._dir = d
            m._status = meta["status"]
            m._config_data = load_toml(d / "config.toml")
            m._config_stem = meta.get("config_stem") or d.name
            m._name = meta.get("name") or m._config_stem
            m._manifest = m.ledger.get_manifest(meta["id"])
            m._repeats = m._manifest.get("repeats", 1)
            m._max_failures = m._manifest.get("max_failures", m._repeats)
            msec = dict(m._config_data.get("ablation") or {})
            m._cells_cfg = list(msec.get("cells") or [])
            m._baseline_cell = m._manifest.get("baseline_cell")
            _rep = load_sealed_reporting_options(d, msec)
            m._reporting = _rep
            m._stats_options = _rep.stats
            m._figure_options = _rep.figures
            m._figure_metrics = list(m._figure_options.metrics)
            m._cell_ids_filter = None
            m._config_path = d / "config.toml"
            m._resuming = True
            _restore_identity(m, meta, msec)
            return _finish(m)

        m = cls.__new__(cls)
        m.ledger = led
        m._id = meta["id"]
        m._dir = d
        m._status = "running"
        m._config_data = load_toml(d / "config.toml")
        m._config_stem = meta.get("config_stem") or d.name
        m._name = meta.get("name") or m._config_stem
        m._manifest = m.ledger.get_manifest(meta["id"])
        m._repeats = m._manifest.get("repeats", 1)
        m._max_failures = m._manifest.get("max_failures", m._repeats)
        msec = dict(m._config_data.get("ablation") or {})
        m._cells_cfg = list(msec.get("cells") or [])
        m._baseline_cell = m._manifest.get("baseline_cell")
        _rep = load_sealed_reporting_options(d, msec)
        m._reporting = _rep
        m._stats_options = _rep.stats
        m._figure_options = _rep.figures
        m._figure_metrics = list(m._figure_options.metrics)
        m._cell_ids_filter = None
        m._config_path = d / "config.toml"
        m._resuming = True
        _restore_identity(m, meta, msec)
        meta["status"] = "running"
        m.ledger.put_layer_metadata(meta["id"], meta)
        return _finish(m)
