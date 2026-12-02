# Distributed execution

Optional **shared ledger** with the **coordinator as the only distributed driver** of `AblationRun` / `CampaignRun` / `MatrixRun`. Workers claim and execute individual `CellRun`s, then push packages. Experiment configs stay under `configs/{cell,ablation,campaign,matrix}/`. Coordinator and worker settings share one TOML under `configs/execution/`.

Protocol, claims, REST: [Ledger](ledger.md). Injection overview: [Concepts](concepts.md#ledger--collector--persistence).

## Config — `configs/execution/`

```toml
[coordinator]
name = "lab_cluster"
bind = "127.0.0.1:8443"        # non-loopback bind requires auth bearer
# data_dir = "results/_coordinator"  # server store root (default)
# auth = { token_env = "BENCH_RUN_TOKEN" }

[worker]
url = "http://coordinator.example:8443"
# auth = { token_env = "BENCH_RUN_TOKEN" }

[worker.claim]
# poll_s = 2.0
# lease_s = 300
# heartbeat_fraction = 3          # heartbeat every lease_s / 3
# ablation_ids = []                 # if non-empty, only claim these
# campaign_ids = []
# matrix_ids = []
# config_stems = []
```

| Key | Default | Notes |
|---|---|---|
| `coordinator.bind` | required | `"host:port"`; uvicorn listens here; non-loopback **requires** a bearer |
| `coordinator.data_dir` | `results/_coordinator` | manifests, cell packages, claim db |
| `coordinator.auth.token_env` | unset | env var holding bearer; required when bind host is non-loopback |
| `worker.url` | required for worker | base URL, no trailing slash required (normalize strip) |
| `worker.claim.poll_s` | `2.0` | sleep after HTTP 204 empty claim |
| `worker.claim.lease_s` | `300` | requested lease seconds |
| `worker.claim.heartbeat_fraction` | `3` | interval = `lease_s / fraction` |
| filter lists | empty | empty = no filter; non-empty = claim only if parent ids / stem match |

## Process model

- **Coordinator:** one OS process; uvicorn with **1 worker** (in-process ablation/campaign/matrix driver shares the ledger store memory/FS). Starlette app mounts REST + starts driver tasks on submit. With `--until-done` (+ experiment config), the server exits when that experiment is terminal.
- **Worker:** one process per machine/GPU slot; single-threaded claim loop (heartbeat on a daemon thread or `asyncio` task). With `--until-done`, exits after `--idle-polls` empty claims, or when the coordinator goes away after work.
- **Local:** no server; `LocalFsLedger` + `LocalCollector` (+ Persistence). Layer `write_to_log` / `progress_line` / `progress_bar` / `add_metric` go through the Collector into `log.txt` / `metrics.json` (TTY bars via `alive-progress`).

## Contract

| Concern | Role |
|---|---|
| **Ledger** | Shared store for cells, manifests, fingerprints, claims |
| **Drive** | Coordinator runs ablation/campaign/matrix state machines (reuse, enqueue CellSpecs, winners/paths, handoff, halt policy, stats/compare/figures) |
| **Execute** | Workers claim one CellRun at a time; preflight + `runner` + push package |
| **Reuse / handoff** | Coordinator-only in distributed mode |
| **Sync** | Workers push cell packages on terminal CellRun status; pull `CellSpec` from claims |
| **Handoff files** | Coordinator copies pins into `campaign_dir/handoff/…`; workers download via paths in `CellSpec` before `runner` |

Without `--role`, orchestration stays on `LocalFsLedger`. The same `AblationRun` / `CampaignRun` / `MatrixRun` modules run in-process locally or inside the coordinator process; workers never call layer `execute`.

## Role state

```mermaid
stateDiagram-v2
    [*] --> local: omit --role
    [*] --> coordinator: --role coordinator
    [*] --> worker: --role worker

    state local {
        [*] --> drive
        drive --> runnerInline: each shortfall Run
        runnerInline --> drive: next shortfall / next phase
    }

    state coordinator {
        [*] --> serve
        serve --> serveDrive: optional EXP on argv / POST submit
        serveDrive --> serve: ablation/campaign/matrix terminal
    }

    state worker {
        [*] --> claimLoop
        claimLoop --> executeRun: CellSpec
        executeRun --> claimLoop: package pushed / cancel
    }
```

## Worker loop (normative)

1. `POST /v1/claims` with `{worker_id, lease_s, filters?}`.
2. On **204**: sleep `poll_s`; goto 1.
3. On **200** `CellSpec`: create working dir under `results/cell/<cell_id>/` (or temp under worker data); write `config.toml` from spec; materialize `handoff_artifacts` into `cell_dir/handoff/`.
4. Start heartbeat task (`lease_s / heartbeat_fraction`).
5. `CellRun.preflight()`; on cancel → `POST …/cancel`, stop heartbeat, `DELETE` claim, goto 1.
6. `runner(run)`; on success `complete()` → `PUT …/package`; on exception `fail()` → `PUT …/package`.
7. Stop heartbeat; `DELETE` claim (best-effort); goto 1.
8. On lease loss mid-run: stop runner if possible; **do not** count as complete; coordinator re-queues spec; worker exits attempt and loops.

`worker_id` default: `socket.gethostname() + ":" + str(os.getpid())`.

## Distributed campaign walkthrough

```mermaid
sequenceDiagram
    participant Op as Operator
    participant Coord as Coordinator
    participant Store as Ledger store
    participant W1 as Worker A
    participant W2 as Worker B

    Op->>Coord: role=coordinator config=lab.toml + phased.toml
    Coord->>Store: open campaign and phase-1 ablation
    Coord->>Store: reuse scan then enqueue shortfall CellSpecs

    par workers claim
        W1->>Store: POST /v1/claims
        Store-->>W1: CellSpec cell=on repeat=0
        W1->>W1: preflight + runner
        W1->>Store: PUT package complete
    and
        W2->>Store: POST /v1/claims
        Store-->>W2: CellSpec cell=off repeat=0
        W2->>W2: preflight + runner
        W2->>Store: PUT package complete
    end

    Store->>Coord: cell/ablation terminal events
    Coord->>Store: stats + compare + figures
    Coord->>Coord: select_winner then merge handoff
    Coord->>Store: put handoff.json then open phase-2 ablation
    Note over Coord,W2: workers keep claiming until campaign idle
```

See [Lifecycle](lifecycle.md) for cell/phase state machines and [Ledger](ledger.md) for claim leases and aggregation triggers.
