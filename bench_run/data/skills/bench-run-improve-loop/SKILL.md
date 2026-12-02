---
name: bench-run-improve-loop
description: >
  Benchmark-driven improvement loop for bench-run: conversational intake,
  structured frozen contract, measure via MCP, mutate cells/configs/code,
  commit on improvement, fix loop (max 3) then git rollback on persistent
  regression. Use when the user runs /bench-run-improve, asks to improve
  metrics with ablations/campaigns/matrices, or wants an autonomous research loop.
---

# bench-run improve loop

Generic loop. Layer (cell / ablation / campaign / matrix) and northstar come from the user. **Measure only through the MCP** (see skill `bench-run-mcp-guide` and `docs/mcp.md`).

State files (Markdown): `results/_agent/benchmark_status.md`, `results/_agent/failure_feedback.md`. Schemas: [references/status-schema.md](references/status-schema.md). Freeze template: [references/intake-checklist.md](references/intake-checklist.md).

## Phase A — Intake → structured freeze

1. Conversationally gather workspace, benchmark target, metrics, northstar, baseline, budget, commit/rollback policy.
2. Write the **structured frozen contract** (exact headings/keys from the intake checklist) into `benchmark_status.md`.
3. Show the contract to the user and **wait for explicit confirm**.
4. Do **not** edit experiment code/config or create git commits until confirmed.
5. If goals change later: rewrite the contract and re-confirm (re-freeze).

## Phase B — Exploration

For each iteration while budget remains:

1. Record `base_sha` via MCP `git_status` (or `git rev-parse HEAD`) and ensure the tree matches commit policy.
2. State a single hypothesis; touch a scoped set of cells/configs/code with **agent file tools** (MCP has no write tools).
3. Call MCP `validate_mutation` on edited paths before measuring; fix allow-list / syntax errors first.
4. Call MCP `plan_run` before `start_run` when changing knobs/`code_ref`/`inputs_fp`; note hits/misses in history.
5. Drive the frozen benchmark via MCP (`start_run` or `start_distributed` → `wait_job`). Prefer `timeout_s` on start or `wait_job(..., kill_on_timeout=True)` for wall-clock budgets. Use `ok`/`outcome`; inspect stats/compare per frozen `aggregate` rule. See repo `docs/improve-loop.md` and `docs/security.md`.
6. Verdict against baseline/northstar using frozen metrics/ε/noise_rule.
7. **Improved** → `validate_mutation` again → commit allowed paths + update `benchmark_status.md` history; refresh baseline if policy says so; note next ideas.
8. **Regressed** → Phase C.
9. **Neutral/error** → record history; do not commit; decide next idea or stop.

Stop when iterations or wall-clock budget is exhausted; summarize history and remaining ideas.

## Phase C — Fix loop

1. Create/overwrite `failure_feedback.md` with intention, evidence, `base_sha`, `iteration_id`.
2. Up to `max_fix_attempts` (default 3): patch → MCP re-measure → update Attempts.
3. If an attempt **improves** per contract → commit, append history as improved, clear or archive `failure_feedback.md`, continue exploration.
4. If still degraded after max attempts → `git restore` / reset to `base_sha` (per rollback policy), record rollback in history, clear active failure file, continue or stop per budget.

Never leave a failed fix loop without either a successful commit or a completed rollback.

## Rules

- One hypothesis per exploration iteration.
- MCP for all benchmark runs, artifact reads, `plan_run`, and `validate_mutation` / `git_status`; agent tools for file edits; git for commit/rollback.
- Default mutation allow list: `configs/**`, `project/**`, `run.py`, `results/_agent/**` (override via `.bench-run/mutation.toml` or `BENCH_RUN_MUTATION_ALLOW`).
- On Phase C exhaustion: rollback to `base_sha`, then confirm `git_status` is clean vs that sha before continuing.
- Worker `ok` with exit 4 after a successful coordinator is success for distributed drives.
- Fingerprint archive: `reuse=on` (default) lifts on fingerprint match (`code_ref` + `inputs_fp` are part of the hash); `reuse=off` forces re-run. Note preview hits/misses in history. Pin important hits with `archive_keep` before `archive_gc`.
- Cookbook workspace: `examples/09_improve_loop` (toy `score` ablation + MCP walkthrough).
