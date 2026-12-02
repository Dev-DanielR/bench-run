# Improve-loop hardening

Checklist for unattended or lightly supervised benchmark improvement loops (skill `bench-run-improve-loop`, cookbook `examples/09_improve_loop`).

## Before the first mutation

1. Freeze the structured contract in `results/_agent/benchmark_status.md` and get an explicit user confirm.
2. Set mutation allow-list (`.bench-run/mutation.toml` or `BENCH_RUN_MUTATION_ALLOW`); default is `configs/**`, `project/**`, `run.py`, `results/_agent/**`.
3. Confirm MCP `workspace_info` points at the intended root; bind is loopback or token is set ([Security](security.md)).
4. Record `base_sha` via `git_status` and ensure the tree matches the commit policy.

## Each iteration

1. Scope edits; call `validate_mutation` on every touched path (compile/tests as needed).
2. Call `plan_run` when knobs / `code_ref` / `inputs_fp` / `reuse` change; note hits, misses, `inbound_unknown`.
3. Drive via MCP only: `start_run` or `start_distributed` → `wait_job`. Prefer `wait_job(..., kill_on_timeout=True)` for wall-clock budgets, or pass `timeout_s` on start.
4. Judge with frozen metrics / ε / noise rules; commit only on improvement and only allowed paths.
5. On persistent regression: fix loop (max attempts) then git rollback to `base_sha`; confirm clean `git_status`.

## Archive and jobs

- Default `reuse=on`; pin important archive entries (`archive keep` / MCP `archive_keep`) before aggressive `archive gc`.
- Use `jobs_health` or `GET /health` if a job may be stuck; `cancel_job` for orphans.
- Do not store secrets in configs or fingerprints ([Security](security.md)).

## After the run

1. Summarize history and remaining ideas in `benchmark_status.md`.
2. Optionally `archive gc --keep N` (dry-run first) so the index stays bounded.
3. Clear or archive `failure_feedback.md` when no fix loop is active.
