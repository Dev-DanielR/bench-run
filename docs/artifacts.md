# Artifact schemas

On-disk result JSON shapes (not a Python module). Sealed content is read/written only through **Persistence** via **Ledger** (`put_*` / `get_*`) or **Collector** (telemetry seal). `reporting/` builds stats/compare/figure bytes only — it does not touch the filesystem.

All structured artifacts are JSON. Timestamps are UTC ISO-8601 strings. Paths in JSON are relative to the result directory unless noted.

Result stamp format: `YYYYMMDD_HHMMSS_<stem>` (UTC). The stamp is the result directory basename and the `metadata.id` / `*_id` value.

## Status enums

Lifecycle detail and driver algorithms: [Lifecycle](lifecycle.md).

### Cell (`metadata.json` → `status`)

```mermaid
stateDiagram-v2
    [*] --> running: __enter__
    running --> complete: complete()
    running --> failed: fail() / exc
    running --> cancelled: preflight cancel
    complete --> [*]
    failed --> [*]
    cancelled --> [*]
```

| Status | Meaning |
|---|---|
| `running` | Context entered; body not finished |
| `complete` | `complete()` succeeded |
| `failed` | `fail()` or uncaught exception from runner |
| `cancelled` | Preflight cancelled before launch |

Terminal: `complete` | `failed` | `cancelled`.

### Ablation / campaign layer (`metadata.json` → `status`)

Layer-level status on ablation and campaign result dirs:

| Status | Meaning |
|---|---|
| `running` | Orchestration in progress |
| `complete` | Finished normally |
| `failed` | Halted on phase failure (campaign) or execute aborted externally (ablation) |
| `cancelled` | Halted on preflight cancel (campaign) |
| `stale` | Was `running` with no `updated_at` / `heartbeat` activity past an age threshold; set by `bench-run results gc --stale` (dirs kept) |

**Ablation:** always runs all cells. Status is `complete` when every cell is terminal (`ok` | `failed` | `cancelled` | `partial` only while in progress). Use `failed` only if execute aborted externally before all cells reached a terminal state. Use `cancelled` only if the ablation itself was cancelled before completion.

**Campaign:** status is `complete` if all phases finished without halt; `failed` if halted on phase failure (`continue_on_fail` false); `cancelled` if halted on preflight cancel.

### Ablation cell (`manifest.json` → `cells[].status`)

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> running: shortfall started
    pending --> ok: reuse fills repeats
    pending --> cancelled: preflight cancel
    running --> ok: completed ≥ repeats
    running --> partial: shortfall remains
    partial --> running: resume
    running --> failed: policy exhausted
    running --> cancelled: preflight cancel
    ok --> [*]
    failed --> [*]
    cancelled --> [*]
```

| Status | Meaning |
|---|---|
| `pending` | No repeats claimed or started |
| `running` | At least one shortfall Run in progress |
| `ok` | `repeats` completed Runs with matching fingerprint |
| `partial` | Some completed Runs, shortfall remains (or resume mid-cell) |
| `failed` | Runtime failures exhausted `max_failures` for this cell (completed count may be < repeats) |
| `cancelled` | Cell preflight cancelled; no launch |

### Campaign phase (`manifest.json` → `phases[].status`)

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> skipped: --phase-id filter
    pending --> running: start ablation
    running --> ok: ablation ok + winner
    running --> failed: ablation failed
    running --> cancelled: preflight cancel dominates
    ok --> [*]
    failed --> [*]
    cancelled --> [*]
    skipped --> [*]
```

| Status | Meaning |
|---|---|
| `pending` | Not started |
| `running` | Child ablation in progress |
| `ok` | Child ablation finished; winner selected (if required) |
| `failed` | Child ablation failed and `continue_on_fail` is false (or phase aborted) |
| `cancelled` | Preflight cancel on a cell blocked the phase |
| `skipped` | Not run (e.g. filtered out by `--phase-id`) |

## `heartbeat` / `progress.json` (running result dirs)

