# Layout and artifacts

```
{workspace}/                                  # persistence root: BENCH_RUN_ROOT, or cwd/.bench-run, or cwd
  configs/
    {cell,ablation,campaign,matrix}/            # experiment definition (VCS-owned)
    execution/                                # coordinator + worker (optional)
  results/{cell,ablation,campaign,matrix}/<stamp>_<stem>/
  results/_index/fingerprints/                # local only: fingerprint → cell_ids
  results/_coordinator/                       # distributed only: default coordinator.data_dir
  results/_mcp/jobs/                          # optional: MCP job journals / subprocess logs
  results/_agent/                             # optional: improve-loop Markdown ledgers
  run.py                                      # typical sidecar entry (optional)
  data/<dataset>/{raw,artifacts}/             # persistent; from [data].root
  benchmarks/                                 # fixtures: inputs, questions, expected answers, …
```

Durable bytes go through **Persistence** under this root (see [persistence.md](persistence.md)). Point git worktrees at one shared `BENCH_RUN_ROOT` for cross-branch reuse. Setup freeze stays in VCS.

Experiment TOMLs describe **what** to run. Execution TOMLs describe **where/how** work is scheduled. Execution configs are read only when `--role` is set (see [CLI](cli.md)).

**Formats:** config is always TOML. Structured artifacts are JSON. Logs are plain text.

## `results/_index` vs `results/_coordinator`

These are Ledger bookkeeping dirs under `results/`, not experiment stamps. A workspace may have one, both, or neither depending on how you run.

| Path | When it appears | Role |
|---|---|---|
| `results/_index/fingerprints/<key>/cells.json` | **Local** ledger, after at least one cell **completes** with a fingerprint | Maps fingerprint → completed `cell_id`s for reuse. Written on complete; the ledger can also rebuild the map by scanning `results/cell/*/metadata.json`. |
| `results/_coordinator/` | **Distributed** only (`--role coordinator`), default `[coordinator].data_dir` | Server store: `cells/`, `ablations/`, `campaigns/`, `matrices/`, `fingerprints/`, `queue/`. Override with `coordinator.data_dir` in the execution TOML. |
| `results/_mcp/jobs/` | **MCP server** only (`python -m bench_run.mcp`) | Job journals + stdout/stderr logs for background entry subprocesses. Not part of the Ledger. |
| `results/_agent/` | **Improve-loop skill** only | Markdown ledgers (`benchmark_status.md`, `failure_feedback.md`). Not part of the Ledger. |

Local ablations/campaigns/matrices keep layer dirs under `results/{ablation,campaign,matrix}/` and cell attempts under `results/cell/`. Distributed runs keep the same layer kinds under `_coordinator/` instead; workers may still leave transient local cell dirs.

**`_index` / `_coordinator` / `_mcp` / `_agent` are not required for a valid experiment result.** Example: a local failure-modes ablation that only cancels, fails, or **reuses** an earlier complete may leave no new `_index` write; a workspace that never ran `--role coordinator` has no `_coordinator`. Seeing only `results/ablation/` + `results/cell/` is normal.

## Shared core

Every `results/{cell,ablation,campaign,matrix}/<stamp>_<stem>/` dir:

| File | Format | Role |
|---|---|---|
| `config.toml` | TOML | Snapshot of the config that launched this dir |
| `metadata.json` | JSON | id, status, timestamps, paths, config stem, optional `code_ref` |
| `log.txt` | text | UTC log stream |

## Layer-specific artifacts

| Layer | Extra artifacts |
|---|---|
| **Cell** (`layer: "cell"`) | `metrics.json`, `output/`, optional `handoff/` (materialized pins for this attempt) |
| **Ablation** | `manifest.json`, `stats.json`, `compare.json`, `figures/` |
| **Campaign** | `manifest.json`, `winners.json`, `handoff.json`, `handoff/<phase_id>/` (copied pin files) |
| **Matrix** | `manifest.json` (nodes), `paths.json`, `handoff/<node_id>/`, path-level `stats.json` / `compare.json` / `figures/` |

`manifest.json` is the execution ledger at ablation, campaign, and matrix levels. A CellRun has no manifest; `metrics.json` and `metadata.json` cover that role.

## Result directory naming

Pattern: `<stamp>_<stem>` where `stamp = UTC strftime %Y%m%d_%H%M%S` and `stem` is `--name` or config `name` or config filename stem. If the directory exists, append `_2`, `_3`, … before create.

Coordinator server store layout under `data_dir` (default `results/_coordinator/`): see [Ledger — Server store on-disk layout](ledger.md#server-store-on-disk-layout). Summary above under [`results/_index` vs `results/_coordinator`](#results_index-vs-results_coordinator).

## Workspace root

Resolved in order:

1. `BENCH_RUN_ROOT` if set  
2. else `cwd/.bench-run` when that path is a directory (recommended app sidecar)  
3. else process `cwd`

`configs/` and `results/` live **directly** under that workspace (no nested `bench_run/` data directory). If both a flat `configs/` in `cwd` and `cwd/.bench-run/` exist, the sidecar wins.

Exact JSON shapes, status enums, and figure filenames: [Artifacts](artifacts.md).

## metrics.json vs stats.json vs compare.json

| File | Layer | Role |
|---|---|---|
| `metrics.json` | Cell | One cell attempt’s values (`run` scalars + optional `items`), written by the runner |
| `stats.json` | Ablation | Per-cell aggregates (mean±std of cell-level scalars across repeats) |
| `compare.json` | Ablation | Cross-cell comparison derived from `stats.json` |

Flow: each CellRun writes `metrics.json` → ablation aggregates into `stats.json` → builds `compare.json` → writes figures. Locally the in-process driver does this under `results/`. In distributed mode workers push cell packages; the **coordinator** driver aggregates ablation stats/compare/figures. `AblationRun.compare()` rebuilds compare and figures from existing stats (local ledger).

- `add_metric` → `run`; `add_item_metric` / `add_item_metrics` → `items`
- Winner selection and charts read **cell-level** (`metrics.run`) numeric scalars (mean±std across repeats)
- Fingerprints: [Lifecycle — Fingerprint](lifecycle.md#fingerprint)
