# CLI

Projects attach a runner and call `main(runner)`. Argv selects how **this device** runs; the experiment body (`runner`) is identical for local Runs and worker-claimed Runs.

```
python my_bench.py --config <name|path> [--config <name|path> ...] [options]
```

| Flag / arg | Required when | Meaning |
|---|---|---|
| `--config <name\|path>` (repeatable) | always, except `--resume` alone | Path or bare stem; classified by TOML section / path |
| `--role coordinator \| worker` | optional | Device role; **omit ⇒ local** |
| `--resume <results-dir>` | optional | Resume incomplete run/ablation/campaign (local, or submit resume to coordinator); may omit `--config` |
| `--name <str>` | optional | Override result dir stem (stamp still prefixed) |
| `--cell-id <id>` (repeatable) | optional | Ablation cell filter (local driver or submit). Each filtered invocation gets its own ablation result dir; run once more **without** `--cell-id` so fingerprint reuse fills every cell and the driver writes combined `stats.json` / `compare.json` / figures |
| `--phase-id <id>` (repeatable) | optional | Campaign phase filter (local driver or submit); match phase `id` as string |
| `--no-console-log` | optional | Disable console log mirror |
| `--no-progress` | optional | Disable TTY progress bars (status lines still written to layer `log.txt`) |
| `--until-done` | coordinator / worker | Exit when the driven experiment finishes; worker also exits on idle empty claims or coordinator down |
| `--idle-polls N` | worker + `--until-done` | Consecutive empty claims before idle exit (default `5`) |
| `--code-ref REF` | optional | App code identity for fingerprints (`BENCH_RUN_CODE_REF`) |
| `--inputs-fp FP` | optional | Inputs identity (inbound fingerprint half; `BENCH_RUN_INPUTS_FP`) |
| `--reuse on\|off` | optional | Archive: `on`=fingerprint match; `off`=skip (default `on`) |
| `--tags A,B` | optional | Comma-separated resource tags for CellSpecs / claim filters |
| `--plan-run` | with one `--config` | Print dry-run plan JSON (cells + reuse hits + argv) and exit |
| `--runner PKG.MOD:FN` | console script | Required for `bench-run` entry; import path for runner |
| `--preflight-hook PKG.MOD:FN` | optional | Import path for preflight hook |

### Archive subcommands

No runner required (works with `bench-run archive …` or `python run.py archive …`):