Empty `heartbeat` sidecar whose mtime is refreshed every `BENCH_RUN_HEARTBEAT_S` seconds (default 30) while a cell or layer is running (local or worker), and removed when it finishes. Optional `progress.json` from `CellRun.progress(step, total=…)` (and ablation/matrix layer mirrors, updated per repeat) holds `{step, total?, fraction?, rate?, eta_s?, updated_at, …}` for `bench-run results status`. Optional `liveness.json` records live `paused_s` (dual-clock: wall−mono freeze + monotonic SIGSTOP gaps). On finalize, `paused_s` / `active_s` / harness `wall_s` are copied into metadata and `metrics.cell` before sidecars are removed. Leftover `heartbeat` marks a run that died without finalizing. `metadata.env` records python/platform/`cpu_count` and thread-related env vars; apps may add keys via `run.set_env`.

## `metadata.json` (every result dir)

```json
{
  "id": "20250101_120000_baseline",
  "layer": "cell",
  "status": "complete",
  "config_stem": "baseline",
  "name": "baseline",
  "created_at": "2025-01-01T12:00:00Z",
  "updated_at": "2025-01-01T12:05:00Z",
  "finished_at": "2025-01-01T12:05:00Z",
  "bench_run_version": "0.3.7",
  "paths": {
    "dir": "results/cell/20250101_120000_baseline",
    "config": "config.toml",
    "log": "log.txt"
  },
  "fingerprint": "sha256:…",
  "params": {"seed": 0, "lr": 0.001},
  "fingerprint_keys": ["seed"],
  "pins": {
    "model": "output/model.pt"
  },
  "parent": {
    "layer": "ablation",
    "id": "20250101_110000_factor_a",
    "cell_id": "on",
    "repeat_index": 2
  }
}
```

`bench_run_version` is provenance only (not part of the fingerprint).

### CellRecord fields

| Field | Type | Notes |
|---|---|---|
| `id` | string | Stamp id: `YYYYMMDD_HHMMSS_<stem>` UTC |
| `layer` | string | `run` \| `ablation` \| `campaign` |
| `status` | string | Layer status enum (see above) |
| `config_stem` | string | Config basename without `.toml` |
| `name` | string | Display / logical name from config or ctor |
| `created_at` | string | UTC ISO-8601 |
| `updated_at` | string | UTC ISO-8601 |
| `finished_at` | string \| null | Set when terminal |
| `paths.dir` | string | Absolute or workspace-root-relative path used at creation |
| `paths.config` | string | Relative snapshot path (`config.toml`) |
| `paths.log` | string | Relative log path (`log.txt`) |
| `fingerprint` | string \| null | Cell layer only; `sha256:…` |
| `params` | object \| null | Cell layer: resolved params after overlays / handoff (also snapshotted in `config.toml`) |
| `fingerprint_keys` | array \| null | Cell layer: `[cell].fingerprint_keys` used for this attempt |
| `pins` | object \| null | Cell layer: map of stem → path relative to the cell dir |
| `parent` | object \| null | Optional; set when spawned by ablation/campaign |

### Pins (`metadata.pins`)

```json
"pins": {
  "model": "output/model.pt",
  "checkpoint": "output/ckpt.pt"
}
```

- Keys are artifact stems (from `pin_artifact` / `[cell].handoff_artifacts`).
- Values are paths relative to the cell result directory.
- Campaign handoff copies pinned stems from the winning cell into `handoff.json` / on-disk handoff artifacts.

Ablation and campaign `metadata.json` omit `fingerprint`, `pins`, and `parent` (use their manifests instead).

## Artifact pipeline

```mermaid
sequenceDiagram
    participant Run as CellRun
    participant Ablation
    participant Campaign

    Run->>Run: metrics.json (+ output/)
    Run-->>Ablation: completed_cell_ids
    Ablation->>Matrix: stats.json
    Ablation->>Matrix: compare.json
    Ablation->>Matrix: figures/*.png
    Ablation-->>Campaign: phase ablation terminal
    Campaign->>Campaign: winners.json + handoff.json
```

