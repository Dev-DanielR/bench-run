# Concepts

## Hierarchy

```mermaid
sequenceDiagram
    participant Camp as CampaignRun
    participant Ablation as AblationRun
    participant Cell as CellRun

    Camp->>Camp: phase N (+ cumulative handoff)
    Camp->>Ablation: execute phase ablation
    loop each cell
        Ablation->>Cell: CellRun.execute (owns repeats/retries)
        loop shortfall attempts
            Cell->>Cell: preflight → runner → metrics.json
        end
        Cell-->>Ablation: cell state (ok / failed / cancelled)
    end
    Ablation->>Ablation: stats / compare / figures
    Ablation-->>Camp: ablation terminal
    Camp->>Camp: select_winner + handoff → phase N+1
```

| Layer | Role |
|---|---|
| **CellRun** | Lifecycle, preflight, observability, and owned repeats/retries for one cell config |
| **AblationRun** | Independent cells under one study: compare, reuse, aggregate, charts |
| **CampaignRun** | Ordered phases (ablation vectors); winner metric; `handoff_keys` into the next phase |
| **MatrixRun** | Same phase vectors as campaign; full cartesian paths with per-path handoff and prefix DAG reuse |

**Campaign vs Matrix:** both take `[[….phases]]` referencing ablation configs as cell vectors. Campaign runs one greedy path (winner per phase). Matrix expands `∏ |cells|` paths; shared prefixes run once.

## Execution model

The library owns directories, lifecycle, fingerprint reuse, stats/compare/figures, and campaign hand-off. The caller owns the experiment body.

A **runner** is `runner(run) -> None` where `run` is a `CellRun` attempt. It writes metrics under `metrics.run` / `metrics.items` (via `add_metric` / `add_item_metric(s)`), writes outputs under `output/`, and raises on hard failure. Pass the runner into `execute` or `main`; the library does not register named entrypoints.

- Single `CellRun`: use as a context manager for one attempt, or `CellRun(...).execute(runner)` to own repeats/retries.
- **Local** `AblationRun.execute(runner)` / `CampaignRun.execute(runner)` / `MatrixRun.execute(runner)`: orchestration in-process; each cell calls `CellRun.execute`, which owns reuse, preflight, and shortfall attempts.
- **Distributed:** the **coordinator** drives `AblationRun` / `CampaignRun` / `MatrixRun` (same modules, shared ledger). `CellRun.enqueue_shortfall` enqueues attempt specs. **Workers** only claim and execute individual attempts — they do not run ablation/campaign/matrix `execute`. MatrixRun enqueues DAG waves (all ready nodes, wait, expand children).

## Ledger + Collector + Persistence

- **Ledger** — orchestration: claims, outputs, manifests, stats/compare/figures, winners/handoff, complete/fail packages.
- **Collector** — telemetry: log.txt, progress, metrics.json (see [collector.md](collector.md)).
- **Persistence** — agnostic byte store (see [persistence.md](persistence.md)).

`CellRun` helpers route accordingly (`add_metric` / `write_to_log` → Collector; `write_output` / `complete` → Ledger (via Persistence)). The runner never branches on role or network.

```mermaid
sequenceDiagram
    participant Driver as Ablation / Campaign driver
    participant Ledger
    participant Collector
    participant Worker
    participant Runner

    Note over Driver,Collector: Local: Ledger + LocalCollector + Persistence<br/>Distributed: worker Collector sends; coordinator seals via Persistence
    Driver->>Ledger: reuse / enqueue CellSpecs
    alt local
        Driver->>Runner: runner(run) inline
        Runner->>Collector: metrics / log
        Runner->>Ledger: output / complete
    else distributed
        Worker->>Ledger: claim_cell
        Ledger-->>Worker: CellSpec
        Worker->>Runner: runner(run)
        Runner->>Collector: add_metric / write_to_log
        Runner->>Ledger: write_output
        Worker->>Ledger: push package from Collector + outputs
    end
    Driver->>Ledger: stats / compare / handoff
```

`main(runner)` selects behavior by `--role`:

| Mode | Backend / process |
|---|---|
| omit `--role` | `LocalFsLedger`; in-process ablation/campaign/cell `execute` |
| `--role coordinator` | Serve ledger + **drive** submitted ablation/campaign orchestration (does not call `runner`) |
| `--role worker` | Claim-loop: pull `CellSpec`, build `CellRun`, preflight, `runner(run)`, push package |

Programmatic callers that skip `main` default to local FS; an explicit ledger can be passed when needed.

| Concern | Local (driver in-process) | Distributed |
|---|---|---|
| Ablation / campaign orchestration | Same process as `runner` | **Coordinator only** |
| CellRun body + preflight | In-process via `CellRun.execute` | **Worker** (local disks / GPUs) |
| Metrics / outputs / log | `LocalFsLedger` files | Worker buffers; push package on `complete` / `fail` / cancel |
| Fingerprint reuse / shortfall | `CellRun` local scan + loop | `CellRun.enqueue_shortfall` on coordinator; one work item per attempt |
| Ablation stats / compare / figures | Write under ablation dir | Coordinator finalizes when cells are terminal |

**Claim unit:** one **CellRun** attempt (one repeat). Cell/phase sequencing and handoff stay on the coordinator.

Details: [Artifacts](artifacts.md), [Lifecycle](lifecycle.md), [Ledger](ledger.md), [Package](package.md).

## Behavior

- **Fingerprint reuse.** Owned by `CellRun.fill_reuse`: completed attempts whose fingerprint matches fill repeats before new attempts.
- **Fail policy.** Owned by `CellRun` (`max_failures`, default = `repeats`), counted separately from completes. Runtime failures append `failed_cell_ids` and start another attempt while `failed < max_failures` and `completed < repeats`. Ablation always continues other cells. Campaign `continue_on_fail` applies to phase ablation failure only; it does not soften preflight cancels.
- **Inline configs.** Dict configs require `name=` or a section `name`; they serialize to `config.toml`.
- **Handoff.** Driver copies `handoff_keys` from the winning cell’s params and pinned artifact files into `handoff.json` + `handoff/<phase_id>/`. Later CellRuns receive paths via `CellSpec` / `run.handoff_artifacts`. Optional `winner_cell` / `force_cell` overrides metric-based selection.
- **Preflight.** Owned by `CellRun` on the machine that executes the attempt (local driver or worker): structural defaults plus optional hook/override. See [Lifecycle](lifecycle.md#preflight).
- **Figures.** Ablation/matrix charts run after stats/compare. The bare `render_ablation_figures` API fail-closes without the `figures` extra (`ImportError`). Layers and `bench-run figures` degrade: tables are written, status reaches `complete`, and `metadata.figures_error` / log lines record the skip.
