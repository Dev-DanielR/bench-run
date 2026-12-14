"""MatrixRun: cartesian phase paths with handoff and prefix DAG reuse."""

from __future__ import annotations

import copy
import itertools
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from bench_run.config import (
    ConfigError,
    cell_section,
    load_toml,
    resolve_ablation_config_path,
    resolve_code_ref,
    resolve_config_path,
    resolve_inputs_fp,
    resolve_matrix_config_path,
    section_name,
    toml_bytes,
    workspace_root,
)
from bench_run.fingerprint import (
    combine_fingerprints,
    compute_cell_fingerprint,
    compute_inbound_fingerprint,
)
from bench_run.fs import find_cell_result_dir, utc_now_iso
from bench_run.heartbeat import with_heartbeat, write_progress
from bench_run.ledger.local import LocalFsLedger
from bench_run.layers.cell import CellRun, PreflightCancel, empty_cell_state
from bench_run.reporting.figures import resolve_figure_options
from bench_run.reporting.options import (
    load_sealed_reporting_options,
    reporting_options_from_layer_section,
    reporting_toml_bytes,
)
from bench_run.reporting.matrix import build_matrix_reports
from bench_run.collector.base import LogLine, ProgressLine, Scope
from bench_run.collector.local import LocalCollector
from bench_run.reuse import resolve_reuse
from bench_run.version import __version__


def _empty_handoff() -> dict[str, Any]:
    return {"params": {}, "artifacts": {}}


def _node_id(phase_id: Any, cell_id: str, inbound_fp: str | None) -> str:
    token = (inbound_fp or "empty").replace("sha256:", "")[:12]
    return f"{phase_id}__{cell_id}__{token}"


def _path_id(cell_ids: tuple[str, ...]) -> str:
    return "+".join(cell_ids)


