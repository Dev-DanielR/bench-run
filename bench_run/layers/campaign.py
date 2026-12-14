"""CampaignRun: phases, select_winner, handoff."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from bench_run.fs import utc_now_iso
from bench_run.config import (
    ConfigError,
    load_toml,
    resolve_campaign_config_path,
    resolve_ablation_config_path,
    resolve_code_ref,
    resolve_inputs_fp,
    section_name,
    toml_bytes,
    workspace_root,
)
from bench_run.ledger.local import LocalFsLedger
from bench_run.layers.cell import CellRun, PreflightCancel
from bench_run.layers.ablation import AblationRun
from bench_run.collector.base import LogLine, ProgressLine, Scope
from bench_run.collector.local import LocalCollector
from bench_run.reporting.figures import render_campaign_summary, resolve_figure_options
from bench_run.heartbeat import with_heartbeat
from bench_run.reuse import resolve_reuse
from bench_run.version import __version__


class CampaignRun:
    def __init__(
        self,
        config: str | Path | dict,
        *,
        name: str | None = None,
        phase_ids: list[int | str] | None = None,
        ledger: Any | None = None,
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
        self._scope: Scope | None = None
        self._phase_ids_filter = (
            {str(p) for p in phase_ids} if phase_ids is not None else None
        )
        self._code_ref = resolve_code_ref(code_ref)
        self._inputs_fp = resolve_inputs_fp(inputs_fp)

        if isinstance(config, dict):
            self._config_data = dict(config)
            self._config_stem = name or section_name(self._config_data, "campaign") or "campaign"
        else:
            try:
                resolved = resolve_campaign_config_path(config)
            except ConfigError:
                p = Path(config)
                resolved = p if p.is_absolute() else (workspace_root() / p)
                if not resolved.is_file():
                    raise
            self._config_path = resolved
            self._config_data = load_toml(resolved)
            self._config_stem = resolved.stem

        csec = dict(self._config_data.get("campaign") or {})
        self._name = name or csec.get("name") or self._config_stem
        self._repeats = csec.get("repeats")
        self._max_failures = csec.get("max_failures")
        self._continue_on_fail = bool(csec.get("continue_on_fail", False))
        self._reuse = resolve_reuse(reuse, csec.get("reuse"))
        self._tags = list(tags) if tags is not None else list(csec.get("tags") or [])
        self._phases_cfg = list(csec.get("phases") or [])
        self._figure_options = resolve_figure_options(
            csec.get("figures") if isinstance(csec.get("figures"), dict) else None,
        )

        self._id: str | None = None
        self._dir: Path | None = None
        self._status = "constructed"
        self._manifest: dict[str, Any] = {}
        self._handoff: dict[str, Any] = {"params": {}, "artifacts": {}, "by_phase": {}}
        self._winners: dict[str, Any] = {"phases": {}}
        self._resuming = False

    @property
    def id(self) -> str:
        if self._id is None:
            raise RuntimeError("CampaignRun not opened")
        return self._id

    @property
    def dir(self) -> Path:
        if self._dir is None:
            raise RuntimeError("CampaignRun not opened")
        return self._dir

    @property
    def status(self) -> str:
        return self._status

    def __enter__(self) -> CampaignRun:
        self._open_new()
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def _bind_scope(self) -> Scope:
        assert self._id is not None
        self._scope = Scope(layer="campaign", id=self._id, dir=self._dir)
        return self._scope

    def _open_new(self) -> None:
        cid, path = self.ledger.allocate_campaign_dir(str(self._name))
        self._id = cid
        self._dir = path
        self._status = "running"
        self._bind_scope()
        now = utc_now_iso()
        self.ledger._put_bytes(path / "config.toml", toml_bytes(self._config_data))
        self.ledger._put_bytes(path / "log.txt", b"")
        meta = {
            "id": cid,
            "layer": "campaign",
            "status": "running",
            "config_stem": self._config_stem,
            "name": self._name,
            "code_ref": self._code_ref,
            "inputs_fp": self._inputs_fp,
            "tags": list(self._tags),
            "created_at": now,
            "updated_at": now,
            "finished_at": None,
            "paths": {
                "dir": self.ledger._rel(path),
                "config": "config.toml",
                "log": "log.txt",
            },
            "bench_run_version": __version__,
        }
        self.ledger.put_layer_metadata(cid, meta)
        phases = []
        for ph in self._phases_cfg:
            pid = ph["id"]
            status = "pending"
            if self._phase_ids_filter is not None and str(pid) not in self._phase_ids_filter:
                status = "skipped"
            phases.append(
                {
                    "id": pid,
                    "name": ph.get("name"),
                    "ablation_stem": Path(str(ph.get("ablation", ""))).stem,
                    "ablation_id": None,
                    "status": status,
                    "winner_cell": None,
                    "winner_metric": ph.get("winner_metric"),
                }
            )
        self._manifest = {
            "campaign_id": cid,
            "config_stem": self._config_stem,
            "phases": phases,
            "updated_at": now,
        }
        self.ledger.put_campaign_manifest(cid, self._manifest)
        self._handoff = {"params": {}, "artifacts": {}, "by_phase": {}}
        self._winners = {"phases": {}}
        self.ledger.put_handoff(cid, self._handoff)
        self.ledger.put_winners(cid, self._winners)

    def _save_manifest(self) -> None:
        self._manifest["updated_at"] = utc_now_iso()
        self.ledger.put_campaign_manifest(self.id, self._manifest)

    def _save_handoff(self) -> None:
        self.ledger.put_handoff(self.id, self._handoff)

    def _save_winners(self) -> None:
        self.ledger.put_winners(self.id, self._winners)
        self._maybe_write_summary_figure()

    def _maybe_write_summary_figure(self) -> None:
        if not self._figure_options.summary:
            return
        try:
            figs = render_campaign_summary(
                self._winners,
                self._figure_options,
                title=f"{self._name} winners",
            )
            for name, data in figs:
                try:
                    self.ledger.put_campaign_figure(self.id, name, data)
                except Exception:
                    pass
        except Exception:
            pass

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

    @with_heartbeat
    def execute(
        self,
        runner: Callable[[CellRun], None] | None = None,
        *,
        distributed: bool = False,
    ) -> CampaignRun:
        if self._dir is None:
            self._open_new()

        use_dist = distributed or runner is None or bool(
            getattr(self.ledger, "distributed", False)
        )

        halted = False
        halt_status = "complete"
        active_phases = [
            (pe, pc)
            for pe, pc in zip(self._manifest["phases"], self._phases_cfg)
            if pe["status"] not in ("skipped", "ok")
        ]
        self.progress_line(
            f"campaign start id={self.id} phases={len(active_phases)}"
        )

        with self.progress_bar(
            len(active_phases) or None,
            title=f"campaign:{self._name}",
        ) as bar:
            for phase_entry, phase_cfg in zip(
                self._manifest["phases"], self._phases_cfg
            ):
                if phase_entry["status"] == "skipped":
                    continue
                if phase_entry["status"] == "ok":
                    continue
                if halted:
                    break

                phase_entry["status"] = "running"
                self._save_manifest()
                self.progress_line(f"phase={phase_entry['id']} start")

                try:
                    result = self._run_phase(
                        phase_entry, phase_cfg, runner, distributed=use_dist
                    )
                except PreflightCancel:
                    phase_entry["status"] = "cancelled"
                    self._save_manifest()
                    self.progress_line(f"phase={phase_entry['id']} → cancelled")
                    bar()
                    halted = True
                    halt_status = "cancelled"
                    break

                if result == "cancelled":
                    phase_entry["status"] = "cancelled"
                    self._save_manifest()
                    self.progress_line(f"phase={phase_entry['id']} → cancelled")
                    bar()
                    halted = True
                    halt_status = "cancelled"
                    break
                if result == "failed":
                    phase_entry["status"] = "failed"
                    self._save_manifest()
                    self.progress_line(f"phase={phase_entry['id']} → failed")
                    bar()
                    if not self._continue_on_fail:
                        halted = True
                        halt_status = "failed"
                        break
                    continue
                phase_entry["status"] = "ok"
                self._save_manifest()
                self.progress_line(f"phase={phase_entry['id']} → ok")
                bar()

        self._status = halt_status if halted else "complete"
        now = utc_now_iso()
        meta = self.ledger.get_layer_metadata(self.id)
        meta["status"] = self._status
        meta["finished_at"] = now
        self.ledger.put_layer_metadata(self.id, meta)
        self._save_handoff()
        self._save_winners()
        self.progress_line(f"campaign {self._status} id={self.id}")
        return self

    def _run_phase(
        self,
        phase_entry: dict[str, Any],
        phase_cfg: dict[str, Any],
        runner: Callable[[CellRun], None] | None,
        *,
        distributed: bool = False,
    ) -> str:
        """Returns 'ok' | 'failed' | 'cancelled'."""
        ablation_ref = phase_cfg["ablation"]
        try:
            mpath = resolve_ablation_config_path(ablation_ref)
        except ConfigError:
            mpath = Path(ablation_ref)
            if not mpath.is_absolute():
                mpath = workspace_root() / mpath
        mdata = load_toml(mpath)

        # apply handoff params onto each cell
        mdata = self._apply_handoff_to_ablation(mdata)

        repeats = int(self._repeats) if self._repeats is not None else None
        max_failures = int(self._max_failures) if self._max_failures is not None else None

        # materialize handoff artifacts for runs
        handoff_paths = self._materialized_handoff_artifacts()

        ablation = AblationRun(
            mdata,
            name=(mdata.get("ablation") or {}).get("name") or mpath.stem,
            ledger=self.ledger,
            collector=self.collector.with_options(tty_bar=False),
            repeats=repeats,
            max_failures=max_failures,
            preflight_hook=self._preflight_hook,
            code_ref=self._code_ref,
            inputs_fp=self._inputs_fp,
            reuse=self._reuse,
            tags=list(self._tags),
        )
        ablation._open_new()
        phase_entry["ablation_id"] = ablation.id
        self._save_manifest()

        if distributed or runner is None:
            # attach handoff artifact refs onto enqueued specs via template remember
            # workers download via CellSpec; put relative paths into templates after enqueue
            # For distributed: enqueue with handoff_artifacts map
            _orig_enqueue = ablation._enqueue_cell_shortfall

            def enqueue_with_handoff(cell_entry: dict[str, Any]) -> None:
                _orig_enqueue(cell_entry)
                if not handoff_paths:
                    return
                # update queued specs' handoff — best-effort via templates
                arts = {}
                for stem, src in handoff_paths.items():
                    rel = str(src.relative_to(self.dir)).replace("\\", "/") if src.is_relative_to(self.dir) else str(src)
                    # prefer store-relative under campaign
                    if hasattr(self.ledger, "data_dir"):
                        try:
                            rel = str(src.resolve().relative_to(self.ledger.data_dir.resolve())).replace("\\", "/")
                        except Exception:
                            rel = f"campaigns/{self.id}/" + str(src.relative_to(self.dir)).replace("\\", "/")
                    arts[stem] = {"path": rel, "sha256": ""}
                if hasattr(self.ledger, "remember_spec_template"):
                    tmpl = (getattr(self.ledger, "_spec_templates", {}).get(ablation.id) or {}).get(
                        cell_entry["id"]
                    )
                    if tmpl is not None:
                        tmpl["handoff_artifacts"] = arts
                        self.ledger.remember_spec_template(ablation.id, cell_entry["id"], tmpl)
                # also patch pending queue specs
                if hasattr(self.ledger, "queue"):
                    with self.ledger.queue.lock:
                        for spec in self.ledger.queue.pending:
                            parent = spec.get("parent") or {}
                            if parent.get("id") == ablation.id and parent.get("cell_id") == cell_entry["id"]:
                                spec["handoff_artifacts"] = arts

            ablation._enqueue_cell_shortfall = enqueue_with_handoff  # type: ignore[method-assign]
            ablation.execute(None, distributed=True)
        else:
            self._run_phase_local(ablation, phase_entry, runner, handoff_paths)

        # check cancel dominance
        for cell in ablation._manifest["cells"]:
            if cell["status"] == "cancelled":
                return "cancelled"

        any_failed = any(c["status"] == "failed" for c in ablation._manifest["cells"])
        if any_failed:
            return "failed"

        winner = self.select_winner(ablation, phase_cfg)
        if winner is None:
            return "failed"

        phase_entry["winner_cell"] = winner["cell_id"]
        self._winners["phases"][str(phase_entry["id"])] = winner
        self._save_winners()
        self._merge_handoff(phase_entry, phase_cfg, ablation, winner["cell_id"])
        return "ok"

    def _run_phase_local(
        self,
        ablation: AblationRun,
        phase_entry: dict[str, Any],
        runner: Callable[[CellRun], None],
        handoff_paths: dict[str, Path],
    ) -> None:
        def phase_runner(cell: CellRun) -> None:
            if handoff_paths and not cell.handoff_artifacts:
                for stem, src in handoff_paths.items():
                    try:
                        data = cell.ledger.persistence.read_path_or_file(src)
                    except (FileNotFoundError, KeyError, ValueError):
                        continue
                    dest_name = Path(src).name
                    cell.ledger.put_output(cell.id, f"handoff/{dest_name}", data)
                    cell.handoff_artifacts[stem] = cell.dir / "handoff" / dest_name
            runner(cell)

        def drive_with_handoff(
            cell_entry: dict[str, Any], r: Callable[[CellRun], None]
        ) -> None:
            cell_id = cell_entry["id"]
            cell_cfg = ablation._cell_cfg(cell_id)
            fp, run_data, _params, _keys = ablation._cell_fingerprint(cell_cfg)
            cell_entry["fingerprint"] = fp
            cell_entry["config_stem"] = Path(str(cell_cfg.get("config", ""))).stem
            cell = ablation._cell_run(
                cell_cfg, run_data, fp, handoff_artifacts=handoff_paths or None
            )
            cell.execute(
                r,
                cell_state=cell_entry,
                parent_base={
                    "layer": "ablation",
                    "id": ablation.id,
                    "cell_id": cell_id,
                    "campaign_id": self.id,
                    "phase_id": phase_entry["id"],
                },
                progress=ablation.progress_line,
                after_attempt=lambda _state: (
                    ablation._save_manifest(),
                    ablation._write_layer_progress(),
                ),
            )

        ablation._drive_cell = drive_with_handoff  # type: ignore[method-assign]
        ablation.execute(phase_runner)

    def _apply_handoff_to_ablation(self, mdata: dict[str, Any]) -> dict[str, Any]:
        """Merge cumulative handoff.params onto each cell params (handoff wins)."""
        import copy

        mdata = copy.deepcopy(mdata)
        handoff_params = dict(self._handoff.get("params") or {})
        if not handoff_params:
            return mdata
        msec = mdata.setdefault("ablation", {})
        cells = list(msec.get("cells") or [])
        for cell in cells:
            overlay = dict(cell.get("params") or {})
            overlay.update(handoff_params)
            cell["params"] = overlay
        msec["cells"] = cells
        return mdata

    def _materialized_handoff_artifacts(self) -> dict[str, Path]:
        out: dict[str, Path] = {}
        artifacts = dict(self._handoff.get("artifacts") or {})
        for stem, rel in artifacts.items():
            p = self.dir / rel
            if p.is_file():
                out[stem] = p
        return out

    def select_winner(
        self,
        ablation: AblationRun,
        phase_cfg: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Pick winner among ok cells. Returns winners.json phase entry or None."""
        force = phase_cfg.get("winner_cell", phase_cfg.get("force_cell"))
        metric = phase_cfg.get("winner_metric")
        direction = phase_cfg.get("winner_direction", "max")
        ok_cells = [c for c in ablation._manifest["cells"] if c["status"] == "ok"]
        if not ok_cells:
            return None

        try:
            stats = self.ledger.get_ablation_stats(ablation.id)
        except Exception:
            stats = {"cells": {}}
        cells_stats = stats.get("cells") or {}

        if force is not None:
            if not any(c["id"] == force for c in ok_cells):
                return None
            value = None
            if metric and force in cells_stats:
                m = cells_stats[force].get(metric)
                if isinstance(m, dict):
                    value = m.get("mean")
            return {
                "cell_id": force,
                "metric": metric,
                "direction": direction,
                "value": value,
                "ablation_id": ablation.id,
            }

        if not metric:
            # first ok in config order
            cid = ok_cells[0]["id"]
            return {
                "cell_id": cid,
                "metric": metric,
                "direction": direction,
                "value": None,
                "ablation_id": ablation.id,
            }

        best_id = None
        best_val = None
        for c in ok_cells:
            cid = c["id"]
            entry = cells_stats.get(cid) or {}
            m = entry.get(metric)
            if not isinstance(m, dict) or "mean" not in m:
                continue
            val = m["mean"]
            if best_val is None:
                best_val = val
                best_id = cid
            elif direction == "min":
                if val < best_val:
                    best_val = val
                    best_id = cid
            else:
                if val > best_val:
                    best_val = val
                    best_id = cid

        if best_id is None:
            return None
        return {
            "cell_id": best_id,
            "metric": metric,
            "direction": direction,
            "value": best_val,
            "ablation_id": ablation.id,
        }

    def _merge_handoff(
        self,
        phase_entry: dict[str, Any],
        phase_cfg: dict[str, Any],
        ablation: AblationRun,
        winner_cell_id: str,
    ) -> None:
        phase_id = phase_entry["id"]
        handoff_keys = list(phase_cfg.get("handoff_keys") or [])
        cell_cfg = ablation._cell_cfg(winner_cell_id)
        _, run_data, params, _ = ablation._cell_fingerprint(cell_cfg)

        phase_params: dict[str, Any] = {}
        for key in handoff_keys:
            if key in params:
                phase_params[key] = params[key]
                self._handoff.setdefault("params", {})[key] = params[key]

        phase_artifacts: dict[str, str] = {}
        # copy pins + declared handoff_outputs from first completed run that has them
        from bench_run.handoff import normalize_handoff_outputs, resolve_declared_output

        declared = normalize_handoff_outputs(phase_cfg.get("handoff_outputs"))
        cell_entry = next(c for c in ablation._manifest["cells"] if c["id"] == winner_cell_id)
        for rid in cell_entry["completed_cell_ids"]:
            try:
                rdir = self.ledger.cell_dir(rid)
            except KeyError:
                from bench_run.fs import find_cell_result_dir

                rdir = find_cell_result_dir(self.ledger.results, rid)
                if rdir is None:
                    continue
            if not rdir.is_dir():
                continue
            meta = self.ledger._get_json(rdir / "metadata.json")
            pins = dict(meta.get("pins") or {})
            for stem, rel in pins.items():
                src = rdir / rel
                try:
                    data = self.ledger.persistence.read_path_or_file(src)
                except (FileNotFoundError, KeyError, ValueError):
                    continue
                rel_out = self.ledger.put_handoff_artifact(
                    self.id,
                    phase_id,
                    stem,
                    data,
                    filename=str(src.name),
                )
                phase_artifacts[stem] = rel_out
                self._handoff.setdefault("artifacts", {})[stem] = rel_out

            for decl in declared:
                stem = decl["stem"]
                if stem in phase_artifacts:
                    continue
                src = resolve_declared_output(rdir, decl)
                if src is None:
                    continue
                try:
                    data = self.ledger.persistence.read_path_or_file(src)
                except (FileNotFoundError, KeyError, ValueError):
                    continue
                rel_out = self.ledger.put_handoff_artifact(
                    self.id,
                    phase_id,
                    stem,
                    data,
                    filename=str(src.name),
                )
                phase_artifacts[stem] = rel_out
                self._handoff.setdefault("artifacts", {})[stem] = rel_out

        self._handoff.setdefault("by_phase", {})[str(phase_id)] = {
            "params": phase_params,
            "artifacts": phase_artifacts,
        }
        self._save_handoff()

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
    ) -> CampaignRun:
        d = Path(dir)
        c = cls.__new__(cls)
        c.ledger = ledger or LocalFsLedger()
        meta = c.ledger._get_json(d / "metadata.json")
        c.ledger.register_campaign_dir(meta["id"], d)
        c._id = meta["id"]
        c._dir = d
        c._status = meta.get("status", "running")
        c._config_data = load_toml(d / "config.toml")
        c._config_stem = meta.get("config_stem") or d.name
        c._name = meta.get("name") or c._config_stem
        csec = dict(c._config_data.get("campaign") or {})
        c._repeats = csec.get("repeats")
        c._max_failures = csec.get("max_failures")
        c._continue_on_fail = bool(csec.get("continue_on_fail", False))
        c._code_ref = resolve_code_ref(meta.get("code_ref"))
        c._inputs_fp = resolve_inputs_fp(meta.get("inputs_fp"))
        c._reuse = resolve_reuse(None, csec.get("reuse"))
        c._tags = list(meta.get("tags") or csec.get("tags") or [])
        c._phases_cfg = list(csec.get("phases") or [])
        c._figure_options = resolve_figure_options(
            csec.get("figures") if isinstance(csec.get("figures"), dict) else None,
        )
        c._phase_ids_filter = None
        if hasattr(c.ledger, "get_campaign_manifest"):
            c._manifest = c.ledger.get_campaign_manifest(meta["id"])
        else:
            c._manifest = c.ledger.get_manifest(meta["id"])
        c._handoff = c.ledger.get_handoff(meta["id"])
        winners = c.ledger.get_winners(meta["id"])
        c._winners = winners if winners else {"phases": {}}
        c._resuming = True
        c._config_path = d / "config.toml"
        c._preflight_hook = preflight_hook
        c.collector = collector or LocalCollector(
            log_to_console=log_to_console,
            tty_bar=tty_bar,
            persistence=getattr(c.ledger, "persistence", None),
        )
        c._bind_scope()
        if c._status not in ("complete", "cancelled"):
            c._status = "running"
            meta["status"] = "running"
            c.ledger.put_layer_metadata(meta["id"], meta)
        return c