## `metrics.json` (Cell)

```json
{
  "cell": {
    "accuracy": 0.8,
    "n_ok": 1,
    "ablation": {}
  },
  "items": {
    "sample_1": { "correct": true }
  }
}
```

- `run`: top-level keys only for ablation stats (see stats v1 rule). Nested objects, lists, and strings are ignored by aggregation.
- `items`: optional map of item-id → object; not aggregated into ablation stats.

## Ablation `manifest.json`

```json
{
  "ablation_id": "20250101_110000_factor_a",
  "config_stem": "factor_a",
  "repeats": 5,
  "max_failures": 5,
  "baseline_cell": "on",
  "cells": [
    {
      "id": "on",
      "config_stem": "baseline",
      "fingerprint": "sha256:…",
      "status": "ok",
      "target_repeats": 5,
      "completed_cell_ids": [
        "20250101_120000_baseline",
        "20250101_120100_baseline"
      ],
      "failed_cell_ids": [],
      "cancelled_cell_ids": [],
      "reused_cell_ids": ["20241201_090000_baseline"]
    }
  ],
  "updated_at": "2025-01-01T13:00:00Z"
}
```

| Field | Notes |
|---|---|
| `completed_cell_ids` | Includes reused runs. Shortfall = `target_repeats - len(completed_cell_ids)` while status is not terminal-failure/cancelled |
| `failed_cell_ids` | Runs that ended `failed` |
| `cancelled_cell_ids` | Optional array of run ids cancelled by preflight; cancels also appear in cell `status` |
| `max_failures` | From `[ablation].max_failures` (default = `repeats`) |

## `stats.json` (Ablation)

Per-cell aggregates of **top-level** keys in each completed run's `metrics.cell` (same shape as historical `metrics.run` scalars):

```json
{
  "cells": {
    "on": {
      "n": 5,
      "accuracy": {
        "n": 5,
        "n_missing": 0,
        "mean": 0.81,
        "std": 0.02,
        "sem": 0.009,
        "min": 0.78,
        "max": 0.84,
        "median": 0.81,
        "q25": 0.79,
        "q75": 0.83,
        "ci95": { "lo": 0.79, "hi": 0.83 },
        "ci99": { "lo": 0.79, "hi": 0.83 }
      }
    }
  }
}
```

### Stats rules

1. **Numeric** (`int`/`float`, not bool): finite values enter `mean`/`std`/`sem`/`min`/`max`/`median`/`q25`/`q75` and normal `ci95`/`ci99` (`mean ± z·sem` when `n≥2`). Optional bootstrap CIs when `[stats] bootstrap > 0`.
2. **Categorical** (`bool`/`str`): `mode` + `counts` (no mean).
3. **Structured** (`{ "kind": "confusion"|"roc"|… }`): stored as `kind` + `values` list (not mean’d). See reporting kinds in `docs/config.md`.
4. `null` / absent / non-finite → `n_missing`. Cell-level `n` = completed runs.
5. Declared sentinels in reporting `[stats] missing_values = { key = -1 }` (or CLI `--missing KEY=VALUE`) count as missing at stats time without rewriting sealed `metrics.json`.
6. Each metric entry includes `reached_fraction = n / (n + n_missing)` when the denominator is positive. When `n_missing > 0`, the metric (and compare rows) carry `censored: true`.
7. `std` is sample SD (`ddof=1`); `n<2` → `std` / `sem` / CI are `null` (not `0.0`).
8. `[stats] exclude` / CLI `--exclude` omit identifier-like keys; `[stats] metrics` (when set) keeps only listed keys.

## `compare.json` (Ablation)

Derived from `stats.json` for ablation views:

