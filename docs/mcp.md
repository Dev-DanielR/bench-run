# MCP server

Project-scoped **Model Context Protocol** control plane for one bench-run workspace. A long-lived process listens on **Streamable HTTP**, spawns the project’s `run.py` (or configured entry) as **background jobs**, inspects `results/`, compares runs, and optionally talks to a **coordinator** over HTTP.

One MCP process ↔ one project root. Several local runs and workers can be managed at once via job handles.

## Install

```bash
pip install -e ".[mcp]"
# coordinator tools also need:
pip install -e ".[mcp,coord]"
```

## Launch

From the project workspace (or with `BENCH_RUN_ROOT` set):

```bash
python -m bench_run.mcp --bind 127.0.0.1:8877
```

Endpoint (SDK default path): `http://127.0.0.1:8877/mcp`.

Default port is **8877** so it does not clash with `examples/07_distributed` coordinator `lab.toml` (`127.0.0.1:8765`).

| Flag / env | Role |
|---|---|
| `--bind HOST:PORT` | Listen address (default `127.0.0.1:8877`) |
| `--root` / `BENCH_RUN_ROOT` | Workspace (`configs/`, `results/`) |
| `--entry` / `BENCH_RUN_MCP_ENTRY` | Project script (default `{root}/run.py`) |
| `BENCH_RUN_MCP_PYTHON` | Interpreter for subprocesses (default `sys.executable`) |
| `--token` / `BENCH_RUN_MCP_TOKEN` | Bearer token; **required** when `--bind` is non-loopback; when set, Streamable HTTP requires `Authorization: Bearer …` |
| `--coord-url` / `BENCH_RUN_COORD_URL` | Coordinator base URL for `coord_*` tools |
| `--coord-token-env` / `BENCH_RUN_COORD_TOKEN_ENV` | Env **name** whose value is the coordinator bearer |
| `--max-jobs` / `BENCH_RUN_MCP_MAX_JOBS` | Cap concurrent subprocesses (default `8`) |
| `BENCH_RUN_HTTP_RETRIES` / `BENCH_RUN_HTTP_BACKOFF` | Coordinator HTTP client retries (default `3`) and base backoff seconds (default `0.5`) |

Default bind is localhost. Binding a non-loopback host (`0.0.0.0`, LAN IP, …) **requires** a bearer token or the process exits `1`; a warning is printed because the control plane is network-reachable. All tool paths are jailed under `--root`; the entry script must live under that root.

## Path jail

`resolve_under_root(root, user_path)` (also used by inspect, jobs, and `validate_mutation`):

- Relative paths join `root`, then `Path.resolve()` (symlinks followed).
- Absolute paths must stay inside `root` after resolve.
- Escape (`..`, symlink to outside, absolute outside) → `ValueError` / tool error.
- `validate_mutation` adds an allow-list on top of the jail (`configs/**`, `project/**`, `run.py`, `results/_agent/**` by default).

## Tools

### Jobs (local / roles via entry subprocess)

| Tool | Notes |
|---|---|
| `workspace_info` | Root, entry path, coord URL, `token_required` |
| `start_run` | Background local `--config` / `--resume`; optional `code_ref` / `inputs_fp` / `reuse` / `tags` / `timeout_s` |
| `start_worker` | `--role worker`; **`until_done` defaults true**; optional `timeout_s` |
| `start_coordinator` | `--role coordinator` (+ optional experiment); **`until_done` defaults true**; optional `timeout_s` |
| `start_distributed` | Worker first, then coordinator; returns `{worker, coordinator}`; `timeout_s` or per-role overrides |
| `plan_run` | Dry-run plan: cells/DAG with archive hit/miss/`inbound_unknown`, plus argv; optional `reuse` / `inputs_fp` / `code_ref` / `tags` |
| `git_status` | Porcelain + HEAD for mutation contract |
| `validate_mutation` | Path jail + allow-list (+ optional compile/pytest); **no writes** |
| `list_jobs` / `get_job` / `cancel_job` | Handles, tails, `result_dir`, **`ok` / `outcome`** |
| `wait_job` | Block until exit/cancel or wait `timeout_s`; optional `kill_on_timeout` → status `timed_out` |
| `jobs_health` | Running / timed_out / partial summary (also `GET /health` on the MCP HTTP port) |
| `archive_gc` / `archive_keep` | Fingerprint index retention (keep-last-N + pins) |