def load_matrix_phase_vectors(
    phases_cfg: list[dict[str, Any]],
    *,
    phase_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Resolve matrix phase configs into ablation cell vectors."""
    vectors: list[dict[str, Any]] = []
    for ph in phases_cfg:
        pid = ph["id"]
        if phase_ids is not None and str(pid) not in phase_ids:
            continue
        ablation_ref = ph["ablation"]
        try:
            mpath = resolve_ablation_config_path(ablation_ref)
        except ConfigError:
            mpath = Path(ablation_ref)
            if not mpath.is_absolute():
                mpath = workspace_root() / mpath
        mdata = load_toml(mpath)
        cells = list((mdata.get("ablation") or {}).get("cells") or [])
        vectors.append(
            {
                "id": pid,
                "name": ph.get("name"),
                "ablation_stem": mpath.stem,
                "handoff_keys": list(ph.get("handoff_keys") or []),
                "handoff_outputs": list(ph.get("handoff_outputs") or []),
                "cells": cells,
                "cell_ids": [c["id"] for c in cells],
                "cell_by_id": {c["id"]: c for c in cells},
            }
        )
    return vectors


def _preview_merged_params(
    cell_cfg: dict[str, Any],
    run_data: dict[str, Any],
    inbound: dict[str, Any],
) -> dict[str, Any]:
    params = dict(run_data.get("params") or {})
    params.update(dict(cell_cfg.get("params") or {}))
    params.update(dict(inbound.get("params") or {}))
    return params


def _preview_outbound(
    phase: dict[str, Any],
    cell_cfg: dict[str, Any],
    run_data: dict[str, Any],
    inbound: dict[str, Any],
    *,
    hit_cell_dir: Path | None,
    workspace: Path,
) -> dict[str, Any]:
    """Params always; artifacts only when a hit cell dir can supply pins/outputs."""
    from bench_run.handoff import normalize_handoff_outputs, resolve_declared_output

    outbound: dict[str, Any] = {
        "params": dict(inbound.get("params") or {}),
        "artifacts": dict(inbound.get("artifacts") or {}),
    }
    params = _preview_merged_params(cell_cfg, run_data, inbound)
    for key in phase.get("handoff_keys") or []:
        if key in params:
            outbound["params"][key] = params[key]

    if hit_cell_dir is None or not hit_cell_dir.is_dir():
        return outbound

    try:
        from bench_run.fs import read_json

        meta = read_json(hit_cell_dir / "metadata.json")
    except Exception:
        meta = {}
    pins = dict(meta.get("pins") or {})
    ws = workspace.resolve()

    def _ws_rel(src: Path) -> str | None:
        try:
            return str(src.resolve().relative_to(ws)).replace("\\", "/")
        except ValueError:
            return None

    for stem, rel in pins.items():
        src = hit_cell_dir / str(rel)
        if not src.is_file():
            continue
        rel_ws = _ws_rel(src)
        if rel_ws:
            outbound["artifacts"][str(stem)] = rel_ws

    for decl in normalize_handoff_outputs(phase.get("handoff_outputs")):
        stem = decl["stem"]
        if stem in outbound["artifacts"]:
            continue
        src = resolve_declared_output(hit_cell_dir, decl)
        if src is None or not src.is_file():
            continue
        rel_ws = _ws_rel(src)
        if rel_ws:
            outbound["artifacts"][stem] = rel_ws
    return outbound


def _resolve_hit_cell_dir(ledger: Any, cell_id: str) -> Path | None:
    try:
        return ledger.cell_dir(cell_id)
    except Exception:
        pass
    results = getattr(ledger, "results", None)
    if results is not None:
        return find_cell_result_dir(results, cell_id)
    return None


def plan_matrix_nodes(
    config_data: dict[str, Any],
    *,
    root: Path | str | None = None,
    code_ref: str | None = None,
    inputs_fp: str | None = None,
    cell_ids: list[str] | None = None,
    phase_ids: list[str] | None = None,
    ledger: Any | None = None,
    limit_per_cell: int = 8,
    reuse: str | None = None,
) -> list[dict[str, Any]]:
    """Dry-walk the matrix DAG and report archive hits without allocating a stamp.

    Descendants of archive misses are marked ``inbound_unknown`` (no ledger consult).
    """
    from bench_run.reuse import resolve_reuse, reuse_enabled

    ws = Path(root).resolve() if root is not None else workspace_root()
    led = ledger or LocalFsLedger(root=ws)
    cref = resolve_code_ref(code_ref)
    ifp = resolve_inputs_fp(inputs_fp)
    policy = resolve_reuse(reuse, (config_data.get("matrix") or {}).get("reuse"))
    phase_filter = {str(p) for p in phase_ids} if phase_ids is not None else None
    msec = dict(config_data.get("matrix") or {})
    vectors = load_matrix_phase_vectors(
        list(msec.get("phases") or []), phase_ids=phase_filter
    )
    if not vectors:
        return []

    want_cells = set(cell_ids) if cell_ids else None
    plans: list[dict[str, Any]] = []
    seen: set[str] = set()
    # frontier: (phase_idx, cell_id, parent_id, inbound, unknown)
    frontier: list[tuple[int, str, str | None, dict[str, Any], bool]] = [
        (0, cid, None, _empty_handoff(), False)
        for cid in vectors[0]["cell_ids"]
    ]

    while frontier:
        next_frontier: list[tuple[int, str, str | None, dict[str, Any], bool]] = []
        for phase_idx, cell_id, parent_id, inbound, unknown in frontier:
            phase = vectors[phase_idx]
            cell_cfg = phase["cell_by_id"][cell_id]
            cfg_ref = cell_cfg.get("config")
            if cfg_ref is None:
                continue
            cfg_path = resolve_config_path(cfg_ref)
            run_data = load_toml(cfg_path)
            params = _preview_merged_params(cell_cfg, run_data, inbound)
            keys = list(cell_section(run_data).get("fingerprint_keys") or [])
            inbound_fp = compute_inbound_fingerprint(
                inputs_fp=ifp, handoff=inbound, root=ws
            )
            cell_fp = compute_cell_fingerprint(
                cfg_path.stem, params, keys, code_ref=cref
            )
            fingerprint = combine_fingerprints(cell_fp, inbound_fp)
            nid = _node_id(phase["id"], cell_id, inbound_fp)
            if nid in seen:
                continue
            seen.add(nid)

            reused_ids: list[str] = []
            hit = False
            enabled = reuse_enabled(policy)
            if not unknown and enabled:
                reused_ids = list(
                    led.find_completed_cells(fingerprint, limit=limit_per_cell)
                )
                hit = len(reused_ids) > 0

            hit_dir = (
                _resolve_hit_cell_dir(led, reused_ids[0]) if reused_ids else None
            )
            outbound = _preview_outbound(
                phase,
                cell_cfg,
                run_data,
                inbound,
                hit_cell_dir=hit_dir if hit else None,
                workspace=ws,
            )
            # Descendants of archive misses cannot know artifact inbound; reuse=off
            # skips consult but does not cascade unknown.
            child_unknown = unknown or (enabled and not hit)

            plan = {
                "node_id": nid,
                "cell_id": cell_id,
                "phase_id": phase["id"],
                "parent_id": parent_id,
                "config_stem": cfg_path.stem,
                "fingerprint": fingerprint,
                "inbound_fp": inbound_fp,
                "layer": "matrix",
                "inbound_unknown": unknown,
                "hits": len(reused_ids),
                "miss": unknown or not hit,
                "reused_ids": reused_ids,
                "inputs_fp": ifp,
            }
            if want_cells is None or cell_id in want_cells:
                plans.append(plan)

            if phase_idx + 1 < len(vectors):
                for child_id in vectors[phase_idx + 1]["cell_ids"]:
                    next_frontier.append(
                        (phase_idx + 1, child_id, nid, outbound, child_unknown)
                    )

        # dedupe next frontier by (phase, cell, inbound identity)
        deduped: list[tuple[int, str, str | None, dict[str, Any], bool]] = []
        seen_next: set[str] = set()
        for item in next_frontier:
            phase_idx, cell_id, parent_id, inbound, unknown = item
            token_fp = compute_inbound_fingerprint(
                inputs_fp=ifp, handoff=inbound, root=ws
            )
            key = _node_id(vectors[phase_idx]["id"], cell_id, token_fp)
            if key in seen_next:
                continue
            seen_next.add(key)
            deduped.append(item)
        frontier = deduped

    return plans


class MatrixRun:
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
            self._config_stem = name or section_name(self._config_data, "matrix") or "matrix"
        else:
            try:
                resolved = resolve_matrix_config_path(config)
            except ConfigError:
                p = Path(config)
                resolved = p if p.is_absolute() else (workspace_root() / p)
                if not resolved.is_file():
                    raise
            self._config_path = resolved
            self._config_data = load_toml(resolved)
            self._config_stem = resolved.stem

        msec = dict(self._config_data.get("matrix") or {})
        self._name = name or msec.get("name") or self._config_stem
        self._repeats = int(msec.get("repeats", 1))
        if "max_failures" in msec:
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
        self._phases_cfg = list(msec.get("phases") or [])

        self._id: str | None = None
        self._dir: Path | None = None
        self._status = "constructed"
        self._manifest: dict[str, Any] = {}
        self._paths: dict[str, Any] = {"paths": []}
        self._phase_vectors: list[dict[str, Any]] = []
        self._nodes: dict[str, dict[str, Any]] = {}
        self._resuming = False

    @property
    def id(self) -> str:
        if self._id is None:
            raise RuntimeError("MatrixRun not opened")
        return self._id

    @property
    def dir(self) -> Path:
        if self._dir is None:
            raise RuntimeError("MatrixRun not opened")
        return self._dir

    @property
    def status(self) -> str:
        return self._status

    def __enter__(self) -> MatrixRun:
        self._open_new()
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def _bind_scope(self) -> Scope:
        assert self._id is not None
        self._scope = Scope(layer="matrix", id=self._id, dir=self._dir)
        return self._scope

    def _load_phase_vectors(self) -> list[dict[str, Any]]:
        return load_matrix_phase_vectors(
            self._phases_cfg, phase_ids=self._phase_ids_filter
        )

    def _open_new(self) -> None:
        mid, path = self.ledger.allocate_matrix_dir(str(self._name))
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
            "layer": "matrix",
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
                "reporting": "reporting.toml",
                "log": "log.txt",
            },
            "bench_run_version": __version__,
        }
        self.ledger.put_layer_metadata(mid, meta)
        self._phase_vectors = self._load_phase_vectors()
        phases_meta = [
            {
                "id": v["id"],
                "name": v["name"],
                "ablation_stem": v["ablation_stem"],
                "cell_ids": list(v["cell_ids"]),
            }
            for v in self._phase_vectors
        ]
        self._nodes = {}
        self._manifest = {
            "matrix_id": mid,
            "config_stem": self._config_stem,
            "repeats": self._repeats,
            "max_failures": self._max_failures,
            "phases": phases_meta,
            "nodes": [],
            "updated_at": now,
        }
        cell_id_lists = [tuple(v["cell_ids"]) for v in self._phase_vectors]
        path_entries = []
        if cell_id_lists:
            for combo in itertools.product(*cell_id_lists):
                path_entries.append(
                    {
                        "id": _path_id(combo),
                        "cells": list(combo),
                        "node_ids": [],
                        "status": "pending",
                        "tip_metrics": None,
                    }
                )
        self._paths = {"paths": path_entries}
        self.ledger.put_matrix_manifest(mid, self._manifest)
        self.ledger.put_matrix_paths(mid, self._paths)

    def _save_manifest(self) -> None:
        self._manifest["nodes"] = list(self._nodes.values())
        self._manifest["updated_at"] = utc_now_iso()
        self.ledger.put_matrix_manifest(self.id, self._manifest)

    def _save_paths(self) -> None:
        self.ledger.put_matrix_paths(self.id, self._paths)

    def write_to_log(self, msg: str) -> None:
        if self._scope is None:
            return
        self.collector.emit(self._scope, LogLine(msg))

    def progress_line(self, msg: str) -> None:
        if self._scope is None:
            return
        self.collector.emit(self._scope, ProgressLine(msg))

    def _write_layer_progress(self) -> None:
        """Mirror node completion into ``progress.json`` for ``results status``."""
        if self._dir is None:
            return
        nodes = list((self._nodes or {}).values())
        total = len(nodes)
        terminal = {"ok", "failed", "cancelled", "partial", "skipped"}
        done = sum(1 for n in nodes if n.get("status") in terminal)
        try:
            write_progress(
                self._dir,
                step=done,
                total=total or None,
                layer="matrix",
                nodes_ok=sum(1 for n in nodes if n.get("status") == "ok"),
            )
        except Exception:
            pass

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

    def _resolve_cell_config(self, cell_cfg: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
        cfg_ref = cell_cfg.get("config")
        if cfg_ref is None:
            raise ConfigError(f"cell {cell_cfg.get('id')} missing config")
        path = resolve_config_path(cfg_ref)
        return path, load_toml(path)

    def _merged_params(
        self,
        cell_cfg: dict[str, Any],
        run_data: dict[str, Any],
        inbound: dict[str, Any],
    ) -> dict[str, Any]:
        params = dict(run_data.get("params") or {})
        params.update(dict(cell_cfg.get("params") or {}))
        params.update(dict(inbound.get("params") or {}))
        return params

    def _materialize_handoff_artifacts(self, inbound: dict[str, Any]) -> dict[str, Path]:
        out: dict[str, Path] = {}
        for stem, rel in dict(inbound.get("artifacts") or {}).items():
            p = self.dir / rel
            if p.is_file():
                out[stem] = p
        return out

    def _ensure_node(
        self,
        *,
        phase_idx: int,
        cell_id: str,
        parent_id: str | None,
        inbound: dict[str, Any],
    ) -> dict[str, Any]:
        phase = self._phase_vectors[phase_idx]
        inbound_fp = compute_inbound_fingerprint(
            inputs_fp=self._inputs_fp,
            handoff=inbound,
            root=self.dir,
        )
        nid = _node_id(phase["id"], cell_id, inbound_fp)
        existing = self._nodes.get(nid)
        if existing is not None:
            return existing
        cell_cfg = phase["cell_by_id"][cell_id]
        cfg_path, run_data = self._resolve_cell_config(cell_cfg)
        params = self._merged_params(cell_cfg, run_data, inbound)
        keys = list(cell_section(run_data).get("fingerprint_keys") or [])
        cell_fp = compute_cell_fingerprint(
            cfg_path.stem, params, keys, code_ref=self._code_ref
        )
        fingerprint = combine_fingerprints(cell_fp, inbound_fp)
        node = {
            "id": nid,
            "phase_id": phase["id"],
            "phase_idx": phase_idx,
            "cell_id": cell_id,
            "parent_id": parent_id,
            "inbound_fp": inbound_fp,
            "fingerprint": fingerprint,
            "config_stem": cfg_path.stem,
            "status": "pending",
            "target_repeats": self._repeats,
            "completed_cell_ids": [],
            "failed_cell_ids": [],
            "cancelled_cell_ids": [],
            "reused_cell_ids": [],
            "outbound": None,
        }
        self._nodes[nid] = node
        return node

    def _build_outbound(
        self,
        node: dict[str, Any],
        inbound: dict[str, Any],
        cell_cfg: dict[str, Any],
        run_data: dict[str, Any],
    ) -> dict[str, Any]:
        phase = self._phase_vectors[node["phase_idx"]]
        from bench_run.handoff import normalize_handoff_outputs, resolve_declared_output

        handoff_keys = list(phase["handoff_keys"])
        declared = normalize_handoff_outputs(phase.get("handoff_outputs"))
        params = self._merged_params(cell_cfg, run_data, inbound)
        outbound = {
            "params": dict(inbound.get("params") or {}),
            "artifacts": dict(inbound.get("artifacts") or {}),
        }
        for key in handoff_keys:
            if key in params:
                outbound["params"][key] = params[key]

        for rid in node.get("completed_cell_ids") or []:
            try:
                rdir = self.ledger.cell_dir(rid)
            except KeyError:
                rdir = find_cell_result_dir(self.ledger.results, rid)
                if rdir is None:
                    continue
            meta = self.ledger._get_json(rdir / "metadata.json")
            pins = dict(meta.get("pins") or {})
            for stem, rel in pins.items():
                src = rdir / rel
                try:
                    data = self.ledger.persistence.read_path_or_file(src)
                except (FileNotFoundError, KeyError, ValueError):
                    continue
                rel_out = self.ledger.put_matrix_handoff_artifact(
                    self.id,
                    node["id"],
                    stem,
                    data,
                    filename=str(src.name),
                )
                outbound["artifacts"][stem] = rel_out
            for decl in declared:
                stem = decl["stem"]
                if stem in outbound["artifacts"]:
                    continue
                src = resolve_declared_output(rdir, decl)
                if src is None:
                    continue
                try:
                    data = self.ledger.persistence.read_path_or_file(src)
                except (FileNotFoundError, KeyError, ValueError):
                    continue
                rel_out = self.ledger.put_matrix_handoff_artifact(
                    self.id,
                    node["id"],
                    stem,
                    data,
                    filename=str(src.name),
                )
                outbound["artifacts"][stem] = rel_out
        return outbound

    def _run_node(
        self,
        node: dict[str, Any],
        inbound: dict[str, Any],
        runner: Callable[[CellRun], None],
    ) -> None:
        if node["status"] == "ok":
            return
        phase = self._phase_vectors[node["phase_idx"]]
        cell_cfg = phase["cell_by_id"][node["cell_id"]]
        cfg_path, run_data = self._resolve_cell_config(cell_cfg)
        params = self._merged_params(cell_cfg, run_data, inbound)
        overlay = dict(cell_cfg.get("params") or {})
        overlay.update(dict(inbound.get("params") or {}))
        handoff_paths = self._materialize_handoff_artifacts(inbound)

        cell = CellRun(
            run_data,
            name=(run_data.get("cell") or {}).get("name") or cfg_path.stem,
            config_stem=cfg_path.stem,
            ledger=self.ledger,
            collector=self.collector.with_options(tty_bar=False),
            preflight_hook=self._preflight_hook,
            params_overlay=overlay,
            fingerprint=node["fingerprint"],
            code_ref=self._code_ref,
            inputs_fp=self._inputs_fp,
            reuse=self._reuse,
            tags=list(cell_cfg.get("tags") or self._tags or []),
            handoff_artifacts=handoff_paths or None,
            repeats=self._repeats,
            max_failures=self._max_failures,
        )
        state = empty_cell_state(
            node["cell_id"],
            target_repeats=self._repeats,
            config_stem=cfg_path.stem,
            fingerprint=node["fingerprint"],
        )
        for key in (
            "completed_cell_ids",
            "failed_cell_ids",
            "cancelled_cell_ids",
            "reused_cell_ids",
            "status",
        ):
            if key in node:
                state[key] = copy.deepcopy(node[key])

        node["status"] = "running"
        self._save_manifest()
        self.progress_line(
            f"node={node['id']} phase={node['phase_id']} cell={node['cell_id']} start"
        )

        def after_attempt(s: dict[str, Any]) -> None:
            for key in (
                "completed_cell_ids",
                "failed_cell_ids",
                "cancelled_cell_ids",
                "reused_cell_ids",
                "status",
            ):
                node[key] = copy.deepcopy(s.get(key))
            self._save_manifest()
            self._write_layer_progress()

        try:
            cell.execute(
                runner,
                cell_state=state,
                parent_base={
                    "layer": "matrix",
                    "id": self.id,
                    "node_id": node["id"],
                    "phase_id": node["phase_id"],
                    "cell_id": node["cell_id"],
                },
                progress=self.progress_line,
                after_attempt=after_attempt,
            )
        except PreflightCancel:
            node["status"] = "cancelled"
            self._save_manifest()
            self._write_layer_progress()
            self.progress_line(f"node={node['id']} → cancelled")
            return

        for key in (
            "completed_cell_ids",
            "failed_cell_ids",
            "cancelled_cell_ids",
            "reused_cell_ids",
            "status",
        ):
            node[key] = copy.deepcopy(state.get(key))

        if node["status"] == "ok":
            node["outbound"] = self._build_outbound(node, inbound, cell_cfg, run_data)
        self._save_manifest()
        self._write_layer_progress()
        self.progress_line(f"node={node['id']} → {node['status']}")

    def _tip_metrics(self, node: dict[str, Any]) -> dict[str, Any] | None:
        ids = list(node.get("completed_cell_ids") or [])
        if not ids:
            return None
        rid = ids[0]
        try:
            rdir = self.ledger.cell_dir(rid)
        except KeyError:
            rdir = find_cell_result_dir(self.ledger.results, rid)
        if rdir is None or not rdir.is_dir():
            return None
        try:
            metrics = self.ledger._get_json(rdir / "metrics.json")
        except Exception:
            return None
        return dict(metrics.get("cell") or {})

    def _refresh_paths(self) -> None:
        """Map each product path onto executed nodes; set path status."""
        node_by_prefix: dict[tuple[Any, ...], str] = {}
        for node in self._nodes.values():
            # rebuild prefix key: walk parents
            chain: list[str] = []
            cur: dict[str, Any] | None = node
            while cur is not None:
                chain.append(cur["cell_id"])
                pid = cur.get("parent_id")
                cur = self._nodes.get(pid) if pid else None
            chain.reverse()
            node_by_prefix[tuple(chain)] = node["id"]

        for entry in self._paths["paths"]:
            cells = list(entry["cells"])
            node_ids: list[str] = []
            status = "ok"
            for depth in range(1, len(cells) + 1):
                prefix = tuple(cells[:depth])
                nid = node_by_prefix.get(prefix)
                if nid is None:
                    # pruned or not yet created
                    parent_prefix = tuple(cells[: depth - 1]) if depth > 1 else None
                    if parent_prefix:
                        parent_nid = node_by_prefix.get(parent_prefix)
                        if parent_nid is not None:
                            parent = self._nodes[parent_nid]
                            if parent["status"] == "cancelled":
                                status = "cancelled"
                            elif parent["status"] == "failed":
                                status = "failed"
                            elif parent["status"] != "ok":
                                status = "pending"
                            else:
                                status = "pruned"
                        else:
                            status = "pending"
                    else:
                        status = "pending"
                    entry["node_ids"] = node_ids
                    entry["status"] = status
                    entry["tip_metrics"] = None
                    break
                node_ids.append(nid)
                node = self._nodes[nid]
                if node["status"] != "ok":
                    status = node["status"] if node["status"] != "pending" else "pending"
                    if node["status"] == "running":
                        status = "running"
                    entry["node_ids"] = node_ids
                    entry["status"] = status
                    entry["tip_metrics"] = None
                    break
            else:
                entry["node_ids"] = node_ids
                entry["status"] = "ok"
                tip = self._nodes[node_ids[-1]] if node_ids else None
                entry["tip_metrics"] = self._tip_metrics(tip) if tip else None

    @with_heartbeat
    def execute(
        self,
        runner: Callable[[CellRun], None] | None = None,
        *,
        distributed: bool = False,
    ) -> MatrixRun:
        if self._dir is None:
            self._open_new()
        assert self._dir is not None and self._id is not None

        use_dist = (
            distributed
            or runner is None
            or bool(getattr(self.ledger, "distributed", False))
        )
        if use_dist:
            return self._execute_distributed()

        assert runner is not None
        return self._execute_local(runner)

    def _estimate_nodes(self) -> int:
        est = 0
        prod = 1
        for v in self._phase_vectors:
            prod *= max(1, len(v["cell_ids"]))
            est += prod
        return est

    def _prepare_execute(self) -> int:
        if not self._phase_vectors:
            self._phase_vectors = self._load_phase_vectors()
        if self._resuming and not self._nodes:
            for n in self._manifest.get("nodes") or []:
                self._nodes[n["id"]] = n
        return len(self._phase_vectors)

    def _finalize_status(self, saw_cancel: bool) -> None:
        self._refresh_paths()
        self._save_paths()
        self._write_reports()
        path_statuses = [p["status"] for p in self._paths["paths"]]
        if saw_cancel or any(s == "cancelled" for s in path_statuses):
            self._status = "cancelled"
        elif path_statuses and all(s == "ok" for s in path_statuses):
            self._status = "complete"
        else:
            self._status = "failed"
        self._finalize_metadata()
        self.progress_line(f"matrix {self._status} id={self.id}")

    def _dedupe_frontier(
        self, items: list[tuple[dict[str, Any], dict[str, Any]]]
    ) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        seen: set[str] = set()
        out: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for node, inbound in items:
            if node["id"] in seen:
                continue
            seen.add(node["id"])
            out.append((node, inbound))
        return out

    def _expand_children(
        self,
        node: dict[str, Any],
        inbound: dict[str, Any],
        n_phases: int,
    ) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        outbound = node.get("outbound") or inbound
        phase_idx = int(node["phase_idx"])
        if phase_idx + 1 >= n_phases:
            return []
        children: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for child_id in self._phase_vectors[phase_idx + 1]["cell_ids"]:
            child = self._ensure_node(
                phase_idx=phase_idx + 1,
                cell_id=child_id,
                parent_id=node["id"],
                inbound=outbound,
            )
            children.append((child, outbound))
        return children

    def _execute_local(self, runner: Callable[[CellRun], None]) -> MatrixRun:
        n_phases = self._prepare_execute()
        if n_phases == 0:
            self._status = "complete"
            self._finalize_metadata()
            return self

        est = self._estimate_nodes()
        self.progress_line(
            f"matrix start id={self.id} phases={n_phases} paths={len(self._paths['paths'])}"
        )

        saw_cancel = False
        with self.progress_bar(est or None, title=f"matrix:{self._name}") as bar:
            inbound0 = _empty_handoff()
            roots = [
                self._ensure_node(
                    phase_idx=0,
                    cell_id=cid,
                    parent_id=None,
                    inbound=inbound0,
                )
                for cid in self._phase_vectors[0]["cell_ids"]
            ]
            self._save_manifest()
            frontier: list[tuple[dict[str, Any], dict[str, Any]]] = [
                (n, inbound0) for n in roots
            ]

            while frontier:
                next_frontier: list[tuple[dict[str, Any], dict[str, Any]]] = []
                for node, inbound in frontier:
                    if node["status"] not in ("ok",):
                        self._run_node(node, inbound, runner)
                        bar()
                    else:
                        bar()

                    if node["status"] == "cancelled":
                        saw_cancel = True
                        continue
                    if node["status"] != "ok":
                        continue
                    next_frontier.extend(self._expand_children(node, inbound, n_phases))
                    self._save_manifest()

                frontier = self._dedupe_frontier(next_frontier)

        self._finalize_status(saw_cancel)
        return self

    def _handoff_arts_for_spec(self, handoff_paths: dict[str, Path]) -> dict[str, dict[str, str]]:
        arts: dict[str, dict[str, str]] = {}
        data_dir = getattr(self.ledger, "data_dir", None)
        for stem, src in handoff_paths.items():
            rel = str(src)
            if data_dir is not None:
                try:
                    rel = str(src.resolve().relative_to(Path(data_dir).resolve())).replace(
                        "\\", "/"
                    )
                except Exception:
                    rel = f"matrices/{self.id}/" + str(src.relative_to(self.dir)).replace(
                        "\\", "/"
                    )
            elif src.is_relative_to(self.dir):
                rel = f"matrices/{self.id}/" + str(src.relative_to(self.dir)).replace(
                    "\\", "/"
                )
            arts[stem] = {"path": rel, "sha256": ""}
        return arts

    def _patch_node_handoff_specs(
        self, node: dict[str, Any], arts: dict[str, dict[str, str]]
    ) -> None:
        if not arts:
            return
        if hasattr(self.ledger, "remember_spec_template"):
            tmpl = (getattr(self.ledger, "_spec_templates", {}).get(self.id) or {}).get(
                node["id"]
            )
            if tmpl is not None:
                tmpl["handoff_artifacts"] = arts
                self.ledger.remember_spec_template(self.id, node["id"], tmpl)
        if hasattr(self.ledger, "queue"):
            with self.ledger.queue.lock:
                for spec in self.ledger.queue.pending:
                    parent = spec.get("parent") or {}
                    if parent.get("id") == self.id and parent.get("cell_id") == node["id"]:
                        spec["handoff_artifacts"] = arts

    def _enqueue_node(self, node: dict[str, Any], inbound: dict[str, Any]) -> None:
        if node["status"] == "ok":
            return
        phase = self._phase_vectors[node["phase_idx"]]
        cell_cfg = phase["cell_by_id"][node["cell_id"]]
        cfg_path, run_data = self._resolve_cell_config(cell_cfg)
        overlay = dict(cell_cfg.get("params") or {})
        overlay.update(dict(inbound.get("params") or {}))
        handoff_paths = self._materialize_handoff_artifacts(inbound)

        cell = CellRun(
            run_data,
            name=(run_data.get("cell") or {}).get("name") or cfg_path.stem,
            config_stem=cfg_path.stem,
            ledger=self.ledger,
            collector=self.collector.with_options(tty_bar=False),
            preflight_hook=self._preflight_hook,
            params_overlay=overlay,
            fingerprint=node["fingerprint"],
            code_ref=self._code_ref,
            inputs_fp=self._inputs_fp,
            reuse=self._reuse,
            tags=list(cell_cfg.get("tags") or self._tags or []),
            handoff_artifacts=handoff_paths or None,
            repeats=self._repeats,
            max_failures=self._max_failures,
        )
        state = empty_cell_state(
            node["id"],
            target_repeats=self._repeats,
            config_stem=cfg_path.stem,
            fingerprint=node["fingerprint"],
        )
        for key in (
            "completed_cell_ids",
            "failed_cell_ids",
            "cancelled_cell_ids",
            "reused_cell_ids",
            "status",
        ):
            if key in node:
                state[key] = copy.deepcopy(node[key])

        node["status"] = "running"
        self._save_manifest()
        self.progress_line(
            f"node={node['id']} phase={node['phase_id']} cell={node['cell_id']} enqueue"
        )
        cell.enqueue_shortfall(
            state,
            ablation_id=self.id,
            cell_id=node["id"],
            parent_extra={
                "layer": "matrix",
                "node_id": node["id"],
                "phase_id": node["phase_id"],
                "phase_cell_id": node["cell_id"],
            },
        )
        for key in (
            "completed_cell_ids",
            "failed_cell_ids",
            "cancelled_cell_ids",
            "reused_cell_ids",
            "status",
        ):
            node[key] = copy.deepcopy(state.get(key))
        if state.get("status") == "ok":
            # fully reused — build outbound locally
            node["status"] = "ok"
            node["outbound"] = self._build_outbound(node, inbound, cell_cfg, run_data)
            self._save_manifest()
            return
        arts = self._handoff_arts_for_spec(handoff_paths)
        self._patch_node_handoff_specs(node, arts)
        self._save_manifest()

    def _sync_nodes_from_manifest(self) -> None:
        try:
            if hasattr(self.ledger, "get_matrix_manifest"):
                remote = self.ledger.get_matrix_manifest(self.id)
            else:
                remote = self.ledger.get_manifest(self.id)
        except Exception:
            return
        for n in remote.get("nodes") or []:
            local = self._nodes.get(n["id"])
            if local is None:
                self._nodes[n["id"]] = n
                continue
            for key in (
                "completed_cell_ids",
                "failed_cell_ids",
                "cancelled_cell_ids",
                "reused_cell_ids",
                "status",
            ):
                if key in n:
                    local[key] = copy.deepcopy(n[key])
        self._save_manifest()

    def _node_terminal(self, node: dict[str, Any]) -> bool:
        st = node.get("status")
        if st in ("ok", "failed", "cancelled", "partial"):
            return True
        if len(node.get("completed_cell_ids") or []) >= self._repeats:
            return True
        if len(node.get("failed_cell_ids") or []) >= self._max_failures:
            return True
        if node.get("cancelled_cell_ids"):
            return True
        return False

    def _wait_wave(
        self, frontier: list[tuple[dict[str, Any], dict[str, Any]]]
    ) -> None:
        import time

        while True:
            self._sync_nodes_from_manifest()
            if all(self._node_terminal(n) for n, _ in frontier):
                break
            if hasattr(self.ledger, "wait_matrix_progress"):
                self.ledger.wait_matrix_progress(self.id, timeout_s=2.0)
            elif hasattr(self.ledger, "wait_ablation_terminal"):
                self.ledger.wait_ablation_terminal(self.id, timeout_s=2.0)
            else:
                time.sleep(0.5)

        self._sync_nodes_from_manifest()
        for node, inbound in frontier:
            if node["status"] != "ok":
                continue
            if node.get("outbound"):
                continue
            phase = self._phase_vectors[node["phase_idx"]]
            cell_cfg = phase["cell_by_id"][node["cell_id"]]
            _cfg_path, run_data = self._resolve_cell_config(cell_cfg)
            node["outbound"] = self._build_outbound(node, inbound, cell_cfg, run_data)
        self._save_manifest()

    def _execute_distributed(self) -> MatrixRun:
        n_phases = self._prepare_execute()
        if n_phases == 0:
            self._status = "complete"
            self._finalize_metadata()
            return self

        est = self._estimate_nodes()
        self.progress_line(
            f"matrix start (distributed) id={self.id} phases={n_phases} "
            f"paths={len(self._paths['paths'])}"
        )

        saw_cancel = False
        with self.progress_bar(est or None, title=f"matrix:{self._name}") as bar:
            inbound0 = _empty_handoff()
            roots = [
                self._ensure_node(
                    phase_idx=0,
                    cell_id=cid,
                    parent_id=None,
                    inbound=inbound0,
                )
                for cid in self._phase_vectors[0]["cell_ids"]
            ]
            self._save_manifest()
            frontier: list[tuple[dict[str, Any], dict[str, Any]]] = [
                (n, inbound0) for n in roots
            ]

            while frontier:
                for node, inbound in frontier:
                    if node["status"] not in ("ok", "failed", "cancelled"):
                        self._enqueue_node(node, inbound)
                self._save_manifest()
                self._wait_wave(frontier)

                next_frontier: list[tuple[dict[str, Any], dict[str, Any]]] = []
                for node, inbound in frontier:
                    bar()
                    self.progress_line(f"node={node['id']} → {node['status']}")
                    if node["status"] == "cancelled":
                        saw_cancel = True
                        continue
                    if node["status"] != "ok":
                        continue
                    next_frontier.extend(self._expand_children(node, inbound, n_phases))
                self._save_manifest()
                frontier = self._dedupe_frontier(next_frontier)

        self._finalize_status(saw_cancel)
        return self

    def _write_reports(self) -> None:
        path_metrics: dict[str, list[dict[str, Any]]] = {}
        for entry in self._paths["paths"]:
            if entry["status"] != "ok":
                continue
            tip = entry.get("tip_metrics")
            if not tip:
                # refresh tip
                if entry.get("node_ids"):
                    tip = self._tip_metrics(self._nodes[entry["node_ids"][-1]])
                    entry["tip_metrics"] = tip
            if tip:
                path_metrics[entry["id"]] = [tip]
        if not path_metrics:
            return
        baseline = self._paths["paths"][0]["id"] if self._paths["paths"] else None
        if baseline not in path_metrics:
            baseline = next(iter(path_metrics))
        fig_errors: list[str] = []
        stats, compare, figs = build_matrix_reports(
            path_metrics,
            baseline_path=baseline,
            figure_options=self._figure_options,
            stats_options=getattr(self, "_stats_options", None),
            figures_errors=fig_errors,
        )
        self.ledger.put_matrix_stats(self.id, stats)
        self.ledger.put_matrix_compare(self.id, compare)
        if fig_errors:
            msg = "; ".join(fig_errors)
            self._figures_error = msg
            self.write_to_log(f"warning: figures skipped: {msg}")
        for name, png in figs:
            try:
                self.ledger.put_matrix_figure(self.id, name, png)
            except Exception:
                pass

    def _finalize_metadata(self) -> None:
        now = utc_now_iso()
        meta = self.ledger.get_layer_metadata(self.id)
        meta["status"] = self._status
        meta["finished_at"] = now
        if getattr(self, "_figures_error", None):
            meta["figures_error"] = self._figures_error
        self.ledger.put_layer_metadata(self.id, meta)
        self._save_manifest()
        self._save_paths()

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
    ) -> MatrixRun:
        d = Path(dir)
        m = cls.__new__(cls)
        m.ledger = ledger or LocalFsLedger()
        meta = m.ledger._get_json(d / "metadata.json")
        m.ledger.register_matrix_dir(meta["id"], d)
        m._id = meta["id"]
        m._dir = d
        m._status = meta.get("status", "running")
        m._config_data = load_toml(d / "config.toml")
        m._config_stem = meta.get("config_stem") or d.name
        m._name = meta.get("name") or m._config_stem
        msec = dict(m._config_data.get("matrix") or {})
        m._repeats = int(msec.get("repeats", 1))
        if "max_failures" in msec:
            m._max_failures = int(msec["max_failures"])
        else:
            m._max_failures = m._repeats
        m._code_ref = resolve_code_ref(meta.get("code_ref"))
        m._inputs_fp = resolve_inputs_fp(meta.get("inputs_fp"))
        m._reuse = resolve_reuse(None, msec.get("reuse"))
        m._tags = list(meta.get("tags") or msec.get("tags") or [])
        _rep = load_sealed_reporting_options(d, msec)
        m._reporting = _rep
        m._stats_options = _rep.stats
        m._figure_options = _rep.figures
        m._figure_metrics = list(m._figure_options.metrics)
        m._phases_cfg = list(msec.get("phases") or [])
        m._phase_ids_filter = None
        m._manifest = m.ledger.get_matrix_manifest(meta["id"])
        try:
            m._paths = m.ledger.get_matrix_paths(meta["id"])
        except Exception:
            m._paths = {"paths": []}
        m._nodes = {n["id"]: n for n in (m._manifest.get("nodes") or [])}
        m._phase_vectors = m._load_phase_vectors()
        m._resuming = True
        m._config_path = d / "config.toml"
        m._preflight_hook = preflight_hook
        m.collector = collector or LocalCollector(
            log_to_console=log_to_console,
            tty_bar=tty_bar,
            persistence=getattr(m.ledger, "persistence", None),
        )
        m._bind_scope()
        if m._status not in ("complete", "cancelled"):
            m._status = "running"
            meta["status"] = "running"
            m.ledger.put_layer_metadata(meta["id"], meta)
        return m
