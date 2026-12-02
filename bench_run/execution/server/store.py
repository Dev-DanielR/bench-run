"""ServerStore: Ledger protocol on coordinator data_dir."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from bench_run.fs import (
    allocate_stamp_dir,
    cell_store_parent,
    find_cell_store_dir,
    iter_cell_store_dirs,
    json_bytes,
    utc_now_iso,
)
from bench_run.config import toml_bytes, workspace_root
from bench_run.ledger.base import CellHandle, CellPackage, CellRecord, CellSpec
from bench_run.execution.server.aggregate import maybe_aggregate_ablation, refresh_cell_status
from bench_run.execution.server.claims import ClaimQueue
from bench_run.persistence.local import LocalFsPersistence


def _fp_key(fingerprint: str) -> str:
    s = fingerprint
    if s.startswith("sha256:"):
        s = s[7:]
    return "".join(c if c.isalnum() else "_" for c in s)[:128] or "unknown"


class ServerStore:
    """Ledger + claim queue on coordinator Persistence root."""

    distributed = True

    def __init__(
        self,
        data_dir: Path | str | None = None,
        *,
        lease_scan_s: float = 10.0,
        persistence: LocalFsPersistence | None = None,
    ) -> None:
        if data_dir is None:
            data_dir = workspace_root() / "results" / "_coordinator"
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.persistence = persistence or LocalFsPersistence(self.data_dir)
        self.results = self.data_dir
        self._lock = threading.RLock()
        self._cell_dirs: dict[str, Path] = {}
        self._ablation_dirs: dict[str, Path] = {}
        self._campaign_dirs: dict[str, Path] = {}
        self._matrix_dirs: dict[str, Path] = {}
        self._fp_index: dict[str, list[dict[str, Any]]] = {}
        self._matrix_events: dict[str, threading.Event] = {}
        self._spec_templates: dict[str, dict[str, CellSpec]] = {}  # mid → cell_id → template
        self.queue = ClaimQueue(self.data_dir, persistence=self.persistence)
        self._lease_stop = self.queue.start_expiry_scanner(lease_scan_s)
        self._index_fingerprints()
        self._scan_dirs()

    def close(self) -> None:
        self._lease_stop.set()

    def _key(self, path: Path | str) -> str:
        return self.persistence.key_for(path)

    def _put_json(self, path: Path | str, data: Any) -> None:
        self.persistence.put(self._key(path), json_bytes(data))

    def _get_json(self, path: Path | str) -> Any:
        return json.loads(self.persistence.get(self._key(path)))

    def _exists(self, path: Path | str) -> bool:
        return self.persistence.exists(self._key(path))

    def _put_bytes(self, path: Path | str, data: bytes) -> None:
        self.persistence.put(self._key(path), data)

    def _scan_dirs(self) -> None:
        for d in iter_cell_store_dirs(self.data_dir):
            self._cell_dirs[d.name] = d
        for sub, mapping in (
            ("ablations", self._ablation_dirs),
            ("campaigns", self._campaign_dirs),
            ("matrices", self._matrix_dirs),
        ):
            root = self.data_dir / sub
            if not root.is_dir():
                continue
            for d in root.iterdir():
                if d.is_dir():
                    mapping[d.name] = d

    def _index_fingerprints(self) -> None:
        from bench_run.reuse import coerce_fp_entries, fp_entry_from_meta

        self._fp_index = {}
        fp_root = self.data_dir / "fingerprints"
        if fp_root.is_dir():
            for d in fp_root.iterdir():
                if not d.is_dir():
                    continue
                key = f"fingerprints/{d.name}/cells.json"
                if not self.persistence.exists(key):
                    continue
                try:
                    data = json.loads(self.persistence.get(key))
                    entries = coerce_fp_entries(data)
                    fp = data.get("fingerprint") if isinstance(data, dict) else None
                    if fp:
                        bucket = self._fp_index.setdefault(str(fp), [])
                        seen = {e.get("cell_id") for e in bucket}
                        for e in entries:
                            cid = e.get("cell_id")
                            if cid and cid not in seen:
                                bucket.append(e)
                                seen.add(cid)
                    else:
                        # Legacy docs: resolve fingerprint from cell metadata
                        for e in entries:
                            rid = e.get("cell_id")
                            if not rid:
                                continue
                            try:
                                cell_dir = find_cell_store_dir(self.data_dir, rid)
                                if cell_dir is None:
                                    continue
                                meta = self._get_json(cell_dir / "metadata.json")
                                cell_fp = meta.get("fingerprint")
                                if not cell_fp:
                                    continue
                                entry = fp_entry_from_meta(
                                    meta,
                                    cell_id=rid,
                                    result_rel=e.get("result_rel") or self._rel(cell_dir),
                                )
                                bucket = self._fp_index.setdefault(cell_fp, [])
                                if rid not in {x.get("cell_id") for x in bucket}:
                                    bucket.append(entry)
                            except Exception:
                                pass
                except Exception:
                    continue
        for d in iter_cell_store_dirs(self.data_dir):
            try:
                if not self._exists(d / "metadata.json"):
                    continue
                meta = self._get_json(d / "metadata.json")
            except Exception:
                continue
            if meta.get("status") != "complete":
                continue
            fp = meta.get("fingerprint")
            rid = meta.get("id") or d.name
            self._cell_dirs[rid] = d
            if not fp:
                continue
            entry = fp_entry_from_meta(meta, cell_id=rid, result_rel=self._rel(d))
            bucket = self._fp_index.setdefault(fp, [])
            by_id = {e.get("cell_id"): i for i, e in enumerate(bucket)}
            if rid in by_id:
                prev = bucket[by_id[rid]]
                for k, v in entry.items():
                    if v is not None and not prev.get(k):
                        prev[k] = v
            else:
                bucket.append(entry)

    def _persist_fp(self, fingerprint: str, entries: list[dict[str, Any]]) -> None:
        key = _fp_key(fingerprint)
        self.persistence.put(
            f"fingerprints/{key}/cells.json",
            json_bytes({"fingerprint": fingerprint, "cells": entries}),
        )

    def _rel(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(self.data_dir.resolve())).replace("\\", "/")
        except ValueError:
            try:
                return str(path.resolve().relative_to(workspace_root())).replace("\\", "/")
            except ValueError:
                return str(path.resolve())

    def register_cell_dir(self, cell_id: str, dir_path: Path) -> None:
        self._cell_dirs[cell_id] = Path(dir_path)

    def register_ablation_dir(self, ablation_id: str, dir_path: Path) -> None:
        self._ablation_dirs[ablation_id] = Path(dir_path)

    def register_campaign_dir(self, campaign_id: str, dir_path: Path) -> None:
        self._campaign_dirs[campaign_id] = Path(dir_path)

    def register_matrix_dir(self, matrix_id: str, dir_path: Path) -> None:
        self._matrix_dirs[matrix_id] = Path(dir_path)

    def cell_dir(self, cell_id: str) -> Path:
        if cell_id in self._cell_dirs:
            return self._cell_dirs[cell_id]
        d = find_cell_store_dir(self.data_dir, cell_id)
        if d is not None:
            self._cell_dirs[cell_id] = d
            return d
        raise KeyError(f"unknown cell_id: {cell_id}")

    def ablation_dir(self, ablation_id: str) -> Path:
        if ablation_id in self._ablation_dirs:
            return self._ablation_dirs[ablation_id]
        d = self.data_dir / "ablations" / ablation_id
        if d.is_dir():
            self._ablation_dirs[ablation_id] = d
            return d
        raise KeyError(f"unknown ablation_id: {ablation_id}")

    def campaign_dir(self, campaign_id: str) -> Path:
        if campaign_id in self._campaign_dirs:
            return self._campaign_dirs[campaign_id]
        d = self.data_dir / "campaigns" / campaign_id
        if d.is_dir():
            self._campaign_dirs[campaign_id] = d
            return d
        raise KeyError(f"unknown campaign_id: {campaign_id}")

    def allocate_cell_dir(self, stem: str) -> tuple[str, Path]:
        rid, path = allocate_stamp_dir(cell_store_parent(self.data_dir), stem)
        self._cell_dirs[rid] = path
        return rid, path

    def allocate_ablation_dir(self, stem: str) -> tuple[str, Path]:
        mid, path = allocate_stamp_dir(self.data_dir / "ablations", stem)
        self._ablation_dirs[mid] = path
        return mid, path

    def allocate_campaign_dir(self, stem: str) -> tuple[str, Path]:
        cid, path = allocate_stamp_dir(self.data_dir / "campaigns", stem)
        self._campaign_dirs[cid] = path
        return cid, path

    def matrix_dir(self, matrix_id: str) -> Path:
        if matrix_id in self._matrix_dirs:
            return self._matrix_dirs[matrix_id]
        d = self.data_dir / "matrices" / matrix_id
        if d.is_dir():
            self._matrix_dirs[matrix_id] = d
            return d
        raise KeyError(f"unknown matrix_id: {matrix_id}")

    def allocate_matrix_dir(self, stem: str) -> tuple[str, Path]:
        mid, path = allocate_stamp_dir(self.data_dir / "matrices", stem)
        self._matrix_dirs[mid] = path
        return mid, path

    def _resolve_layer_dir(self, layer_id: str) -> Path:
        for lookup in (self.ablation_dir, self.campaign_dir, self.matrix_dir):
            try:
                return lookup(layer_id)
            except KeyError:
                continue
        for sub in ("ablations", "campaigns", "matrices"):
            d = self.data_dir / sub / layer_id
            if d.is_dir() or self._exists(d / "metadata.json") or self._exists(d / "manifest.json"):
                return d
        raise KeyError(f"layer not found: {layer_id}")

    def matrix_event(self, ablation_id: str) -> threading.Event:
        with self._lock:
            ev = self._matrix_events.get(ablation_id)
            if ev is None:
                ev = threading.Event()
                self._matrix_events[ablation_id] = ev
            return ev

    def signal_ablation_terminal(self, ablation_id: str) -> None:
        self.matrix_event(ablation_id).set()

    def remember_spec_template(self, ablation_id: str, cell_id: str, spec: CellSpec) -> None:
        tmpl = dict(spec)
        tmpl.pop("cell_id", None)
        tmpl.pop("claim_id", None)
        self._spec_templates.setdefault(ablation_id, {})[cell_id] = tmpl

    # --- Runs ---

    def create_cell(self, spec: CellSpec) -> CellHandle:
        stem = spec.get("name") or spec.get("config_stem") or "cell"
        cell_id = spec.get("cell_id")
        if cell_id:
            path = cell_store_parent(self.data_dir) / cell_id
            path.mkdir(parents=True, exist_ok=True)
            self._cell_dirs[cell_id] = path
        else:
            cell_id, path = self.allocate_cell_dir(str(stem))
        now = utc_now_iso()
        meta = {
            "id": cell_id,
            "layer": "cell",
            "status": "queued",
            "config_stem": spec.get("config_stem") or stem,
            "name": stem,
            "created_at": now,
            "updated_at": now,
            "finished_at": None,
            "paths": {"dir": self._rel(path), "config": "config.toml", "log": "log.txt"},
            "fingerprint": spec.get("fingerprint"),
            "code_ref": spec.get("code_ref"),
            "inputs_fp": spec.get("inputs_fp"),
            "pins": {},
            "parent": spec.get("parent"),
            "params": spec.get("params") or {},
        }
        meta["updated_at"] = utc_now_iso()
        self._put_json(path / "metadata.json", meta)
        if spec.get("config_data") is not None:
            self._put_bytes(path / "config.toml", toml_bytes(spec["config_data"]))
        elif spec.get("config_toml"):
            self._put_bytes(path / "config.toml", spec["config_toml"].encode("utf-8"))
        self._put_bytes(path / "log.txt", b"")
        self._put_json(path / "metrics.json", {"cell": {}, "items": {}})
        return {"cell_id": cell_id, "dir": str(path), "status": "queued"}

    def put_output(self, cell_id: str, relative_path: str, data: bytes) -> None:
        out = self.cell_dir(cell_id) / relative_path
        self._put_bytes(out, data)

    def _apply_package_files(self, cell_id: str, package: CellPackage) -> None:
        """Coordinator aggregate+seal: write package fields through Persistence."""
        path = self.cell_dir(cell_id)
        if package.get("metrics") is not None:
            self._put_json(path / "metrics.json", package["metrics"])
        if package.get("config_toml"):
            self._put_bytes(path / "config.toml", package["config_toml"].encode("utf-8"))
        if package.get("log") is not None:
            self._put_bytes(path / "log.txt", package["log"].encode("utf-8"))
        for art in package.get("artifacts") or []:
            rel = art.get("relative_path") or art.get("filename")
            data = art.get("data")
            if rel is None or data is None:
                continue
            raw = data.encode("utf-8") if isinstance(data, str) else data
            self._put_bytes(path / rel, raw)

    def apply_terminal_package(
        self,
        cell_id: str,
        status: str,
        package: CellPackage | None = None,
        *,
        error: str | None = None,
    ) -> CellRecord:
        """Store package, update parent ablation cell, maybe aggregate. Raises KeyError/Conflict."""
        with self._lock:
            path = self.cell_dir(cell_id)
            meta = self._get_json(path / "metadata.json")
            cur = meta.get("status")
            terminal = ("complete", "failed", "cancelled")
            if cur in terminal:
                if cur == status:
                    return self.get_cell(cell_id)
                raise ConflictError(f"run {cell_id} is {cur}, cannot set {status}")

            if package:
                self._apply_package_files(cell_id, package)
                pins = (package.get("metadata") or {}).get("pins")
                if pins:
                    meta["pins"] = dict(pins)
                if package.get("metadata") and package["metadata"].get("fingerprint"):
                    meta["fingerprint"] = package["metadata"]["fingerprint"]

            now = utc_now_iso()
            meta["status"] = status
            meta["finished_at"] = now
            meta["updated_at"] = now
            if error is not None:
                meta["error"] = error
            elif package and (package.get("metadata") or {}).get("error"):
                meta["error"] = package["metadata"]["error"]
            self._put_json(path / "metadata.json", meta)

            # drop claim
            claim_id = meta.get("claim_id") or (self.queue.by_cell.get(cell_id))
            if claim_id:
                self.queue.drop_claim(claim_id)
            meta["claim_id"] = None
            meta["lease_expires_at"] = None
            meta["updated_at"] = utc_now_iso()
            self._put_json(path / "metadata.json", meta)

            if status == "complete":
                from bench_run.reuse import fp_entry_from_meta

                # Prefer package metadata for code_ref / inputs_fp when present
                if package and package.get("metadata"):
                    pkg_meta = package["metadata"]
                    for key in ("code_ref", "inputs_fp", "fingerprint"):
                        if pkg_meta.get(key) is not None:
                            meta[key] = pkg_meta[key]
                    self._put_json(path / "metadata.json", meta)
                fp = meta.get("fingerprint")
                if fp:
                    entry = fp_entry_from_meta(
                        meta, cell_id=cell_id, result_rel=self._rel(path)
                    )
                    bucket = self._fp_index.setdefault(fp, [])
                    by_id = {e.get("cell_id"): i for i, e in enumerate(bucket)}
                    if cell_id in by_id:
                        bucket[by_id[cell_id]] = entry
                    else:
                        bucket.append(entry)
                    self._persist_fp(fp, bucket)

            parent = meta.get("parent") or {}
            if parent.get("layer") == "ablation" and parent.get("id"):
                self._update_ablation_for_attempt(cell_id, status, parent)
            elif parent.get("layer") == "matrix" and parent.get("id"):
                self._update_matrix_for_attempt(cell_id, status, parent)

            return self.get_cell(cell_id)

    def _update_ablation_for_attempt(self, attempt_id: str, status: str, parent: dict) -> None:
        ablation_id = parent["id"]
        entry_id = parent.get("cell_id")
        try:
            manifest = self.get_manifest(ablation_id)
        except KeyError:
            return
        repeats = int(manifest.get("repeats") or 1)
        max_failures = int(manifest.get("max_failures") or repeats)
        for cell in manifest.get("cells") or []:
            if cell.get("id") != entry_id:
                continue
            for key in ("completed_cell_ids", "failed_cell_ids", "cancelled_cell_ids"):
                cell.setdefault(key, [])
            # remove from other lists
            for key in ("completed_cell_ids", "failed_cell_ids", "cancelled_cell_ids"):
                if attempt_id in cell[key]:
                    cell[key].remove(attempt_id)
            if status == "complete":
                cell["completed_cell_ids"].append(attempt_id)
            elif status == "failed":
                cell["failed_cell_ids"].append(attempt_id)
            elif status == "cancelled":
                cell["cancelled_cell_ids"].append(attempt_id)
                cell["status"] = "cancelled"
            refresh_cell_status(cell, repeats=repeats, max_failures=max_failures)

            # replacement enqueue on failure
            if (
                status == "failed"
                and cell.get("status") not in ("ok", "failed", "cancelled")
                and len(cell["completed_cell_ids"]) < repeats
                and len(cell["failed_cell_ids"]) < max_failures
            ):
                in_flight = self.queue.in_flight_for_cell(ablation_id, entry_id)
                need = repeats - len(cell["completed_cell_ids"]) - in_flight
                tmpl = (self._spec_templates.get(ablation_id) or {}).get(entry_id)
                if tmpl and need > 0:
                    for _ in range(need):
                        new_spec = dict(tmpl)
                        stem = new_spec.get("config_stem") or "cell"
                        new_id, _ = self.allocate_cell_dir(str(stem))
                        new_spec["cell_id"] = new_id
                        parent2 = dict(new_spec.get("parent") or {})
                        parent2["repeat_index"] = (
                            len(cell["completed_cell_ids"]) + len(cell["failed_cell_ids"])
                        )
                        new_spec["parent"] = parent2
                        self.create_cell(new_spec)
                        self.enqueue_cell(new_spec)

            break
        self.put_manifest(ablation_id, manifest)
        maybe_aggregate_ablation(self, ablation_id)

    def _update_matrix_for_attempt(self, attempt_id: str, status: str, parent: dict) -> None:
        matrix_id = parent["id"]
        node_id = parent.get("node_id") or parent.get("cell_id")
        try:
            manifest = self.get_matrix_manifest(matrix_id)
        except KeyError:
            try:
                manifest = self.get_manifest(matrix_id)
            except KeyError:
                return
        repeats = int(manifest.get("repeats") or 1)
        max_failures = int(manifest.get("max_failures") or repeats)
        for node in manifest.get("nodes") or []:
            if node.get("id") != node_id:
                continue
            for key in ("completed_cell_ids", "failed_cell_ids", "cancelled_cell_ids"):
                node.setdefault(key, [])
            for key in ("completed_cell_ids", "failed_cell_ids", "cancelled_cell_ids"):
                if attempt_id in node[key]:
                    node[key].remove(attempt_id)
            if status == "complete":
                node["completed_cell_ids"].append(attempt_id)
            elif status == "failed":
                node["failed_cell_ids"].append(attempt_id)
            elif status == "cancelled":
                node["cancelled_cell_ids"].append(attempt_id)
                node["status"] = "cancelled"
            refresh_cell_status(node, repeats=repeats, max_failures=max_failures)

            if (
                status == "failed"
                and node.get("status") not in ("ok", "failed", "cancelled")
                and len(node["completed_cell_ids"]) < repeats
                and len(node["failed_cell_ids"]) < max_failures
            ):
                in_flight = self.queue.in_flight_for_cell(matrix_id, node_id)
                need = repeats - len(node["completed_cell_ids"]) - in_flight
                tmpl = (self._spec_templates.get(matrix_id) or {}).get(node_id)
                if tmpl and need > 0:
                    for _ in range(need):
                        new_spec = dict(tmpl)
                        stem = new_spec.get("config_stem") or "cell"
                        new_id, _ = self.allocate_cell_dir(str(stem))
                        new_spec["cell_id"] = new_id
                        parent2 = dict(new_spec.get("parent") or {})
                        parent2["repeat_index"] = (
                            len(node["completed_cell_ids"]) + len(node["failed_cell_ids"])
                        )
                        new_spec["parent"] = parent2
                        self.create_cell(new_spec)
                        self.enqueue_cell(new_spec)
            break
        self.put_matrix_manifest(matrix_id, manifest)
        self.signal_ablation_terminal(matrix_id)

    def complete_cell(self, cell_id: str, package: CellPackage | None = None) -> None:
        pkg = package or {"metadata": {"status": "complete"}, "metrics": {}}
        meta = dict(pkg.get("metadata") or {})
        meta["status"] = "complete"
        pkg = dict(pkg)
        pkg["metadata"] = meta
        self.apply_terminal_package(cell_id, "complete", pkg)

    def fail_cell(self, cell_id: str, error: str, package: CellPackage | None = None) -> None:
        pkg = package or {"metadata": {"status": "failed", "error": error}, "metrics": {}}
        meta = dict(pkg.get("metadata") or {})
        meta["status"] = "failed"
        meta.setdefault("error", error)
        pkg = dict(pkg)
        pkg["metadata"] = meta
        self.apply_terminal_package(cell_id, "failed", pkg, error=error)

    def cancel_cell(self, cell_id: str, reason: str = "") -> None:
        self.apply_terminal_package(
            cell_id,
            "cancelled",
            {"metadata": {"status": "cancelled", "error": reason or None}, "metrics": {}},
            error=reason or None,
        )

    def get_cell(self, cell_id: str) -> CellRecord:
        path = self.cell_dir(cell_id)
        meta = self._get_json(path / "metadata.json")
        claim_id = meta.get("claim_id")
        lease_exp = meta.get("lease_expires_at")
        if cell_id in self.queue.by_cell:
            cid = self.queue.by_cell[cell_id]
            lease = self.queue.leases.get(cid)
            if lease:
                claim_id = cid
                from datetime import datetime, timezone

                lease_exp = datetime.fromtimestamp(lease.expires_at, tz=timezone.utc).strftime(
                    "%Y-%m-%dT%H:%M:%SZ"
                )
        return {
            "cell_id": cell_id,
            "status": meta.get("status", "unknown"),
            "fingerprint": meta.get("fingerprint"),
            "config_stem": meta.get("config_stem"),
            "params": meta.get("params") or {},
            "parent": meta.get("parent"),
            "claim_id": claim_id,
            "lease_expires_at": lease_exp,
            "error": meta.get("error"),
            "created_at": meta.get("created_at", ""),
            "updated_at": meta.get("updated_at", ""),
            "finished_at": meta.get("finished_at"),
            "package_present": self._exists(path / "metrics.json")
            and meta.get("status") in ("complete", "failed", "cancelled"),
        }

    def find_completed_cells(
        self,
        fingerprint: str,
        *,
        limit: int,
    ) -> list[str]:
        from bench_run.reuse import select_fp_cell_ids

        self._index_fingerprints()
        entries = list(self._fp_index.get(fingerprint, []))
        return select_fp_cell_ids(entries, limit=limit)

    # --- Ablation / campaign ---

    def get_manifest(self, layer_id: str) -> dict:
        for lookup in (self.ablation_dir, self.campaign_dir, self.matrix_dir):
            try:
                d = lookup(layer_id)
                return self._get_json(d / "manifest.json")
            except KeyError:
                continue
        for sub in ("ablations", "campaigns", "matrices"):
            d = self.data_dir / sub / layer_id
            if self._exists(d / "manifest.json"):
                return self._get_json(d / "manifest.json")
        raise KeyError(f"manifest not found: {layer_id}")

    def put_manifest(self, layer_id: str, manifest: dict) -> None:
        try:
            d = self.ablation_dir(layer_id)
        except KeyError:
            d = self.data_dir / "ablations" / layer_id
            d.mkdir(parents=True, exist_ok=True)
            self._ablation_dirs[layer_id] = d
        manifest = dict(manifest)
        manifest["updated_at"] = utc_now_iso()
        self._put_json(d / "manifest.json", manifest)

    def get_layer_metadata(self, layer_id: str) -> dict:
        d = self._resolve_layer_dir(layer_id)
        return self._get_json(d / "metadata.json")

    def put_layer_metadata(self, layer_id: str, metadata: dict) -> None:
        d = self._resolve_layer_dir(layer_id)
        metadata = dict(metadata)
        metadata["updated_at"] = utc_now_iso()
        self._put_json(d / "metadata.json", metadata)

    def get_ablation_stats(self, ablation_id: str) -> dict:
        return self._get_json(self.ablation_dir(ablation_id) / "stats.json")

    def put_ablation_stats(self, ablation_id: str, stats: dict) -> None:
        self._put_json(self.ablation_dir(ablation_id) / "stats.json", stats)

    def get_ablation_compare(self, ablation_id: str) -> dict:
        return self._get_json(self.ablation_dir(ablation_id) / "compare.json")

    def put_ablation_compare(self, ablation_id: str, compare: dict) -> None:
        self._put_json(self.ablation_dir(ablation_id) / "compare.json", compare)

    def put_ablation_figure(self, ablation_id: str, name: str, png: bytes) -> None:
        from bench_run.reporting.figures import figure_filename

        fname = figure_filename(name)
        self._put_bytes(self.ablation_dir(ablation_id) / "figures" / fname, png)

    def wait_ablation_terminal(self, ablation_id: str, *, timeout_s: float | None = None) -> dict:
        from bench_run.execution.server.aggregate import ablation_all_terminal

        try:
            manifest = self.get_manifest(ablation_id)
            if ablation_all_terminal(manifest):
                maybe_aggregate_ablation(self, ablation_id)
                return self.get_manifest(ablation_id)
        except KeyError:
            pass
        ev = self.matrix_event(ablation_id)
        if timeout_s is None:
            ev.wait()
        else:
            ev.wait(timeout_s)
        return self.get_manifest(ablation_id)

    def put_campaign_manifest(self, campaign_id: str, manifest: dict) -> None:
        try:
            d = self.campaign_dir(campaign_id)
        except KeyError:
            d = self.data_dir / "campaigns" / campaign_id
            d.mkdir(parents=True, exist_ok=True)
            self._campaign_dirs[campaign_id] = d
        manifest = dict(manifest)
        manifest["updated_at"] = utc_now_iso()
        self._put_json(d / "manifest.json", manifest)

    def get_winners(self, campaign_id: str) -> dict:
        path = self.campaign_dir(campaign_id) / "winners.json"
        if not self._exists(path):
            return {"phases": {}}
        return self._get_json(path)

    def put_winners(self, campaign_id: str, winners: dict) -> None:
        self._put_json(self.campaign_dir(campaign_id) / "winners.json", winners)

    def put_campaign_figure(self, campaign_id: str, name: str, png: bytes) -> None:
        from bench_run.reporting.figures import figure_filename

        fname = figure_filename(name)
        self._put_bytes(self.campaign_dir(campaign_id) / "figures" / fname, png)

    def put_handoff(self, campaign_id: str, handoff: dict) -> None:
        self._put_json(self.campaign_dir(campaign_id) / "handoff.json", handoff)

    def get_handoff(self, campaign_id: str) -> dict:
        path = self.campaign_dir(campaign_id) / "handoff.json"
        if not self._exists(path):
            return {"params": {}, "artifacts": {}, "by_phase": {}}
        return self._get_json(path)

    def put_handoff_artifact(
        self,
        campaign_id: str,
        phase_id: str | int,
        stem: str,
        data: bytes,
        *,
        filename: str,
    ) -> str:
        d = self.campaign_dir(campaign_id)
        return self._write_handoff_artifact(d, phase_id, stem, data, filename=filename)

    def get_matrix_manifest(self, matrix_id: str) -> dict:
        return self._get_json(self.matrix_dir(matrix_id) / "manifest.json")

    def put_matrix_manifest(self, matrix_id: str, manifest: dict) -> None:
        try:
            d = self.matrix_dir(matrix_id)
        except KeyError:
            d = self.data_dir / "matrices" / matrix_id
            d.mkdir(parents=True, exist_ok=True)
            self._matrix_dirs[matrix_id] = d
        manifest = dict(manifest)
        manifest["updated_at"] = utc_now_iso()
        self._put_json(d / "manifest.json", manifest)

    def get_matrix_paths(self, matrix_id: str) -> dict:
        path = self.matrix_dir(matrix_id) / "paths.json"
        if not self._exists(path):
            return {"paths": []}
        return self._get_json(path)

    def put_matrix_paths(self, matrix_id: str, paths: dict) -> None:
        self._put_json(self.matrix_dir(matrix_id) / "paths.json", paths)

    def get_matrix_stats(self, matrix_id: str) -> dict:
        return self._get_json(self.matrix_dir(matrix_id) / "stats.json")

    def put_matrix_stats(self, matrix_id: str, stats: dict) -> None:
        self._put_json(self.matrix_dir(matrix_id) / "stats.json", stats)

    def get_matrix_compare(self, matrix_id: str) -> dict:
        return self._get_json(self.matrix_dir(matrix_id) / "compare.json")

    def put_matrix_compare(self, matrix_id: str, compare: dict) -> None:
        self._put_json(self.matrix_dir(matrix_id) / "compare.json", compare)

    def put_matrix_figure(self, matrix_id: str, name: str, png: bytes) -> None:
        from bench_run.reporting.figures import figure_filename

        fname = figure_filename(name)
        self._put_bytes(self.matrix_dir(matrix_id) / "figures" / fname, png)

    def put_matrix_handoff_artifact(
        self,
        matrix_id: str,
        node_id: str | int,
        stem: str,
        data: bytes,
        *,
        filename: str,
    ) -> str:
        d = self.matrix_dir(matrix_id)
        return self._write_handoff_artifact(d, node_id, stem, data, filename=filename)

    def _write_handoff_artifact(
        self,
        root: Path,
        key: str | int,
        stem: str,
        data: bytes,
        *,
        filename: str,
    ) -> str:
        src = Path(filename)
        out_name = stem if src.suffix == "" else f"{stem}{src.suffix}"
        if Path(stem).suffix:
            out_name = stem
        elif src.name and src.suffix:
            out_name = f"{Path(stem).stem}{src.suffix}"
        dest = root / "handoff" / str(key) / out_name
        self._put_bytes(dest, data)
        return f"handoff/{key}/{out_name}"

    def wait_matrix_progress(
        self, matrix_id: str, *, timeout_s: float | None = None
    ) -> dict:
        ev = self.matrix_event(matrix_id)
        # Clear so a prior signal does not busy-spin; timeout covers lost races.
        ev.clear()
        if timeout_s is None:
            ev.wait()
        else:
            ev.wait(timeout_s)
        try:
            return self.get_matrix_manifest(matrix_id)
        except KeyError:
            return self.get_manifest(matrix_id)

    # --- Claims ---

    def enqueue_cell(self, spec: CellSpec) -> None:
        spec = dict(spec)
        if not spec.get("cell_id"):
            stem = spec.get("name") or spec.get("config_stem") or "cell"
            rid, _ = self.allocate_cell_dir(str(stem))
            spec["cell_id"] = rid
            self.create_cell(spec)
        else:
            rid = spec["cell_id"]
            try:
                self.cell_dir(rid)
            except KeyError:
                self.create_cell(spec)
            else:
                # ensure queued status if new
                path = self.cell_dir(rid)
                if not self._exists(path / "metadata.json"):
                    self.create_cell(spec)
        parent = spec.get("parent") or {}
        if (
            parent.get("layer") in ("ablation", "matrix")
            and parent.get("id")
            and parent.get("cell_id")
        ):
            self.remember_spec_template(parent["id"], parent["cell_id"], spec)
        # mark running/queued
        try:
            path = self.cell_dir(spec["cell_id"])
            meta = self._get_json(path / "metadata.json")
            if meta.get("status") not in ("complete", "failed", "cancelled"):
                meta["status"] = "queued"
                meta["updated_at"] = utc_now_iso()
                self._put_json(path / "metadata.json", meta)
        except Exception:
            pass
        self.queue.enqueue(spec)

    def claim_cell(
        self,
        *,
        worker_id: str,
        lease_s: int = 300,
        filters: dict | None = None,
    ) -> CellSpec | None:
        spec = self.queue.claim(worker_id=worker_id, lease_s=lease_s, filters=filters)
        if spec is None:
            return None
        rid = spec.get("cell_id")
        if rid:
            try:
                path = self.cell_dir(rid)
                meta = self._get_json(path / "metadata.json")
                meta["status"] = "running"
                meta["claim_id"] = spec.get("claim_id")
                meta["updated_at"] = utc_now_iso()
                self._put_json(path / "metadata.json", meta)
            except Exception:
                pass
        return spec

    def heartbeat_claim(self, claim_id: str) -> None:
        self.queue.heartbeat(claim_id)

    def release_claim(self, claim_id: str) -> None:
        spec = self.queue.release(claim_id, requeue=True)
        if spec and spec.get("cell_id"):
            try:
                path = self.cell_dir(spec["cell_id"])
                meta = self._get_json(path / "metadata.json")
                if meta.get("status") not in ("complete", "failed", "cancelled"):
                    meta["status"] = "queued"
                    meta["claim_id"] = None
                    meta["updated_at"] = utc_now_iso()
                    self._put_json(path / "metadata.json", meta)
            except Exception:
                pass

    def resolve_artifact_path(self, rel: str) -> Path:
        p = Path(rel)
        if p.is_absolute():
            return p
        return self.data_dir / rel


class ConflictError(Exception):
    pass
