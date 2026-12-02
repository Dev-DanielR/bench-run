# Package layout

Python package name: `bench_run`.

```
bench_run/
  __init__.py          # exports: CellRun, AblationRun, CampaignRun, MatrixRun, main, PreflightCancel, resolve_*_config_path
  main.py              # argv parse → resolve configs → execution runners
  config.py            # TOML load, path resolve, classify experiment vs execution
  fingerprint.py       # canonical payload + sha256
  archive.py           # fingerprint index GC + keep/pin CLI
  reuse.py             # archive policy, plan_run (+ private _plan_cells)
  http_retry.py        # coordinator HTTP retries / backoff
  handoff.py           # campaign/matrix handoff_outputs helpers
  fs.py                # stamps, path helpers, json_bytes (sealed IO via Persistence)
  layers/
    __init__.py        # re-exports CellRun, AblationRun, CampaignRun, MatrixRun, PreflightCancel
    cell.py            # CellRun: lifecycle, preflight, pins, owned repeats/retries
    ablation.py        # AblationRun: cells → CellRun.execute; stats/compare/figures
    campaign.py        # CampaignRun: phases, select_winner, handoff
    matrix.py          # MatrixRun: cartesian phase paths, prefix DAG, handoff
  reporting/
    __init__.py
    stats.py           # build_stats
    compare.py         # build_compare
    figures.py         # FigureOptions; render_ablation_figures / render_campaign_summary → PNG/SVG bytes
    ablation.py        # build_ablation_reports / build_compare_and_figures
    matrix.py          # build_matrix_reports (path-level)
  execution/
    __init__.py
    local.py           # local drive + resume
    worker.py          # claim loop + worker role entry
    server/            # coordinator only
      __init__.py
      coordinator.py   # serve + optional ablation/campaign/matrix drive
      app.py           # Starlette app
      claims.py        # Cell work queue / leases
      aggregate.py     # cell terminal/status; calls reporting
      store.py         # coordinator persistent store
  persistence/
    __init__.py
    base.py            # Persistence Protocol (agnostic bytes)
    local.py           # LocalFsPersistence
  ledger/
    __init__.py
    base.py            # Ledger Protocol (orchestration + record layout)
    local.py           # LocalFsLedger (wraps Persistence)
    coordinator.py     # CoordinatorLedger HTTP client (httpx)
  collector/
    __init__.py
    base.py            # Collector Protocol + Scope/events
    local.py           # LocalCollector (gather + seal)
    worker.py          # WorkerCollector (gather + send)
  mcp/                 # optional extra: project-scoped MCP server
    __init__.py
    __main__.py        # python -m bench_run.mcp --bind HOST:PORT
    server.py          # MCPServer tools + Streamable HTTP
    settings.py        # workspace / entry / coord URL
    jobs.py            # background subprocess supervisor
    drive.py           # argv builder + result discovery
    inspect.py         # list/read results
    compare_runs.py    # cross-run stats delta
    coord_client.py    # thin coordinator HTTP client
  skills/              # python -m bench_run.skills install|list-src
    __init__.py
    __main__.py
    install.py         # copy bundled skills into host .grok/skills
  data/skills/         # bundled agent skills (MCP guide + improve loop)
```

Bundled skills live only under [`bench_run/data/skills/`](../bench_run/data/skills/README.md).

| Module | Responsibility |
|---|---|
| `layers/cell.py` | CellRun lifecycle, preflight, pins, owned repeats/retries |
| `layers/ablation.py` | Cell orchestration via `CellRun.execute`; delegates reports to `reporting/` |
| `layers/campaign.py` | Phase loop, winner selection, handoff merge |
| `layers/matrix.py` | Cartesian paths over phase vectors; prefix DAG reuse |
| `main.py` | CLI entry: argv + config resolve + dispatch |
| `execution/local.py` | Local cell/ablation/campaign/matrix drive and resume |
| `execution/worker.py` | Worker claim/heartbeat/push loop |
| `execution/server/` | Coordinator HTTP store + in-process driver |
| `fs.py` | Stamp dirs, cell path helpers, `json_bytes` (legacy Path writers unused by runtime) |
| `reporting/` | stats, compare, figures |
| `config.py` | Load/validate TOML; resolve config paths |
| `fingerprint.py` | Canonical JSON fingerprint + sha256 (+ `code_ref`) |
| `persistence/` | Agnostic byte store (swappable) |
| `ledger/` | Orchestration + durable record layout on Persistence |
| `collector/` | Telemetry gather; local seal / worker send |
| `mcp/` | Optional MCP control plane (jobs, inspect, coord client); see [mcp.md](mcp.md) |

| `ledger.base` | Ledger protocol |
| `ledger.local` | Local filesystem ledger |
| `ledger.coordinator` | HTTP client ledger for workers |
| `execution.server.app` | Starlette + uvicorn ASGI app |
| `execution.server.claims` | Claim queue and leases |
| `execution.server.aggregate` | Cell status; triggers reporting |
| `execution.server.store` | Coordinator persistent store |

Project workspace layout (data + configs) remains the on-disk tree in [Layout](layout.md); it is not necessarily inside the import package.

## Public exports

```python
from bench_run import (
    CellRun,
    AblationRun,
    CampaignRun,
    main,
    PreflightCancel,
    resolve_config_path,
    resolve_ablation_config_path,
    resolve_campaign_config_path,
)
```

Advanced (optional, documented for programmatic DI):

```python
from bench_run.ledger import LocalFsLedger, CoordinatorLedger
```

## Dependencies

| Dep | Extra | Use |
|---|---|---|
| Python 3.11+ | (core) | `tomllib`, typing |
| `tomli-w` | (core) | Writing config snapshots |
| `alive-progress` | (core) | Optional TTY progress bars |
| `matplotlib` | `figures` | Ablation figures (Agg); missing → `ImportError` with install hint |
| `httpx` | `coord` | `CoordinatorLedger` HTTP client |
| `starlette` | `coord` | Coordinator HTTP app |
| `uvicorn` | `coord` | ASGI server; **workers=1** (in-process ablation/campaign/matrix driver) |
| `python-multipart` | `coord` | Coordinator package upload |

No YAML library. TOML read via stdlib `tomllib`; write via `tomli-w`.

Install from git (PyPI pending):

```bash
pip install "bench-run[figures,coord] @ git+https://github.com/Dev-DanielR/bench-run.git"
```

### pyproject deps sketch

```toml
[project]
requires-python = ">=3.11"
dependencies = ["tomli-w", "alive-progress"]

[project.optional-dependencies]
figures = ["matplotlib"]
coord = ["httpx", "starlette", "uvicorn", "python-multipart"]
dev = ["pytest", "matplotlib", "httpx", "starlette", "uvicorn", "python-multipart"]
```

## Entry

No console script in v1. Projects ship `my_bench.py` that calls `main(runner)`.

Coordinator serve uses uvicorn with a single worker so the in-process ablation/campaign/matrix driver shares memory with the HTTP app.
