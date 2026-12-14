# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.7] - 2026-12-14

### Added

- Dual-clock pause estimate: wall−monotonic freeze detection plus monotonic SIGSTOP gaps; `paused_s` / `active_s` / harness `wall_s` persisted into metadata and `metrics.cell` before heartbeat sidecars are removed
- Sub-second UTC timestamps; `metadata.env` (python/platform/`cpu_count`/thread env vars) plus `CellRun.set_env`
- `progress.json` `rate` / `eta_s` (from `elapsed` or explicit); ablation/matrix progress updates per repeat
- `[stats] metrics` / `exclude`; compare/stats `censored` when `n_missing > 0`; `std`/`sem`/CI are null for n&lt;2
- `bench-run stats|figures` resolve result ids; `--exclude`; `--types` lists valid names and warns on unknowns

### Fixed

- Stale→running self-heal also runs from heartbeat beats (not only `start()`), so GC during SIGSTOP recovers after CONT
- `CellRun.progress` no longer spams `log.txt` (opt-in `log=True`)
- Figure annotations use readable step counts; partially reached bars are hatched lighter

### Changed

- `results show` timing notes prefer `paused_s` fraction over a fixed cpu/wall ratio; surfaces `paused_s` / `active_s`

## [0.3.6] - 2026-12-05

### Added

- Workspace `configs/reporting/<stem>.toml` definitions (`[stats]` + `[figures]`); ablation/matrix set `reporting = "<stem|path>"`. Merged result sealed as `reporting.toml` for CLI≡lifecycle rebuilds
- Richer `stats.json`: `sem`, `min`/`max`/`median`/`q25`/`q75`, normal `ci95`/`ci99`, optional bootstrap CIs; bool/str `mode`+`counts`; structured `{kind:…}` payloads collected (not mean’d); per-metric `reached_fraction`
- Reporting `[stats] missing_values` and CLI `--missing KEY=VALUE` remap sealed sentinels (e.g. `-1`) to missing at stats time without rewriting `metrics.json`; figures annotate `k/n reached` and hatch all-missing bars
- Figure types beyond bar: `box`, `hist`, `line`, `scatter`, `pie`, `heatmap`, `confusion`, `roc` (kind payloads under `metrics.cell`); bar annotations for value±error and `n`
- CLI `bench-run stats|figures <ablation|matrix-dir>` rebuilds derived artifacts without mutating attempt `metrics.json` (`report_cli.py`, `reporting/rebuild.py`)
- CLI `bench-run results ls|show|status` and top-level `bench-run status`; `CellRun.progress(step, total=…)` writes `progress.json`; ablation/matrix mirror repeat/node k/n into layer `progress.json`
- MCP `results_ls` / `results_status` (CLI parity)
- Heartbeat-gap `liveness.json` `paused_s` estimate; `progress.json`/`liveness.json` removed when the heartbeat stops
- `bench_run_version` on cell/layer metadata (fingerprint unchanged)
- Matrix `metadata.figures_error` parity with ablation when figures degrade
- Worker claim path records result-dir `heartbeat` and harness `cpu_s` like local CellRun
- `results_cli.py` owns results maintenance/inspection (renamed from `results_gc.py`)

### Fixed

- `results gc` skips pre-heartbeat dirs by default (`legacy_unknown`); `--include-legacy` opts into `updated_at`-only marking. Live runs restore `stale`→`running` when the heartbeat starts
- Stem config miss errors name the workspace root, origin (`BENCH_RUN_ROOT` / sidecar / cwd), and search dirs
- `plan-run` notes abandoned-looking running dirs (`results gc --stale`)
- `bench-run stats|figures --missing` (and related overrides) seal into `reporting.toml` for the next rebuild
- `results show` timing aggregates `cpu_s`/`wall_s` from child cell attempts on ablation/matrix dirs

### Changed

- Docs: `cpu_s` is process CPU across threads; `wall_s` includes OS suspend; prefer `cpu_s` for cost comparisons
- `results_gc.py` renamed to `results_cli.py` (hard rename; no re-export)

## [0.3.5] - 2026-12-03

### Added

