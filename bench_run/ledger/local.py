"""Local filesystem ledger under workspace/results/."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bench_run.fs import (
    allocate_stamp_dir,
    cell_results_parent,
    find_cell_result_dir,
    iter_cell_result_dirs,
    utc_now_iso,
)
from bench_run.config import bench_run_dir, toml_bytes, workspace_root
from bench_run.ledger.base import CellHandle, CellPackage, CellRecord, CellSpec
from bench_run.persistence.local import LocalFsPersistence


def _fp_index_key(fingerprint: str) -> str:
    s = fingerprint
    if s.startswith("sha256:"):
        s = s[7:]
    safe = "".join(c if c.isalnum() else "_" for c in s)[:128] or "unknown"
    return f"results/_index/fingerprints/{safe}/cells.json"


class LocalFsLedger:
    def __init__(
        self,
        root: Path | None = None,
        *,
        persistence: LocalFsPersistence | None = None,
    ) -> None:
        self.root = Path(root) if root is not None else bench_run_dir()
        self.persistence = persistence or LocalFsPersistence(self.root)
        self.results = self.root / "results"
        self._cell_dirs: dict[str, Path] = {}
        self._ablation_dirs: dict[str, Path] = {}
        self._campaign_dirs: dict[str, Path] = {}
        self._matrix_dirs: dict[str, Path] = {}
        self._index_fingerprints()

    def _key(self, path: Path) -> str:
        return self.persistence.key_for(path)

    def _put_json(self, path: Path, data: Any) -> None:
        from bench_run.fs import json_bytes, utc_now_iso

        self.persistence.put(self._key(path), json_bytes(data))

    def _get_json(self, path: Path) -> Any:
        import json

        return json.loads(self.persistence.get(self._key(path)).decode("utf-8"))

    def _exists(self, path: Path) -> bool:
        try:
            return self.persistence.exists(self._key(path))
        except ValueError:
            return False

    def _put_bytes(self, path: Path, data: bytes) -> None:
        self.persistence.put(self._key(path), data)

    def _index_fingerprints(self) -> None:
        from bench_run.reuse import coerce_fp_entries, fp_entry_from_meta

        self._fp_index: dict[str, list[dict[str, Any]]] = {}
        # Prefer persisted index docs when present
        fp_root = self.results / "_index" / "fingerprints"
        if fp_root.is_dir():
            for d in fp_root.iterdir():
                if not d.is_dir():
                    continue
                doc_path = d / "cells.json"
                if not self._exists(doc_path):
                    continue
                try:
                    doc = self._get_json(doc_path)
                except Exception:
                    continue
                entries = coerce_fp_entries(doc)
                fp = None
                if isinstance(doc, dict):
                    fp = doc.get("fingerprint")
                if not fp and entries:
                    # legacy doc without fingerprint field — filled on scan below
                    continue
                if fp:
                    bucket = self._fp_index.setdefault(str(fp), [])
                    seen = {e.get("cell_id") for e in bucket}
                    for e in entries:
                        cid = e.get("cell_id")
                        if cid and cid not in seen:
                            bucket.append(e)
                            seen.add(cid)
        for d in iter_cell_result_dirs(self.results):
            meta_path = d / "metadata.json"
            if not self._exists(meta_path):
                continue
            try:
                meta = self._get_json(meta_path)
            except Exception:
                continue
            if meta.get("status") != "complete":
                continue
            fp = meta.get("fingerprint")
            cid = meta.get("id") or d.name
            self._cell_dirs[cid] = d
            if not fp:
                continue
            try:
                rel = str(d.resolve().relative_to(self.root.resolve())).replace("\\", "/")
            except ValueError:
                rel = str(d)
            entry = fp_entry_from_meta(meta, cell_id=cid, result_rel=rel)
            bucket = self._fp_index.setdefault(fp, [])
            by_id = {e.get("cell_id"): i for i, e in enumerate(bucket)}
            if cid in by_id:
                # Merge: fill missing fields from live metadata
                prev = bucket[by_id[cid]]
                for k, v in entry.items():
                    if v is not None and not prev.get(k):
                        prev[k] = v
            else:
                bucket.append(entry)

    def _rel(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(workspace_root()))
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
        d = find_cell_result_dir(self.results, cell_id)
        if d is not None:
            self._cell_dirs[cell_id] = d
            return d
        raise KeyError(f"unknown cell_id: {cell_id}")

    def ablation_dir(self, ablation_id: str) -> Path:
        if ablation_id in self._ablation_dirs:
            return self._ablation_dirs[ablation_id]
        d = self.results / "ablation" / ablation_id
        if d.is_dir():
            self._ablation_dirs[ablation_id] = d
            return d
        raise KeyError(f"unknown ablation_id: {ablation_id}")

    def campaign_dir(self, campaign_id: str) -> Path:
        if campaign_id in self._campaign_dirs:
            return self._campaign_dirs[campaign_id]
        d = self.results / "campaign" / campaign_id
        if d.is_dir():
            self._campaign_dirs[campaign_id] = d
            return d
        raise KeyError(f"unknown campaign_id: {campaign_id}")

    def matrix_dir(self, matrix_id: str) -> Path:
        if matrix_id in self._matrix_dirs:
            return self._matrix_dirs[matrix_id]
        d = self.results / "matrix" / matrix_id
        if d.is_dir():
            self._matrix_dirs[matrix_id] = d
            return d
        raise KeyError(f"unknown matrix_id: {matrix_id}")

    def allocate_cell_dir(self, stem: str) -> tuple[str, Path]:
        rid, path = allocate_stamp_dir(cell_results_parent(self.results), stem)
        self._cell_dirs[rid] = path
        return rid, path

    def allocate_ablation_dir(self, stem: str) -> tuple[str, Path]:
        mid, path = allocate_stamp_dir(self.results / "ablation", stem)
        self._ablation_dirs[mid] = path
        return mid, path

    def allocate_campaign_dir(self, stem: str) -> tuple[str, Path]:
        cid, path = allocate_stamp_dir(self.results / "campaign", stem)
        self._campaign_dirs[cid] = path
        return cid, path

    def allocate_matrix_dir(self, stem: str) -> tuple[str, Path]:
        mid, path = allocate_stamp_dir(self.results / "matrix", stem)
        self._matrix_dirs[mid] = path
        return mid, path

    # --- Runs ---

    def create_cell(self, spec: CellSpec) -> CellHandle:
        stem = spec.get("name") or spec.get("config_stem") or "cell"
        cell_id = spec.get("cell_id")
        if cell_id:
            path = cell_results_parent(self.results) / cell_id
            path.mkdir(parents=True, exist_ok=True)
            self._cell_dirs[cell_id] = path
        else:
            cell_id, path = self.allocate_cell_dir(str(stem))
        now = utc_now_iso()
        meta = {
            "id": cell_id,
            "layer": "cell",
            "status": "running",
            "config_stem": spec.get("config_stem") or stem,
            "name": stem,
            "created_at": now,
            "updated_at": now,
            "finished_at": None,
            "paths": {
                "dir": self._rel(path),
                "config": "config.toml",
                "log": "log.txt",
            },
            "fingerprint": spec.get("fingerprint"),
            "code_ref": spec.get("code_ref"),
            "inputs_fp": spec.get("inputs_fp"),
            "pins": {},
            "parent": spec.get("parent"),
        }
        meta = dict(meta)
        meta["updated_at"] = utc_now_iso()
        self._put_json(path / "metadata.json", meta)
        if "config_data" in spec and spec["config_data"] is not None:
            self._put_bytes(path / "config.toml", toml_bytes(spec["config_data"]))
        elif spec.get("config_toml"):
            self._put_bytes(path / "config.toml", spec["config_toml"].encode("utf-8"))
        self._put_bytes(path / "log.txt", b"")
        self._put_json(path / "metrics.json", {"cell": {}, "items": {}})
        return {"cell_id": cell_id, "dir": str(path), "status": "running"}

    def put_output(self, cell_id: str, relative_path: str, data: bytes) -> None:
        self._put_bytes(self.cell_dir(cell_id) / relative_path, data)

    def _persist_fp_index(self, fingerprint: str) -> None:
        from bench_run.fs import json_bytes

        key = _fp_index_key(fingerprint)
        entries = list(self._fp_index.get(fingerprint) or [])
        self.persistence.put(
            key,
            json_bytes({"fingerprint": fingerprint, "cells": entries}),
        )

    def _delete_fp_index(self, fingerprint: str) -> None:
        """Remove an empty fingerprint index doc and its directory if empty."""
        key = _fp_index_key(fingerprint)
        try:
            self.persistence.delete(key)
        except KeyError:
            pass
        self._fp_index.pop(fingerprint, None)
        # Drop empty parent dir (…/fingerprints/<safe>/)
        try:
            parent = self.persistence.path(key).parent
            if parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError:
            pass

    def _finalize_cell(self, cell_id: str, status: str, *, error: str | None = None) -> None:
        from bench_run.reuse import fp_entry_from_meta

        path = self.cell_dir(cell_id)
        meta = dict(self._get_json(path / "metadata.json"))
        meta["status"] = status
        meta["finished_at"] = utc_now_iso()
        meta["updated_at"] = meta["finished_at"]
        if error is not None:
            meta["error"] = error
        self._put_json(path / "metadata.json", meta)
        if status == "complete":
            fp = meta.get("fingerprint")
            if fp:
                try:
                    rel = str(path.resolve().relative_to(self.root.resolve())).replace(
                        "\\", "/"
                    )
                except ValueError:
                    rel = str(path)
                entry = fp_entry_from_meta(meta, cell_id=cell_id, result_rel=rel)
                bucket = self._fp_index.setdefault(fp, [])
                by_id = {e.get("cell_id"): i for i, e in enumerate(bucket)}
                if cell_id in by_id:
                    bucket[by_id[cell_id]] = entry
                else:
                    bucket.append(entry)
                self._persist_fp_index(fp)

    def complete_cell(self, cell_id: str, package: CellPackage | None = None) -> None:
        if package and package.get("metrics") is not None:
            self._put_json(self.cell_dir(cell_id) / "metrics.json", package["metrics"])
        self._finalize_cell(cell_id, "complete")

    def fail_cell(self, cell_id: str, error: str, package: CellPackage | None = None) -> None:
        if package and package.get("metrics") is not None:
            self._put_json(self.cell_dir(cell_id) / "metrics.json", package["metrics"])
        self._finalize_cell(cell_id, "failed", error=error)

    def cancel_cell(self, cell_id: str, reason: str = "") -> None:
        self._finalize_cell(cell_id, "cancelled", error=reason or None)

    def get_cell(self, cell_id: str) -> CellRecord:
        path = self.cell_dir(cell_id)
        meta = self._get_json(path / "metadata.json")
        return {
            "cell_id": cell_id,
            "status": meta.get("status", "unknown"),
            "fingerprint": meta.get("fingerprint"),
            "config_stem": meta.get("config_stem"),
            "params": {},
            "parent": meta.get("parent"),
            "claim_id": None,
            "lease_expires_at": None,
            "error": meta.get("error"),
            "created_at": meta.get("created_at", ""),
            "updated_at": meta.get("updated_at", ""),
            "finished_at": meta.get("finished_at"),
            "package_present": self._exists(path / "metrics.json"),
        }

    def find_completed_cells(
        self,
        fingerprint: str,
        *,
        limit: int,
    ) -> list[str]:
        from bench_run.reuse import select_fp_cell_ids

        # refresh from disk for safety
        self._index_fingerprints()
        entries = list(self._fp_index.get(fingerprint, []))
        return select_fp_cell_ids(entries, limit=limit)

    # --- Ablation ---

    def get_manifest(self, layer_id: str) -> dict:
        for lookup in (self.ablation_dir, self.campaign_dir, self.matrix_dir):
            try:
                d = lookup(layer_id)
            except KeyError:
                continue
            return self._get_json(d / "manifest.json")
        for layer in ("ablation", "campaign", "matrix"):
            path = self.results / layer / layer_id / "manifest.json"
            if self._exists(path):
                return self._get_json(path)
        raise KeyError(f"manifest not found: {layer_id}")

    def put_manifest(self, layer_id: str, manifest: dict) -> None:
        try:
            d = self.ablation_dir(layer_id)
        except KeyError:
            d = self.results / "ablation" / layer_id
            self._ablation_dirs[layer_id] = d
        manifest = dict(manifest)
        manifest["updated_at"] = utc_now_iso()
        self._put_json(d / "manifest.json", manifest)

    def get_layer_metadata(self, layer_id: str) -> dict:
        for lookup in (self.ablation_dir, self.campaign_dir, self.matrix_dir):
            try:
                d = lookup(layer_id)
            except KeyError:
                continue
            return self._get_json(d / "metadata.json")
        for layer in ("ablation", "campaign", "matrix"):
            path = self.results / layer / layer_id / "metadata.json"
            if self._exists(path):
                return self._get_json(path)
        raise KeyError(f"metadata not found: {layer_id}")

    def put_layer_metadata(self, layer_id: str, metadata: dict) -> None:
        for lookup in (self.ablation_dir, self.campaign_dir, self.matrix_dir):
            try:
                d = lookup(layer_id)
            except KeyError:
                continue
            meta = dict(metadata)
            meta["updated_at"] = utc_now_iso()
            self._put_json(d / "metadata.json", meta)
            return
        raise KeyError(f"unknown layer_id: {layer_id}")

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
        return self.get_manifest(ablation_id)

    # --- Campaign ---

    def put_campaign_manifest(self, campaign_id: str, manifest: dict) -> None:
        try:
            d = self.campaign_dir(campaign_id)
        except KeyError:
            d = self.results / "campaign" / campaign_id
            self._campaign_dirs[campaign_id] = d
        manifest = dict(manifest)
        manifest["updated_at"] = utc_now_iso()
        self._put_json(d / "manifest.json", manifest)

    def get_winners(self, campaign_id: str) -> dict:
        path = self.campaign_dir(campaign_id) / "winners.json"
        if not self._exists(path):
            return {}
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
            d = self.results / "matrix" / matrix_id
            self._matrix_dirs[matrix_id] = d
        manifest = dict(manifest)
        manifest["updated_at"] = utc_now_iso()
        self._put_json(d / "manifest.json", manifest)

    def get_matrix_paths(self, matrix_id: str) -> dict:
        return self._get_json(self.matrix_dir(matrix_id) / "paths.json")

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

    # --- Work queue (local: no-ops / NotImplemented for claim) ---

    def enqueue_cell(self, spec: CellSpec) -> None:
        return None

    def claim_cell(
        self,
        *,
        worker_id: str,
        lease_s: int = 300,
        filters: dict | None = None,
    ) -> CellSpec | None:
        return None

    def heartbeat_claim(self, claim_id: str) -> None:
        return None

    def release_claim(self, claim_id: str) -> None:
        return None