```json
{
  "baseline_cell": "on",
  "metrics": ["accuracy", "n_ok"],
  "cells": {
    "on": {
      "accuracy": { "mean": 0.81, "std": 0.02, "delta": 0.0 },
      "n_ok": { "mean": 1.0, "std": 0.0, "delta": 0.0 }
    },
    "off": {
      "accuracy": { "mean": 0.70, "std": 0.04, "delta": -0.11 },
      "n_ok": { "mean": 1.0, "std": 0.0, "delta": 0.0 }
    }
  }
}
```

- `baseline_cell`: `[ablation].baseline_cell` if set; otherwise the first cell id in config order.
- `delta`: `mean - baseline.mean` for that metric.

## Ablation / matrix figures

Directory: `figures/` under the ablation or matrix result dir.

Backend: **matplotlib Agg** (non-interactive). Requires the `figures` extra. `render_ablation_figures` raises `ImportError` without it; layers and `bench-run figures` degrade after writing tables (`figures_error` on ablation **and** matrix metadata).

Knobs come from sealed `reporting.toml` (`configs/reporting` + inline overrides). Rebuild with `bench-run stats|figures <dir>`.

| File | Rule |
|---|---|
| `{metric}.png` or `{metric}_{type}.png` | One file per configured type; single default bar keeps `{metric}.png` |
| Types | `bar` (mean ± configured error), `box`/`hist` (raw repeats), `line`/`scatter`, `pie`, `heatmap`, `confusion`, `roc` |
| Visual contract (bar) | Baseline dashed line; value±error, Δ, and `n` when enabled; `style=delta` colors by sign |
| Title | `{metric} vs {baseline}` when baseline set; else metric name |
| Defaults | `types=["bar"]`, `error="std"`, DPI 120, `formats=["png"]` |
| Metric order | reporting / `[*.figures].metrics` / `figure_metrics`; else built-in preference ∩ present keys |

Matrix path-level figures reuse the same renderer (`baseline_cell` in `compare.json` is the baseline path id).

## Campaign summary figure

Opt-in via `[campaign.figures] summary = true` (or `enabled = true`). Written next to `winners.json` under `figures/summary.png` (optional `.svg`).

| Axis | Content |
|---|---|
| X | Phase ids in `winners.json` order |
| Y | Winner metric `value` |
| Annotation | Winning `cell_id` |

Improve-loop (`results/_agent/*.md`) does **not** get a library-generated progress plot; each measured ablation still gets delta-aware bars.

## Campaign `manifest.json`

```json
{
  "campaign_id": "20250101_100000_phased",
  "config_stem": "phased",
  "phases": [
    {
      "id": 1,
      "name": "stage_a",
      "ablation_stem": "factor_a",
      "ablation_id": "20250101_110000_factor_a",
      "status": "ok",
      "winner_cell": "on",
      "winner_metric": "accuracy"
    }
  ],
  "updated_at": "2025-01-01T14:00:00Z"
}
```

## `winners.json` (Campaign)

```json
{
  "phases": {
    "1": {
      "cell_id": "on",
      "metric": "accuracy",
      "direction": "max",
      "value": 0.81,
      "ablation_id": "20250101_110000_factor_a"
    }
  }
}
```

## `handoff.json` (Campaign)

Cumulative pins applied into later phases:

```json
{
  "params": {
    "mode_a": "on"
  },
  "artifacts": {
    "model": "handoff/1/model.pt"
  },
  "by_phase": {
    "1": {
      "params": { "mode_a": "on" },
      "artifacts": { "model": "handoff/1/model.pt" }
    }
  }
}
```

### Handoff artifact paths

| Location | Shape |
|---|---|
| On campaign dir | `campaign_dir/handoff/<phase_id>/<stem>` (file bytes copied from winning run pins) |
| In `handoff.json` | Paths relative to the campaign dir (e.g. `handoff/1/model.pt`) |
| On worker / cell | Materialized under `cell_dir/handoff/` for the executing CellRun; exposed via `run.handoff_artifacts` as a stem → `Path` map |

See [Lifecycle — Handoff](lifecycle.md#handoff).