- Local cell CLI drives `CellRun.execute` so `[cell].repeats`, fingerprint reuse, and `repeat_index` apply (`execution/local.py`)
- Stats/compare treat JSON `null` metrics as censored: per-metric `n` / `n_missing`; means use present values only (`reporting/stats.py`, `reporting/compare.py`)
- `results gc --stale --older-than` marks abandoned `running` result dirs as `stale` without deleting them (`results_gc.py`)
- Cell `metadata.json` records resolved `params` and `fingerprint_keys`
- Harness metric `cpu_s` (process CPU seconds per attempt via `time.process_time`) unless the runner sets it
- Local-first CI: `scripts/ci.sh` / `scripts/ci.ps1` (uv, Python 3.11 and 3.13), optional pre-push hook (`scripts/install-hooks.sh` / `.ps1`), and a GitHub Actions workflow that uses the same commands ([docs/ci.md](docs/ci.md))

### Fixed

- Docs: sidecar `run.py` import path (app root is not on `sys.path`; install the app or insert it) in the README
- `validate_mutation` compile and pytest checks use `sys.executable` (or `BENCH_RUN_MCP_PYTHON`) instead of a bare `python` on `PATH`, and report a clear error if the interpreter is missing (`mcp/mutation.py`)
- Drop the `License :: OSI Approved :: MIT License` classifier; it conflicts with PEP 639 `license = "MIT"` under current setuptools and broke a fresh `uv pip install -e ".[dev]"`

### Changed

- Docs: fingerprint `config_stem` reuse pitfall; `code_ref` / `BENCH_RUN_CODE_REF` sidecar note; split `--cell-id` then full ablation for combined stats/compare; `[cell].repeats` on local CLI
- Docs: new "Runner seeds across repeats" section in `docs/api.md` (`run.parent["repeat_index"]`, retry and reuse behavior)
- Docs and `compute_cell_fingerprint` docstring now state that `fingerprint_keys` only fills `fingerprint_fields`; the full `params` dict is always hashed (`docs/lifecycle.md`)
- `pyproject.toml`: authors, project URLs, classifiers, and `readme`

## [0.3.4] - 2026-12-02

### Added

- Delta-aware ablation/matrix figures: baseline reference line, signed delta annotations; `style = "delta"` colors bars by delta sign (`reporting/figures.py`)
- `[ablation.figures]` / `[matrix.figures]` / `[campaign.figures]` TOML (`metrics`, `style`, `highlight_baseline`, `show_delta`, `dpi`, `figsize`, `formats`); flat `figure_metrics` still aliases into `metrics`
- Optional SVG alongside PNG (`formats = ["png", "svg"]`)
- Campaign summary figure `figures/summary.png` when `[campaign.figures] summary = true` (or `enabled = true`); `put_campaign_figure` on ledger/store
- Structural figure tests (`tests/test_figures.py`)

### Changed

- Default figure look: baseline highlight + delta labels on (`style = "bar"`); fail-closed without `figures` extra unchanged
- Improve-loop: no library plot of `_agent` Markdown; per-ablation delta charts cover measured iterations

## [0.3.3] - 2026-12-01

### Added

- Lifecycle chaos tests: kill-mid `atomic_write_bytes` / Persistence put, ENOSPC on seal and journal write, ClaimQueue expire with failed persist, JobSupervisor orphan reaping, external OS kill of a live job child, worker `/health` probe fail → exit 4, RetryingClient connect exhaust (`tests/test_chaos_lifecycle.py`, `tests/test_http_retry.py`)
- Shared `apply_pin_flags` for archive pin aliases (used by reuse coerce)

### Changed

- Orphan reaper sets `partial=True` before journaling so job journals reflect partial status
- Docs: RetryingClient vs worker one-shot `/health` probe axis (`security.md`, `limitations.md`); canonical pin write `keep=true` (`persistence.md`)
- Roadmap: process-level external job kill + unit network/disk chaos done; real disk-full volume and MCP writes remain parked

## [0.3.2] - 2026-12-01

### Added

- Fingerprint archive GC: `bench-run archive gc --keep N` / `archive keep` (pins + newest N unpinned); MCP `archive_gc` / `archive_keep`
- MCP job lifecycle: `timeout_s` on start, `wait_job(kill_on_timeout=…)`, status `timed_out`, orphan reaper, `jobs_health` + HTTP `GET /health`
- Coordinator `/health` reports pending/leases/stuck leases, store writability, lease scanner liveness
- HTTP retry/backoff for coordinator clients (`BENCH_RUN_HTTP_RETRIES`, `BENCH_RUN_HTTP_BACKOFF`)

### Changed

- Roadmap: GC + job lifecycle marked done; chaos / MCP writes remain on 0.x
- `timeout_s` on `start_worker` / `start_coordinator` / `start_distributed`; empty fingerprint index buckets deleted by GC
- Docs: `security.md`, `improve-loop.md`; MCP/improve-loop skills mention `archive_gc`, `jobs_health`, `kill_on_timeout`

