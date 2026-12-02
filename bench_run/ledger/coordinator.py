"""HTTP client Ledger for workers talking to the coordinator."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from bench_run.fs import (
    allocate_stamp_dir,
    cell_results_parent,
    find_cell_result_dir,
    json_bytes,
    utc_now_iso,
)
from bench_run.config import bench_run_dir, toml_bytes, workspace_root
from bench_run.ledger.base import CellHandle, CellPackage, CellRecord, CellSpec
from bench_run.persistence.local import LocalFsPersistence


class CoordinatorLedger:
    """Buffers local working-copy IO; terminal methods upload multipart packages."""

    distributed = False  # client side — AblationRun should not treat as server store

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        local_root: Path | None = None,
        timeout_s: float = 60.0,
        collector: Any | None = None,
        persistence: LocalFsPersistence | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.root = Path(local_root) if local_root else bench_run_dir()
        self.results = self.root / "results"
        self.persistence = persistence or LocalFsPersistence(self.root)
        self.collector = collector
        from bench_run.http_retry import RetryingClient

        self._client = RetryingClient(
            httpx.Client(base_url=self.base_url, timeout=timeout_s)
        )
        self._cell_dirs: dict[str, Path] = {}
        self._buffers: dict[str, dict[str, Any]] = {}
        self._ablation_dirs: dict[str, Path] = {}
        self._campaign_dirs: dict[str, Path] = {}

    def _key(self, path: Path | str) -> str:
        return self.persistence.key_for(path)

    def _put_json(self, path: Path | str, data: Any) -> None:
        self.persistence.put(self._key(path), json_bytes(data))

    def _get_json(self, path: Path | str) -> Any:
        return json.loads(self.persistence.get(self._key(path)).decode("utf-8"))

    def _exists(self, path: Path | str) -> bool:
        try:
            return self.persistence.exists(self._key(path))
        except ValueError:
            return False

    def _put_bytes(self, path: Path | str, data: bytes) -> None:
        self.persistence.put(self._key(path), data)

    def close(self) -> None:
        self._client.close()

    def _headers(self) -> dict[str, str]:
        if self.token:
            return {"Authorization": f"Bearer {self.token}"}
        return {}

    def _rel(self, path: Path) -> str:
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

    def cell_dir(self, cell_id: str) -> Path:
        if cell_id in self._cell_dirs:
            return self._cell_dirs[cell_id]
        d = find_cell_result_dir(self.results, cell_id)
        if d is not None:
            self._cell_dirs[cell_id] = d
            return d
        raise KeyError(f"unknown cell_id: {cell_id}")

    def allocate_cell_dir(self, stem: str) -> tuple[str, Path]:
        rid, path = allocate_stamp_dir(cell_results_parent(self.results), stem)
        self._cell_dirs[rid] = path
        self._buffers[rid] = {"outputs": {}}
        return rid, path

    def _buf(self, cell_id: str) -> dict[str, Any]:
        return self._buffers.setdefault(cell_id, {"outputs": {}})

    def create_cell(self, spec: CellSpec) -> CellHandle:
        stem = spec.get("name") or spec.get("config_stem") or "cell"
        cell_id = spec.get("cell_id")
        if cell_id:
            path = cell_results_parent(self.results) / cell_id
            path.mkdir(parents=True, exist_ok=True)
            self._cell_dirs[cell_id] = path
        else:
            cell_id, path = self.allocate_cell_dir(str(stem))
        self._buf(cell_id)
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
            "paths": {"dir": self._rel(path), "config": "config.toml", "log": "log.txt"},
            "fingerprint": spec.get("fingerprint"),
            "pins": {},
            "parent": spec.get("parent"),
        }
        self._put_json(path / "metadata.json", meta)
        if spec.get("config_data") is not None:
            self._put_bytes(path / "config.toml", toml_bytes(spec["config_data"]))
        elif spec.get("config_toml"):
            self._put_bytes(path / "config.toml", spec["config_toml"].encode("utf-8"))
        self._put_bytes(path / "log.txt", b"")
        self._put_json(path / "metrics.json", {"cell": {}, "items": {}})
        return {"cell_id": cell_id, "dir": str(path), "status": "running"}

    def put_output(self, cell_id: str, relative_path: str, data: bytes) -> None:
        self._buf(cell_id)["outputs"][relative_path] = data
        try:
            out = self.cell_dir(cell_id) / relative_path
            self._put_bytes(out, data)
        except Exception:
            pass

    def _build_package(self, cell_id: str, status: str, *, error: str | None = None) -> CellPackage:
        buf = self._buf(cell_id)
        path = self.cell_dir(cell_id)
        try:
            meta = self._get_json(path / "metadata.json")
        except Exception:
            meta = {}
        pins = dict(meta.get("pins") or {})
        outputs = dict(buf.get("outputs") or {})
        base = self._key(path).rstrip("/") + "/"
        for key in self.persistence.list(self._key(path / "output")):
            if not key.startswith(base):
                continue
            rel = key[len(base) :]
            if rel and rel not in outputs:
                try:
                    outputs[rel] = self.persistence.get(key)
                except KeyError:
                    pass
        config_toml = ""
        if self._exists(path / "config.toml"):
            config_toml = self.persistence.get(self._key(path / "config.toml")).decode("utf-8")

        from bench_run.collector.base import Scope

        scope = Scope(layer="cell", id=cell_id, dir=path)
        log_text = ""
        metrics: dict[str, Any] = {"cell": {}, "items": {}}
        if self.collector is not None:
            lt = self.collector.log_text(scope)
            if lt:
                log_text = lt
            ms = self.collector.metrics_snapshot(scope)
            if ms is not None:
                metrics = ms
        if not log_text and self._exists(path / "log.txt"):
            log_text = self.persistence.get(self._key(path / "log.txt")).decode("utf-8")
        if metrics == {"cell": {}, "items": {}}:
            try:
                metrics = self._get_json(path / "metrics.json")
            except Exception:
                pass

        artifacts = [
            {"relative_path": rel, "data": data} for rel, data in outputs.items()
        ]
        return {
            "metadata": {
                "status": status,
                "fingerprint": meta.get("fingerprint"),
                "error": error,
                "pins": pins,
            },
            "metrics": metrics,
            "config_toml": config_toml,
            "log": log_text,
            "artifacts": artifacts,
        }

    def _put_package(self, cell_id: str, package: CellPackage) -> None:
        files = []
        data = {
            "metadata": json.dumps(package.get("metadata") or {}),
            "metrics": json.dumps(package.get("metrics") or {}),
            "config_toml": package.get("config_toml") or "",
            "log": package.get("log") or "",
        }
        # httpx multipart: use files for artifacts + data fields
        multipart: list[tuple[str, Any]] = [
            ("metadata", (None, data["metadata"], "application/json")),
            ("metrics", (None, data["metrics"], "application/json")),
            ("config_toml", (None, data["config_toml"], "text/plain")),
            ("log", (None, data["log"], "text/plain")),
        ]
        for art in package.get("artifacts") or []:
            rel = art["relative_path"]
            raw = art["data"]
            multipart.append(
                ("artifact", (rel, raw, "application/octet-stream"))
            )
        r = self._client.put(
            f"/v1/cells/{cell_id}/package",
            files=multipart,
            headers=self._headers(),
        )
        if r.status_code >= 400:
            raise RuntimeError(f"package upload failed: {r.status_code} {r.text}")

    def complete_cell(self, cell_id: str, package: CellPackage | None = None) -> None:
        pkg = package or self._build_package(cell_id, "complete")
        meta = dict(pkg.get("metadata") or {})
        meta["status"] = "complete"
        pkg = dict(pkg)
        pkg["metadata"] = meta
        self._put_package(cell_id, pkg)
        try:
            path = self.cell_dir(cell_id)
            m = self._get_json(path / "metadata.json")
            m["status"] = "complete"
            m["finished_at"] = utc_now_iso()
            m["updated_at"] = m["finished_at"]
            self._put_json(path / "metadata.json", m)
        except Exception:
            pass

    def fail_cell(self, cell_id: str, error: str, package: CellPackage | None = None) -> None:
        pkg = package or self._build_package(cell_id, "failed", error=error)
        meta = dict(pkg.get("metadata") or {})
        meta["status"] = "failed"
        meta["error"] = error
        pkg = dict(pkg)
        pkg["metadata"] = meta
        self._put_package(cell_id, pkg)

    def cancel_cell(self, cell_id: str, reason: str = "") -> None:
        r = self._client.post(
            f"/v1/cells/{cell_id}/cancel",
            json={"reason": reason},
            headers=self._headers(),
        )
        if r.status_code >= 400:
            # fallback package
            pkg = self._build_package(cell_id, "cancelled", error=reason)
            try:
                self._put_package(cell_id, pkg)
            except Exception:
                pass

    def get_cell(self, cell_id: str) -> CellRecord:
        r = self._client.get(f"/v1/cells/{cell_id}", headers=self._headers())
        r.raise_for_status()
        return r.json()

    def find_completed_cells(
        self,
        fingerprint: str,
        *,
        limit: int,
    ) -> list[str]:
        r = self._client.get(
            f"/v1/fingerprints/{fingerprint}/cells",
            params={"limit": limit},
            headers=self._headers(),
        )
        r.raise_for_status()
        return list(r.json().get("cell_ids") or [])

    def get_manifest(self, layer_id: str) -> dict:
        r = self._client.get(f"/v1/ablations/{layer_id}/manifest", headers=self._headers())
        if r.status_code == 404:
            r = self._client.get(
                f"/v1/campaigns/{layer_id}/manifest", headers=self._headers()
            )
        if r.status_code == 404:
            r = self._client.get(
                f"/v1/matrices/{layer_id}/manifest", headers=self._headers()
            )
        r.raise_for_status()
        return r.json()

    def get_matrix_manifest(self, matrix_id: str) -> dict:
        r = self._client.get(
            f"/v1/matrices/{matrix_id}/manifest", headers=self._headers()
        )
        r.raise_for_status()
        return r.json()

    def put_manifest(self, layer_id: str, manifest: dict) -> None:
        raise NotImplementedError("workers do not put manifests")

    def get_layer_metadata(self, layer_id: str) -> dict:
        raise NotImplementedError("workers do not read layer metadata via ledger")

    def put_layer_metadata(self, layer_id: str, metadata: dict) -> None:
        raise NotImplementedError

    def get_ablation_stats(self, ablation_id: str) -> dict:
        r = self._client.get(
            f"/v1/ablations/{ablation_id}/stats", headers=self._headers()
        )
        r.raise_for_status()
        return r.json()

    def put_ablation_stats(self, ablation_id: str, stats: dict) -> None:
        raise NotImplementedError

    def get_ablation_compare(self, ablation_id: str) -> dict:
        r = self._client.get(
            f"/v1/ablations/{ablation_id}/compare", headers=self._headers()
        )
        r.raise_for_status()
        return r.json()

    def put_ablation_compare(self, ablation_id: str, compare: dict) -> None:
        raise NotImplementedError

    def put_ablation_figure(self, ablation_id: str, name: str, png: bytes) -> None:
        raise NotImplementedError

    def wait_ablation_terminal(self, ablation_id: str, *, timeout_s: float | None = None) -> dict:
        import time

        deadline = None if timeout_s is None else time.time() + timeout_s
        while True:
            manifest = self.get_manifest(ablation_id)
            cells = manifest.get("cells") or []
            if cells and all(
                c.get("status") in ("ok", "failed", "cancelled", "partial") for c in cells
            ):
                return manifest
            if deadline is not None and time.time() >= deadline:
                return manifest
            time.sleep(1.0)

    def put_campaign_manifest(self, campaign_id: str, manifest: dict) -> None:
        raise NotImplementedError

    def get_winners(self, campaign_id: str) -> dict:
        r = self._client.get(
            f"/v1/campaigns/{campaign_id}/winners", headers=self._headers()
        )
        r.raise_for_status()
        return r.json()

    def put_winners(self, campaign_id: str, winners: dict) -> None:
        raise NotImplementedError

    def put_campaign_figure(self, campaign_id: str, name: str, png: bytes) -> None:
        raise NotImplementedError

    def put_handoff(self, campaign_id: str, handoff: dict) -> None:
        raise NotImplementedError

    def get_handoff(self, campaign_id: str) -> dict:
        r = self._client.get(
            f"/v1/campaigns/{campaign_id}/handoff", headers=self._headers()
        )
        r.raise_for_status()
        return r.json()

    def put_handoff_artifact(
        self,
        campaign_id: str,
        phase_id: str | int,
        stem: str,
        data: bytes,
        *,
        filename: str,
    ) -> str:
        raise NotImplementedError

    def put_matrix_manifest(self, matrix_id: str, manifest: dict) -> None:
        raise NotImplementedError

    def get_matrix_paths(self, matrix_id: str) -> dict:
        r = self._client.get(
            f"/v1/matrices/{matrix_id}/paths", headers=self._headers()
        )
        r.raise_for_status()
        return r.json()

    def put_matrix_paths(self, matrix_id: str, paths: dict) -> None:
        raise NotImplementedError

    def get_matrix_stats(self, matrix_id: str) -> dict:
        r = self._client.get(
            f"/v1/matrices/{matrix_id}/stats", headers=self._headers()
        )
        r.raise_for_status()
        return r.json()

    def put_matrix_stats(self, matrix_id: str, stats: dict) -> None:
        raise NotImplementedError

    def get_matrix_compare(self, matrix_id: str) -> dict:
        raise NotImplementedError

    def put_matrix_compare(self, matrix_id: str, compare: dict) -> None:
        raise NotImplementedError

    def put_matrix_figure(self, matrix_id: str, name: str, png: bytes) -> None:
        raise NotImplementedError

    def put_matrix_handoff_artifact(
        self,
        matrix_id: str,
        node_id: str | int,
        stem: str,
        data: bytes,
        *,
        filename: str,
    ) -> str:
        raise NotImplementedError

    def enqueue_cell(self, spec: CellSpec) -> None:
        raise NotImplementedError("workers do not enqueue")

    def claim_cell(
        self,
        *,
        worker_id: str,
        lease_s: int = 300,
        filters: dict | None = None,
    ) -> CellSpec | None:
        body: dict[str, Any] = {"worker_id": worker_id, "lease_s": lease_s}
        if filters:
            body["filters"] = filters
        r = self._client.post("/v1/claims", json=body, headers=self._headers())
        if r.status_code == 204:
            return None
        r.raise_for_status()
        return r.json()

    def heartbeat_claim(self, claim_id: str) -> None:
        r = self._client.post(
            f"/v1/claims/{claim_id}/heartbeat", headers=self._headers()
        )
        if r.status_code == 410:
            raise RuntimeError("claim gone")
        r.raise_for_status()

    def release_claim(self, claim_id: str) -> None:
        self._client.delete(f"/v1/claims/{claim_id}", headers=self._headers())

    def fetch_artifact_bytes(self, rel_path: str) -> bytes:
        r = self._client.get(f"/v1/artifacts/{rel_path}", headers=self._headers())
        r.raise_for_status()
        return r.content

    def download_artifact(self, rel_path: str, dest: Path) -> Path:
        data = self.fetch_artifact_bytes(rel_path)
        self._put_bytes(dest, data)
        return dest