| Command | Meaning |
|---|---|
| `archive gc --keep N [--dry-run] [--fingerprint FP] [--root DIR]` | Trim fingerprint index: pins + newest N unpinned per key |
| `archive keep --fingerprint FP --cell-id ID [--clear] [--root DIR]` | Pin / unpin an index entry against GC |
| `results gc --stale --older-than DURATION [--dry-run] [--include-legacy] [--root DIR]` | Mark abandoned `status=running` result dirs as `stale` (metadata only; never deletes). Alive = heartbeat mtime (or `updated_at` with `--include-legacy`). See [Liveness heartbeat](#liveness-heartbeat) |
| `results ls [--layer …] [--status …] [--root DIR]` | List result dirs (id, name, status, repeat counts when cheap) |
| `results show ID\|PATH [--root DIR]` | Metadata + stats table summary for one result |
| `results status` / `bench-run status` | Running jobs: age, heartbeat age, last log line, `progress.json`, repeat k/n |
| `stats <ablation\|matrix-dir\|id> [--missing KEY=VALUE] [--exclude KEYS] [--root DIR] [--bootstrap N] [--dry-run]` | Rebuild `stats.json` / `compare.json` from sealed attempt metrics (does not mutate `metrics.json`). Path or result id; uses sealed `reporting.toml`; `--missing` remaps sentinels; `--exclude` omits keys |
| `figures <ablation\|matrix-dir\|id> [--missing KEY=VALUE] [--exclude KEYS] [--types …] [--error …] [--dry-run]` | Same rebuild plus figures; `--types` lists valid names and warns on unknowns; flags override sealed reporting for this invocation |

`--root DIR` is the workspace root (the directory that contains `results/`) and is used for both scanning and rewriting, even when it differs from `BENCH_RUN_ROOT` / cwd. A missing `--root` exits `1`; a `--root` without `results/` prints a warning; any dir that cannot be updated is listed under `errors` in the JSON output and the command exits `1` instead of reporting `marked: 0`.

Stem config miss errors print the resolved workspace root and its origin (`BENCH_RUN_ROOT` / `cwd/.bench-run` / `cwd`) plus directories searched.

### Liveness heartbeat

While a cell, ablation, campaign or matrix runs (local **or** worker claim), a daemon thread touches `<result dir>/heartbeat` (file mtime only) every 30 s and removes it on finish, so `results gc --stale` does not mark live jobs stale and a killed job stops refreshing it. Set `BENCH_RUN_HEARTBEAT_S` to change the interval (`0` disables). Runners may call `run.progress(step, total=…, elapsed=…)` to write `progress.json` (`step`/`total`/`rate`/`eta_s`) for `results status`; log lines are opt-in (`log=True`). Ablation/matrix `progress.json` `step`/`total` count **repeats** (attempts); `cells_ok`/`cells_n` count cells.

**Legacy (no heartbeat file):** GC lists these under `legacy_unknown` and skips them unless `--include-legacy` (then `updated_at` alone). Prefer a long `--older-than` before using `--include-legacy` on mixed 0.3.4/0.3.5 trees. A live job marked `stale` is rewritten to `running` when the heartbeat starts **and** on later beats (throttled), so a GC during SIGSTOP/suspend self-heals after resume. `plan-run` prints a one-line note when abandoned-looking running dirs exist.

**Pause estimate:** each beat compares wall clock and monotonic time. VM/host freezes show up as wall excess over monotonic; SIGSTOP shows up as a large monotonic gap. Cumulative `paused_s` is written to `liveness.json` while live and copied into `metadata.json` / `metrics.cell` (`paused_s`, `active_s`, harness `wall_s` when the runner did not set `wall_s`) before sidecars are removed on finish. `results show` flags `paused` when `paused_s` is a meaningful fraction of wall. MCP exposes the same listing/status via `results_ls` / `results_status`.

## Classification

`--config` is required for every non-resume launch. Each value is classified:

| Kind | Path heuristic | TOML sections |
|---|---|---|
| Experiment cell | under `configs/cell/` | `[cell]` (no `[ablation]`/`[campaign]`/`[matrix]`/`[coordinator]`/`[worker]`) |
| Experiment ablation | under `configs/ablation/` | exactly `[ablation]` |
| Experiment campaign | under `configs/campaign/` | exactly `[campaign]` |
| Experiment matrix | under `configs/matrix/` | exactly `[matrix]` |
| Execution | under `configs/execution/` | `[coordinator]` and/or `[worker]` |

Rules:

1. Path under a known tree wins over section sniffing.
2. If path is outside those trees, classify by sections; **error** if zero or more than one experiment kind, or if both experiment and execution sections appear in one file.
3. Bare stem (no `/` or `\`, optional `.toml`): search `configs/cell|ablation|campaign|matrix|execution/` (depending on role context) for a unique `stem` or `stem.toml`; **0 or >1 matches → error**.
4. Local mode searches experiment trees only. Worker/coordinator searches `execution/` first for the execution config; the optional second config on coordinator is experiment-only.

## Arity by mode

| Mode | Config arity |
|---|---|
| Local | exactly one experiment |
| Coordinator | exactly one execution; **optional** second config = one experiment to submit/drive on startup |
| Worker | exactly one execution |

Wrong count or ambiguous sections → exit code **1** with message on stderr.

Missing optional extras also exit **1** (or fail the layer) with an install hint:

| Extra | When |
|---|---|
| `coord` | `--role coordinator` or `--role worker` without httpx/starlette/uvicorn |
| `figures` | Ablation figure write without matplotlib (`ImportError`; local CLI maps unexpected errors to **2**) |

## Role behavior

| Invocation | Behavior |
|---|---|
| `--config EXP` (no `--role`) | Drive `CellRun` / `AblationRun` / `CampaignRun` / `MatrixRun` **locally**; `LocalFsLedger`; calls `runner` for each CellRun |
| `--role coordinator --config EXEC` | Bind ledger server (uvicorn); wait for submits (API or later CLI) |
| `--role coordinator --config EXEC --config EXP` | Bind ledger server **and** drive that ablation/campaign/matrix on the coordinator |
| `--role coordinator … --until-done` | Same, then shut down the server when the driven experiment is terminal (requires EXP or `--resume`) |
| `--role worker --config EXEC` | Claim loop: fetch `CellSpec`, `preflight`, `runner(run)`, push package; **no** layer `execute` |
| `--role worker … --until-done` | Claim until idle (`--idle-polls` empty claims) or coordinator `/health` fails → exit |
| `--resume DIR` (no `--role`) | Local resume from `DIR` (see [Lifecycle — Resume](lifecycle.md#resume)) |
| `--role coordinator --config EXEC --resume DIR` | `POST /v1/resume` against local server (or drive resume in-process) |

```mermaid
stateDiagram-v2
    [*] --> parse: argv + runner
    parse --> local: --config EXP
    parse --> coordServe: --role coordinator --config EXEC
    parse --> coordDrive: --role coordinator --config EXEC --config EXP
    parse --> worker: --role worker --config EXEC
    parse --> localResume: --resume DIR

    local --> [*]: Ablation/Campaign/Cell execute
    coordServe --> [*]: ledger server
    coordDrive --> [*]: serve + drive EXP
    worker --> [*]: claim → preflight → runner → push
    localResume --> [*]: resume driver
```

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Success (layer `complete`, or resume no-op on already-terminal success) |
| `1` | Usage / config classification / validation error |
| `2` | Layer finished `failed` |
| `3` | Layer finished `cancelled` |
| `4` | Ledger / network / server error |

## Workspace root

`BENCH_RUN_ROOT` if set; else `cwd/.bench-run` when that directory exists; else `Path.cwd()`. All relative config and result paths resolve from this workspace root.

## Examples

```bash
# Local ablation
python my_bench.py --config factor_a.toml

# Dry-run plan (cells + archive hits + argv); no execute
python my_bench.py --config factor_a.toml --plan-run

# Local resume
python my_bench.py --resume results/campaign/20250101_120000_phased

# Coordinator (serve only)
python my_bench.py --role coordinator --config lab.toml

# Coordinator serve + drive a campaign
python my_bench.py --role coordinator --config lab.toml --config phased.toml

# Worker (runner from this script; work from claims)
python my_bench.py --role worker --config lab.toml

# Distributed until both sides exit on their own
python my_bench.py --role coordinator --config lab.toml --config factor_a.toml --until-done
python my_bench.py --role worker --config lab.toml --until-done
```

## Progress / telemetry

Layers expose `write_to_log`, `progress_line`, and `progress_bar`; all go through a **Collector** ([collector.md](collector.md)):

- Status lines always append to that layer’s `log.txt` (ISO timestamp prefix).
- On a TTY, `progress_bar` uses [`alive-progress`](https://pypi.org/project/alive-progress/); `--no-progress` disables bars only.
- `--no-console-log` suppresses console mirrors; log files still receive lines.
