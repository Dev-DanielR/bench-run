---
name: bench-run-mcp-guide
description: >
  Best practices for driving bench-run through its project-scoped MCP
  (Streamable HTTP): launch, wait_job, ok/outcome, local vs distributed.
  Use when the user runs /bench-run-mcp, asks how to call bench-run MCP tools,
  start_run, start_distributed, or inspect results via MCP.
---

# bench-run MCP guide

Agents measure and drive experiments **only through the MCP**, not by shelling `run.py` unless the user explicitly asks for CLI.

Canonical tool docs: repo `docs/mcp.md`. This skill is invocation policy.

## Launch

```bash
python -m bench_run.mcp --bind 127.0.0.1:8877 --root <workspace>
```

Endpoint: `http://127.0.0.1:8877/mcp`.

- Default MCP port is **8877**. Example `07_distributed` lab coordinator stays on **8765**.
- One MCP process ↔ one workspace root. Change example/project ⇒ restart MCP with a new `--root`.
- Confirm with `workspace_info` before driving jobs (`token_required` when `--token` / `BENCH_RUN_MCP_TOKEN` is set).
- Paths are jailed under `--root`. Entry script must live under that root.
- First-time setup walkthrough: repo `examples/08_mcp/README.md`.
- Before launching an iteration that changes knobs/`code_ref`: call `plan_run`.
- Mutation helpers: `validate_mutation`, `git_status` (no MCP write tools).

## Job UX

- `start_run` / `start_worker` / `start_coordinator` / `start_distributed` return a `job_id` (or a worker+coordinator pair) immediately.
- Prefer **`wait_job(job_id, timeout_s=…)`** over polling `get_job`.
- For wall-clock budgets: pass **`timeout_s`** on start (all start_* tools), or `wait_job(..., kill_on_timeout=True)` so status becomes **`timed_out`** instead of leaving a running orphan.
- Check stuck work with **`jobs_health`** (or HTTP `GET /health` on the MCP port).
- Read **`ok`** and **`outcome`**. Raw `exit_code` is secondary.
- Worker exit **0** (`worker_idle`) or **4** (`worker_coord_gone`) ⇒ `ok=true` when the coordinator finished successfully.
- `start_worker` / `start_coordinator` / `start_distributed`: `until_done` defaults **true**.

## Archive retention

- **`archive_gc(keep=N)`** / CLI `bench-run archive gc --keep N`: keep pins + newest N unpinned index entries per fingerprint (does not delete cell dirs).
- **`archive_keep(fingerprint, cell_id)`** pins an entry so GC skips it.
- Dry-run with `archive_gc(..., dry_run=True)` before aggressive trims.

## Local drive

1. `list_configs`
2. `start_run(config="…")` → `wait_job`
3. Expect `ok=true`, `outcome=complete`, `result_dir` when the layer succeeds
4. `get_stats` / `get_compare` / `compare_results` as needed

Resume: `start_run(resume="<results/…>")` then `wait_job`.

## Distributed drive

Use **`start_distributed(execution_config=…, config=…)`** (worker first, then coordinator). Wait on the coordinator job, then the worker. Do not start the coordinator alone before the worker for until-done demos.

## Inspect

`list_results`, `get_result`, `get_log`, `read_artifact` — paths jailed under the workspace. Job journals live under `results/_mcp/jobs/`.

## Out of scope

Improvement policy, git commits, northstar intake → skill `bench-run-improve-loop`.
