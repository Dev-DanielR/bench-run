# Ledger protocol and REST

One **Ledger** interface backs local and distributed modes. Ledger owns orchestration and record layout on **Persistence** (see [persistence.md](persistence.md)). Telemetry is **Collector** ([collector.md](collector.md)). See also [Concepts — Ledger injection](concepts.md#ledger--collector--persistence).

Coordinator HTTP stack: **Starlette** + **uvicorn**.

## Ownership

| Concern | Local | Distributed |
|---|---|---|
| Ablation / campaign state machine | In-process driver | **Coordinator** |
| CellRun preflight + `runner` | In-process | **Worker** |
| Cell package storage | `results/` | Coordinator store (worker keeps working copy) |
| Enqueue / shortfall / reuse | Driver | Coordinator |
| Ablation stats / compare / figures | Driver writes files | Coordinator finalizes when cells terminal |
| Claim | N/A (inline CellRuns) | One **CellRun** (one repeat) per claim |

```mermaid
sequenceDiagram
    participant Driver
    participant Ledger
    participant Worker
    participant Runner

    Driver->>Ledger: find_completed_cells / enqueue_cell
    alt LocalFsLedger
        Driver->>Runner: inline CellRun
        Runner->>Ledger: put_output / complete_cell
    else Coordinator store + workers
        Worker->>Ledger: claim_cell
        Ledger-->>Worker: CellSpec
        Worker->>Runner: runner(run)
        Worker->>Ledger: complete_cell(package)
    end
    Driver->>Ledger: put_manifest / put_ablation_stats
```

## Auth

- Bearer token from env: execution config `auth.token_env` (e.g. `BENCH_RUN_TOKEN`). Client and server read `os.environ[token_env]`.
- Request header: `Authorization: Bearer <token>`.
- If auth is configured on the server and the header is missing or wrong → **401** with error JSON.
- If auth is unset on the server → open (no check).
- Same rule for all `/v1/*` routes; `/health` stays unauthenticated.

## Error JSON

All non-2xx API errors (except empty **204**):

```json
{ "error": "code", "message": "…" }
```

| `error` | Typical use |
|---|---|
| `unauthorized` | 401 missing/wrong Bearer |
| `not_found` | 404 unknown id |
| `conflict` | 409 conflicting terminal status / lease |
| `validation_error` | 400 bad body / multipart |
| `gone` | 410 claim expired |

## CellSpec (claim payload)

```json
{
  "cell_id": "20250101_120000_baseline",
  "claim_id": "…",
  "config_stem": "baseline",
  "config_toml": "…",
  "params": { },
  "fingerprint": "sha256:…",
  "handoff_artifacts": {
    "model": {
      "path": "handoff/1/model",
      "sha256": "…"
    }
  },
  "parent": {
    "layer": "ablation",
    "id": "20250101_110000_factor_a",
    "cell_id": "on",
    "repeat_index": 2
  },
  "lease_s": 300
}
```

| Field | Notes |
|---|---|
| `handoff_artifacts` | Map stem → `{ "path", "sha256" }`. `path` is relative to the campaign result dir on the coordinator, or an absolute/URL path the worker can fetch. Empty object when none. |
| `lease_s` | Seconds; default **300** if omitted at enqueue. |

Experiment identity travels in the claim; workers do not need an experiment `--config` on argv.

Worker download: before `runner`, fetch each artifact into `run_dir/handoff/<stem>` (preserve source extension when writing the local file if the stem path has none — use Content-Type / source filename). Expose `run.handoff_artifacts` as a map stem → **local filesystem path**.

## Schemas

### CellPackage

Logical contents for `complete_cell` / `fail_cell` / `PUT …/package`:

```json
{
  "metadata": {
    "status": "complete",
    "fingerprint": "sha256:…",
    "error": null,
    "pins": { "model": "output/model.pt" }
  },
  "metrics": {
    "run": { "accuracy": 0.8 },
    "items": { }
  },
  "config_toml": "…",
  "log": "…",
  "artifacts": [
    { "relative_path": "output/model.pt", "content_type": "application/octet-stream" }
  ]
}
```

| Field | Required on PUT | Notes |
|---|---|---|
| `metadata` | yes | Must include terminal `status`: `complete` \| `failed` \| `cancelled`. Optional `error` string on fail. Optional `pins` stem → relative_path from `pin_artifact`. |
| `metrics` | for `complete` | May be `{}` on fail/cancel. |
| `config_toml` | recommended | Snapshot text. |
| `log` | recommended | Full or tail log text. |
| `artifacts` | optional | Binary parts keyed by `relative_path`. |

### CellRecord

Returned by `get_cell` / `GET /v1/cells/{cell_id}`:

```json
{
  "cell_id": "20250101_120000_baseline",
  "status": "complete",
  "fingerprint": "sha256:…",
  "config_stem": "baseline",
  "params": { },
  "parent": {
    "layer": "ablation",
    "id": "20250101_110000_factor_a",
    "cell_id": "on",
    "repeat_index": 2
  },
  "claim_id": null,
  "lease_expires_at": null,
  "error": null,
  "created_at": "2025-01-01T12:00:00Z",
  "updated_at": "2025-01-01T12:05:00Z",
  "finished_at": "2025-01-01T12:05:00Z",
  "package_present": true
}
```

### CellHandle

Returned by `create_cell` (local or server):

```json
{
  "cell_id": "20250101_120000_baseline",
  "dir": "results/cell/20250101_120000_baseline",
  "status": "running"
}
```

`dir` is the working result directory (local absolute or coordinator-store relative path).

## Multipart package — `PUT /v1/cells/{cell_id}/package`

- **Content-Type:** `multipart/form-data`
- Terminal status is taken from the `metadata` JSON part’s `status` field (`complete` \| `failed` \| `cancelled`).

| Part name | Content-Type | Body |
|---|---|---|
| `metadata` | `application/json` | CellPackage `metadata` object (JSON) |
| `metrics` | `application/json` | metrics object (JSON); may be `{}` |
| `config_toml` | `text/plain` | config snapshot text |
| `log` | `text/plain` | log text |
| `artifact` | file octet-stream | **Repeatable.** Each part’s `Content-Disposition` **filename** = artifact `relative_path` (e.g. `output/model.pt`). |

Example disposition for an artifact part:

```http
Content-Disposition: form-data; name="artifact"; filename="output/model.pt"
Content-Type: application/octet-stream
```

Missing optional parts: treat as empty. Unknown part names → **400** `validation_error`.

### Idempotent PUT rules

| Current store status | Incoming `metadata.status` | Result |
|---|---|---|
| same terminal (`complete`/`failed`/`cancelled`) | same terminal | **200** no-op (body may echo current `CellRecord`) |
| terminal A | terminal B ≠ A | **409** `conflict` |
| `running` / leased / queued unpackaged | any terminal | accept; store package; update cell aggregates |
| unknown `cell_id` | any | **404** |

## Cancel — `POST /v1/cells/{cell_id}/cancel`

Body:

```json
{ "reason": "…" }
```

Marks the CellRun `cancelled` (preflight or explicit). Updates cell/phase cancel dominance per [Lifecycle](lifecycle.md). Idempotent if already `cancelled` → **200**. Conflicting other terminal → **409**.

## POST ablations / campaigns

### `POST /v1/ablations`

```json
{
  "config_toml": "…",
  "name": "optional_override",
  "cell_ids": ["on", "off"],
  "resume_dir": null
}
```

Or path reference instead of inline TOML:

```json
{
  "config_path": "configs/ablation/factor_a.toml",
  "name": null,
  "cell_ids": null,
  "resume_dir": null
}
```

| Field | Notes |
|---|---|
| `config_toml` \| `config_path` | Exactly one required (unless `resume_dir` alone resumes an existing ablation). |
| `name` | Optional stamp stem override. |
| `cell_ids` | Optional filter; `null`/omit = all cells. |
| `resume_dir` | Optional existing ablation result dir (store-relative or absolute under data dir). |

Response **201**: `{ "ablation_id": "20250101_110000_factor_a" }`.

### `POST /v1/campaigns`

```json
{
  "config_toml": "…",
  "name": null,
  "phase_ids": [1, 2],
  "resume_dir": null
}
```

Or `config_path` instead of `config_toml`. `phase_ids` filters phases; omit = all.

Response **201**: `{ "campaign_id": "20250101_100000_phased" }`.

### `POST /v1/resume`

```json
{
  "results_dir": "results/campaign/20250101_100000_phased"
}
```

Or `{ "layer_id": "20250101_100000_phased" }` when the id is unique in the store.

Reopens ablation or campaign driver from manifest shortfall / remaining phases. Response **200**: `{ "layer": "campaign"|"ablation", "id": "…" }`. Already terminal `complete`/`cancelled` → **200** no-op. Unknown → **404**.

## Claim filters

`POST /v1/claims` body:

```json
{
  "worker_id": "host-a",
  "lease_s": 300,
  "filters": {
    "ablation_ids": ["20250101_110000_factor_a"],
    "campaign_ids": [],
    "matrix_ids": [],
    "config_stems": [],
    "fingerprint_prefixes": ["sha256:abcd"],
    "tags": ["gpu"]
  }
}
```

| Field | Notes |
|---|---|
| `worker_id` | Required. |
| `lease_s` | Optional; default **300**. Overrides spec default for this claim. |
| `filters` | Optional. All present filter keys are AND. Empty lists mean no restriction on that key. Omit `filters` → any queued CellRun. |
| `filters.tags` | Worker must satisfy `set(filter_tags) ⊆ set(spec.tags)`. Specs get tags from cell/ablation config; workers set `[worker].tags` (or `claim.tags`). |

**204** when queue empty (no body). Worker sleeps `claim.poll_s` (execution `[worker.claim] poll_s`, default **2.0** seconds) then polls again.

## Lease and heartbeat

- Claim unit = **one CellRun** (one shortfall repeat).
- Default `lease_s` = **300**.
- Heartbeat interval on worker: every `lease_s / 3`.
- `POST /v1/claims/{claim_id}/heartbeat` extends the lease to **now + lease_s** (the claim’s lease duration).
- Coordinator lease-expiry scan interval: default **10** seconds (config `[coordinator].lease_scan_s`).
- Expired claim → CellSpec re-queued; unpackaged cells do not count as complete; clear `claim_id` / `lease_expires_at`.
- `DELETE /v1/claims/{claim_id}` releases without completing (re-queue if still non-terminal).

```mermaid
stateDiagram-v2
    [*] --> queued: enqueue_cell
    queued --> leased: POST /v1/claims
    leased --> leased: heartbeat
    leased --> queued: lease expired
    leased --> complete: PUT package (complete)
    leased --> failed: PUT package (fail)
    leased --> cancelled: POST cancel / preflight
    complete --> [*]
    failed --> [*]
    cancelled --> [*]
```

## Aggregation trigger

On each terminal Cell package (or cancel) for `(ablation_id, cell_id)`:

1. Update manifest ids/status (`completed_cell_ids` / `failed_cell_ids` / cancel). See [Lifecycle — shortfall](lifecycle.md#ablation-algorithm-driver).
2. If cell `len(completed_cell_ids) >= repeats`, recompute that cell’s stats slice.
3. If all cells terminal, build full `stats.json`, `compare.json`, figures; signal ablation terminal waiters; campaign driver may `select_winner` / handoff / open next phase.

### Driver wait (ablation terminal)

- **In-process** (LocalFsLedger or coordinator driver sharing the server store): `await` / wait on an `asyncio.Event` (or `threading.Event`) keyed by `ablation_id`. Store sets the event when the ablation becomes terminal.
- **Out-of-process** client: poll `GET …/manifest` every **1** s until all cells terminal, or use `wait_ablation_terminal` which blocks on the same event when the ledger is co-located.

```mermaid
sequenceDiagram
    participant Worker
    participant Store as Ledger store
    participant Agg as Aggregate
    participant Camp as Campaign driver

    Worker->>Store: PUT /v1/cells/{id}/package
    Store->>Store: update cell completed/failed/cancelled
    alt cell len(completed) ≥ repeats
        Store->>Agg: recompute cell stats slice
    end
    alt all cells terminal
        Agg->>Store: stats.json + compare.json + figures
        Agg->>Camp: ablation terminal
        Camp->>Camp: select_winner / handoff / next phase
    end
```

## Ledger protocol (Python)

```python
class Ledger(Protocol):
    # Cells
    def create_cell(self, spec: CellSpec) -> CellHandle: ...
    def put_output(self, cell_id: str, relative_path: str, data: bytes) -> None: ...
    def complete_cell(self, cell_id: str, package: CellPackage | None = None) -> None: ...
    def fail_cell(self, cell_id: str, error: str, package: CellPackage | None = None) -> None: ...
    def cancel_cell(self, cell_id: str, reason: str = "") -> None: ...
    def get_cell(self, cell_id: str) -> CellRecord: ...

    # Fingerprints / reuse
    def find_completed_cells(
        self, fingerprint: str, *, limit: int,
    ) -> list[str]: ...

    # Ablation / layer metadata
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

    # Campaign
    def put_campaign_manifest(self, campaign_id: str, manifest: dict) -> None: ...
    def get_winners(self, campaign_id: str) -> dict: ...
    def put_winners(self, campaign_id: str, winners: dict) -> None: ...
    def put_handoff(self, campaign_id: str, handoff: dict) -> None: ...
    def get_handoff(self, campaign_id: str) -> dict: ...
    def put_handoff_artifact(
        self, campaign_id: str, phase_id: str | int, stem: str, data: bytes, *, filename: str
    ) -> str: ...

    # Matrix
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
        self, matrix_id: str, node_id: str | int, stem: str, data: bytes, *, filename: str
    ) -> str: ...

    # Work queue (distributed)
    def enqueue_cell(self, spec: CellSpec) -> None: ...
    def claim_cell(
        self, *, worker_id: str, lease_s: int = 300, filters: dict | None = None
    ) -> CellSpec | None: ...
    def heartbeat_claim(self, claim_id: str) -> None: ...
    def release_claim(self, claim_id: str) -> None: ...
```

All Ledger content IO goes through Persistence. Reporting builds bytes; callers `put_*` only.

`LocalFsLedger`: Persistence under workspace root; `enqueue_cell` / `claim_cell` unused (driver runs inline). `wait_ablation_terminal` returns immediately after in-process drive updates.

`CoordinatorLedger` (worker client): local staging via Persistence; reads log/metrics from the injected `WorkerCollector` when building packages; `complete_cell` / `fail_cell` / `cancel_cell` upload multipart; implements `claim_cell` / heartbeats. Handoff download via GET handoff + artifact paths in `CellSpec`.

Coordinator **server store** implements the same protocol for the in-process driver hosted in the server.

## REST API (coordinator)

Base URL from `[worker].url`. Auth: `Authorization: Bearer <token>` when configured.

| Method | Path | Body / result |
|---|---|---|
| `GET` | `/health` | `{ "ok": true }` |
| `POST` | `/v1/ablations` | submit/drive ablation → `{ "ablation_id" }` |
| `GET` | `/v1/ablations/{ablation_id}/manifest` | manifest JSON |
| `GET` | `/v1/ablations/{ablation_id}/stats` | stats JSON |
| `GET` | `/v1/ablations/{ablation_id}/compare` | compare JSON |
| `POST` | `/v1/campaigns` | submit/drive campaign → `{ "campaign_id" }` |
| `GET` | `/v1/campaigns/{campaign_id}/manifest` | manifest JSON |
| `GET` | `/v1/campaigns/{campaign_id}/handoff` | handoff JSON |
| `GET` | `/v1/campaigns/{campaign_id}/winners` | winners JSON |
| `GET` | `/v1/campaigns/{campaign_id}/stats` | **N/A** → **404** |
| `POST` | `/v1/matrices` | submit/drive matrix → `{ "matrix_id" }` |
| `GET` | `/v1/matrices/{matrix_id}/manifest` | manifest JSON |
| `GET` | `/v1/matrices/{matrix_id}/paths` | paths JSON |
| `GET` | `/v1/matrices/{matrix_id}/stats` | stats JSON |
| `POST` | `/v1/resume` | `{ "results_dir" }` or `{ "layer_id" }` → `{ "layer", "id" }` |
| `GET` | `/v1/cells/{cell_id}` | `CellRecord` |
| `PUT` | `/v1/cells/{cell_id}/package` | multipart package; status from metadata |
| `POST` | `/v1/cells/{cell_id}/cancel` | `{ "reason": "…" }` |
| `GET` | `/v1/fingerprints/{fingerprint}/cells?limit=N` | `{ "cell_ids": [...] }` (`complete` only) |
| `POST` | `/v1/claims` | worker_id, lease_s, filters → `CellSpec` or **204** |
| `POST` | `/v1/claims/{claim_id}/heartbeat` | extend lease by `lease_s` from now |
| `DELETE` | `/v1/claims/{claim_id}` | release (re-queue if non-terminal) |
| `GET` | `/v1/artifacts/{path}` | download store file (handoff artifacts, figures); path relative to data dir |

### REST parity (local Ledger method → HTTP)

| Ledger method | HTTP |
|---|---|
| `get_manifest` (ablation) | `GET /v1/ablations/{id}/manifest` |
| `put_manifest` | internal store (driver on server) |
| `put_ablation_stats` / compare / figure | internal; readable via GET stats/compare/artifacts |
| `get_manifest` (campaign) | `GET /v1/campaigns/{id}/manifest` |
| `put_campaign_manifest` | internal |
| `get_handoff` / `put_handoff` | `GET /v1/campaigns/{id}/handoff` (PUT internal) |
| `put_winners` | internal; `GET /v1/campaigns/{id}/winners` |
| `wait_ablation_terminal` | poll manifest every 1s or in-process Event |
| `find_completed_cells` | `GET /v1/fingerprints/{fp}/cells` |
| `claim_cell` / heartbeat / release | `POST /v1/claims`, heartbeat, `DELETE` |
| `complete_cell` / `fail_cell` | `PUT /v1/cells/{id}/package` |
| `cancel_cell` | `POST /v1/cells/{id}/cancel` |
| matrix paths / stats | `GET /v1/matrices/{id}/paths` / `stats` |
| campaign stats | N/A |

## Server store on-disk layout

Coordinator data dir (`[coordinator].data_dir`, default under process cwd or configured path):

```
<data_dir>/
  cells/<cell_id>/
    metadata.json
    metrics.json
    config.toml
    log.txt
    output/                    # artifact relative_paths
  ablations/<ablation_id>/
    metadata.json
    config.toml
    manifest.json
    stats.json
    compare.json
    figures/*.png
  matrices/<matrix_id>/
    metadata.json
    config.toml
    manifest.json
    paths.json
    stats.json
    compare.json
    figures/*.png
    handoff/<node_id>/
  campaigns/<campaign_id>/
    metadata.json
    config.toml
    manifest.json
    winners.json
    handoff.json
    handoff/<phase_id>/<stem>  # pinned files; extension preserved from source
  fingerprints/<fingerprint_hex>/cells.json   # {fingerprint, cells:[{cell_id, result_rel, code_ref, inputs_fp, completed_at}]}
  queue/
    pending.jsonl              # or equivalent claim queue state
    leases.json                # claim_id → expiry, cell_id, worker_id
```

`handoff.json` artifact entries store paths **relative to the campaign dir** (e.g. `handoff/1/model.pt`). CellSpec `handoff_artifacts[].path` uses the same relative form (workers resolve via coordinator GET) or a full URL.
