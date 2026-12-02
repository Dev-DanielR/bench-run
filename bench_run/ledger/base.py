"""Ledger Protocol and shared type aliases."""

from __future__ import annotations

from typing import Any, Protocol, TypedDict


class CellSpec(TypedDict, total=False):
    cell_id: str
    claim_id: str
    config_stem: str
    config_toml: str
    params: dict[str, Any]
    fingerprint: str
    code_ref: str
    inputs_fp: str
    tags: list[str]
    handoff_artifacts: dict[str, dict[str, str]]
    parent: dict[str, Any]
    lease_s: int
    config_data: dict[str, Any]
    name: str


class CellHandle(TypedDict, total=False):
    cell_id: str
    dir: str
    status: str


class CellRecord(TypedDict, total=False):
    cell_id: str
    status: str
    fingerprint: str
    config_stem: str
    params: dict[str, Any]
    parent: dict[str, Any]
    claim_id: str | None
    lease_expires_at: str | None
    error: str | None
    created_at: str
    updated_at: str
    finished_at: str | None
    package_present: bool


class CellPackage(TypedDict, total=False):
    metadata: dict[str, Any]
    metrics: dict[str, Any]
    config_toml: str
    log: str
    artifacts: list[dict[str, Any]]


class Ledger(Protocol):
    def create_cell(self, spec: CellSpec) -> CellHandle: ...

    def put_output(self, cell_id: str, relative_path: str, data: bytes) -> None: ...

    def complete_cell(self, cell_id: str, package: CellPackage | None = None) -> None: ...

    def fail_cell(self, cell_id: str, error: str, package: CellPackage | None = None) -> None: ...

    def cancel_cell(self, cell_id: str, reason: str = "") -> None: ...

    def get_cell(self, cell_id: str) -> CellRecord: ...

    def find_completed_cells(
        self,
        fingerprint: str,
        *,
        limit: int,
    ) -> list[str]: ...

    def get_manifest(self, layer_id: str) -> dict: ...

    def put_manifest(self, layer_id: str, manifest: dict) -> None: ...

    def get_layer_metadata(self, layer_id: str) -> dict: ...

    def put_layer_metadata(self, layer_id: str, metadata: dict) -> None: ...

    def get_ablation_stats(self, ablation_id: str) -> dict: ...

    def put_ablation_stats(self, ablation_id: str, stats: dict) -> None: ...

    def get_ablation_compare(self, ablation_id: str) -> dict: ...

    def put_ablation_compare(self, ablation_id: str, compare: dict) -> None: ...

    def put_ablation_figure(self, ablation_id: str, name: str, png: bytes) -> None: ...

    def wait_ablation_terminal(self, ablation_id: str, *, timeout_s: float | None = None) -> dict: ...

    def put_campaign_manifest(self, campaign_id: str, manifest: dict) -> None: ...

    def get_winners(self, campaign_id: str) -> dict: ...

    def put_winners(self, campaign_id: str, winners: dict) -> None: ...

    def put_campaign_figure(self, campaign_id: str, name: str, png: bytes) -> None: ...

    def put_handoff(self, campaign_id: str, handoff: dict) -> None: ...

    def get_handoff(self, campaign_id: str) -> dict: ...

    def put_handoff_artifact(
        self,
        campaign_id: str,
        phase_id: str | int,
        stem: str,
        data: bytes,
        *,
        filename: str,
    ) -> str: ...

    def get_matrix_manifest(self, matrix_id: str) -> dict: ...

    def put_matrix_manifest(self, matrix_id: str, manifest: dict) -> None: ...

    def get_matrix_paths(self, matrix_id: str) -> dict: ...

    def put_matrix_paths(self, matrix_id: str, paths: dict) -> None: ...

    def get_matrix_stats(self, matrix_id: str) -> dict: ...

    def put_matrix_stats(self, matrix_id: str, stats: dict) -> None: ...

    def get_matrix_compare(self, matrix_id: str) -> dict: ...

    def put_matrix_compare(self, matrix_id: str, compare: dict) -> None: ...

    def put_matrix_figure(self, matrix_id: str, name: str, png: bytes) -> None: ...

    def put_matrix_handoff_artifact(
        self,
        matrix_id: str,
        node_id: str | int,
        stem: str,
        data: bytes,
        *,
        filename: str,
    ) -> str: ...

    def enqueue_cell(self, spec: CellSpec) -> None: ...

    def claim_cell(
        self,
        *,
        worker_id: str,
        lease_s: int = 300,
        filters: dict | None = None,
    ) -> CellSpec | None: ...

    def heartbeat_claim(self, claim_id: str) -> None: ...

    def release_claim(self, claim_id: str) -> None: ...