## [0.3.1] - 2026-12-01

### Added

- Atomic sealed writes: `LocalFsPersistence.put` and `fs.write_json` / `dump_toml` use temp + `os.replace`
- Lease expiry tests: expired claims requeue exactly once and are reclaimable
- Path-jail contract docs; symlink / nested `..` / absolute-outside escape tests
- Non-loopback MCP and coordinator bind requires a bearer token (exit `1`); warning when bind is public

### Changed

- `docs/limitations.md` refreshed for 0.3.x (archive, tags, `plan_run`, jail, bind policy); roadmap parks GC, chaos, external store, metrics
- Fingerprint schema versioning deferred to 1.0.0; pre-1.0 disclaimer in `docs/limitations.md` and `docs/persistence.md`
- Roadmap split: 0.x (GC, job lifecycle, chaos, docs) vs 1.0.0 (fingerprint schema, plugin API); multi-tenant SaaS marked non-goal

## [0.3.0] - 2026-12-01

### Added

- Fingerprint archive policy `reuse=on|off`, CLI/MCP `--inputs-fp`, `plan_run` dry-run (cells + reuse hits + argv)
- Enriched fingerprint index entries (`cell_id`, `result_rel`, `code_ref`, `inputs_fp`, `completed_at`)
- MCP mutation helpers `validate_mutation` / `git_status` (validate-only; path jail + allow list)
- Optional MCP Bearer token middleware; shared `resolve_under_root` path jail
- Campaign/matrix `handoff_outputs` (declared stage files from winner cell)
- Distributed resource `tags` on enqueue / claim filter (subset match); CLI `--tags` / MCP `start_run(tags=)` / Campaign+Matrix `tags=`
- Console script `bench-run --runner PKG.MOD:FN`
- Campaign/Matrix identity kwargs (`code_ref`, `inputs_fp`, `reuse`) threaded to child cells
- Matrix `plan_run` DAG dry-walk (`plan_matrix_nodes`) with inbound fingerprints; descendants of misses are `inbound_unknown`
- `bench_run/handoff.py` for `normalize_handoff_outputs` / `resolve_declared_output`
- CLI `--plan-run` (prints `{preview, argv, would_start}`)
- Example `09_improve_loop` cookbook

### Changed

- Archive fingerprint shape is `[cell_fp, inbound_fp]`: state (`code_ref`, params) vs data (`inputs_fp`, handoff); empty inbound omitted
- Inbound artifact digests use Persistence slash-keys (`.get`) so matrix handoff files hash by content rather than path stand-ins

### Removed

- **Breaking:** `reuse=prefer` removed (`on`/`off` only); ledger `find_completed_cells` no longer takes `inputs_fp`/`match_inputs`
- **Breaking:** CLI `--preview-reuse` and MCP tool `preview_reuse` removed; use `--plan-run` / `plan_run`
- **Breaking:** `inputs_fp` is folded into the inbound half of the fingerprint; matrix node fingerprints include `code_ref`

## [0.2.0] - 2026-11-30

### Added

- Persistence Protocol and `LocalFsPersistence`; Collector for telemetry (log, progress, metrics)
- `AblationRun` layer; `CellRun`, `MatrixRun`, and `CampaignRun` on a Persistence-backed Ledger
- Optional extras: `[figures]`, `[coord]`, `[mcp]` (lean core dependencies)
- Flat workspace (`configs/`, `results/`), `.bench-run` sidecar, MIT license
- Progress reporting, `--until-done`, and `preflight_hook` through main / layers / worker
- Numbered examples `01`–`08` (cell → ablation → campaign → matrix → failure modes → halt/resume → distributed → MCP)
- Project-scoped MCP server (`python -m bench_run.mcp`, Streamable HTTP jobs + inspect)
- Agent skills under `bench_run/data/skills/` and `python -m bench_run.skills install`
- Docs for persistence, collector, MCP, skills, and package layout

### Changed

- Package layout: `layers/`, `execution/`, `reporting/`, `fs/`
- `Run` → `CellRun`; matrix vs ablation split; Sink → Collector
- Examples renumbered to the sequence above
- Matplotlib, coordinator stack, and MCP SDK moved behind optional extras

## [0.1.0] - 2026-11-15

Initial release: local and distributed TOML-driven harness (`Run` / `MatrixRun` / `CampaignRun`).