`no_progress` defaults to **true** in MCP tools (cleaner logs for agents).

Job public dicts include `ok` (bool) and `outcome` (string). Worker exit **0** (idle) or **4** (coordinator unreachable after work) map to `ok=true`. See [CLI exit codes](cli.md#exit-codes).

Job journals and process logs live under `results/_mcp/jobs/` (operator bookkeeping, like `_index` / `_coordinator`).

### Inspect / compare

| Tool | Notes |
|---|---|
| `list_configs` / `list_results` | Config stems; result stamp ids; flags for `_index` / `_coordinator` |
| `get_result` / `get_stats` / `get_compare` / `get_log` | Sealed artifacts |
| `read_artifact` | Size-capped file read; jailed under workspace |
| `compare_results` | Cross-run metric deltas from `stats.json` (or `compare.json`) |

### Coordinator (thin HTTP)

Requires `BENCH_RUN_COORD_URL` and the `coord` extra:

| Tool | Maps to |
|---|---|
| `coord_health` | `GET /health` |
| `coord_submit` | `POST /v1/ablations\|campaigns\|matrices` |
| `coord_resume` | `POST /v1/resume` |
| `coord_get_manifest` | layer manifest GET |
| `coord_get_cell` | `GET /v1/cells/{id}` |

The MCP does **not** replace the coordinator ledger server; it is a client and a local job supervisor.

## Agent cookbook

### Local ablation + compare (example 02)

1. `list_configs`
2. `start_run(config="factor_a.toml")` → `job_id`
3. `wait_job(job_id)` → expect `ok=true`, `outcome=complete`, `result_dir` set
4. Optional second run + `compare_results(a=…, b=…)`

### Halt then resume (example 06)

1. `start_run(config="halt.toml")` → `wait_job` → `ok=false`, `outcome=failed`
2. `start_run(resume=<result_dir>)` → `wait_job` → `ok=true`, `outcome=complete`

### Distributed (example 07)

MCP listens on **8877**; the lab coordinator stays on **8765**.

1. `start_distributed(execution_config="lab.toml", config="factor_a.toml")`
2. `wait_job(coordinator.job_id)` → `ok=true`
3. `wait_job(worker.job_id)` → `ok=true` with `outcome=worker_idle` (exit 0) or `worker_coord_gone` (exit 4)

Repeat for `phased.toml` / `grid.toml`. Prefer `start_distributed` over manual ordering so the worker is up before the coordinator can finish via fingerprint reuse.

## Example workspace

Hands-on walkthrough: [`examples/08_mcp`](../examples/08_mcp/README.md) (thin cell + launch / `start_run` / `wait_job` / inspect). Improve-loop cookbook: [`examples/09_improve_loop`](../examples/09_improve_loop/README.md).

```bash
python -m bench_run.mcp --bind 127.0.0.1:8877 --root examples/08_mcp
```

Point the MCP host at `http://127.0.0.1:8877/mcp`. Richer cookbooks above reuse `02_ablation`, `06_halt_resume`, and `07_distributed` as `--root`.

## Agent skills

| Skill | Role |
|---|---|
| `bench-run-mcp-guide` | Best practices for this MCP |
| `bench-run-improve-loop` | Benchmark improvement loop (freeze contract, commit / fix / rollback) |

Install into your host with `python -m bench_run.skills install --user` (or `--project .`). Details: [skills.md](skills.md), [`bench_run/data/skills/`](../bench_run/data/skills/README.md).

## Layout note

See [Layout](layout.md) for `results/_index` (local fingerprint index) and `results/_coordinator` (default coordinator store). `results/_mcp/` is MCP job journals only; `results/_agent/` holds improvement-loop Markdown ledgers when using the loop skill.
