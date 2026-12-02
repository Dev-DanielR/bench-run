"""Thin HTTP client for the bench-run coordinator API."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bench_run.mcp.settings import McpSettings


def _httpx():
    try:
        import httpx
    except ImportError as exc:
        from bench_run.extras import COORD_EXTRA_HINT

        raise ImportError(COORD_EXTRA_HINT) from exc
    return httpx


class CoordClient:
    def __init__(self, settings: McpSettings) -> None:
        if not settings.coord_url:
            raise ValueError(
                "coordinator URL not set (pass coord_url or BENCH_RUN_COORD_URL)"
            )
        self.settings = settings
        self.base = settings.coord_url.rstrip("/")

    def _client(self):
        from bench_run.http_retry import RetryingClient

        httpx = _httpx()
        raw = httpx.Client(
            base_url=self.base,
            headers=self.settings.coord_headers(),
            timeout=60.0,
        )
        return RetryingClient(raw)

    def health(self) -> dict[str, Any]:
        with self._client() as c:
            r = c.get("/health")
            r.raise_for_status()
            return r.json()

    def submit(
        self,
        layer: str,
        *,
        config_path: str | None = None,
        config_toml: str | None = None,
        name: str | None = None,
        cell_ids: list[str] | None = None,
        phase_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        layer = layer.lower().strip()
        routes = {
            "ablation": "/v1/ablations",
            "campaign": "/v1/campaigns",
            "matrix": "/v1/matrices",
        }
        if layer not in routes:
            raise ValueError("layer must be ablation, campaign, or matrix")
        body: dict[str, Any] = {}
        if config_toml:
            body["config_toml"] = config_toml
        elif config_path:
            p = Path(config_path)
            if not p.is_absolute():
                p = self.settings.root / p
            body["config_path"] = str(p)
        else:
            raise ValueError("config_path or config_toml required")
        if name:
            body["name"] = name
        if cell_ids:
            body["cell_ids"] = cell_ids
        if phase_ids:
            body["phase_ids"] = phase_ids
        with self._client() as c:
            r = c.post(routes[layer], json=body)
            r.raise_for_status()
            return r.json()

    def resume(
        self,
        *,
        results_dir: str | None = None,
        layer_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if results_dir:
            body["results_dir"] = results_dir
        if layer_id:
            body["layer_id"] = layer_id
        if not body:
            raise ValueError("results_dir or layer_id required")
        with self._client() as c:
            r = c.post("/v1/resume", json=body)
            r.raise_for_status()
            return r.json() if r.content else {"ok": True}

    def get_manifest(self, layer: str, layer_id: str) -> dict[str, Any]:
        layer = layer.lower().strip()
        routes = {
            "ablation": f"/v1/ablations/{layer_id}/manifest",
            "campaign": f"/v1/campaigns/{layer_id}/manifest",
            "matrix": f"/v1/matrices/{layer_id}/manifest",
        }
        if layer not in routes:
            raise ValueError("layer must be ablation, campaign, or matrix")
        with self._client() as c:
            r = c.get(routes[layer])
            r.raise_for_status()
            return r.json()

    def get_cell(self, cell_id: str) -> dict[str, Any]:
        with self._client() as c:
            r = c.get(f"/v1/cells/{cell_id}")
            r.raise_for_status()
            return r.json()

    def get_ablation_stats(self, ablation_id: str) -> dict[str, Any]:
        with self._client() as c:
            r = c.get(f"/v1/ablations/{ablation_id}/stats")
            r.raise_for_status()
            return r.json()

    def get_ablation_compare(self, ablation_id: str) -> dict[str, Any]:
        with self._client() as c:
            r = c.get(f"/v1/ablations/{ablation_id}/compare")
            r.raise_for_status()
            return r.json()
