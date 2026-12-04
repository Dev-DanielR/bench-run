# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- `results gc --stale` no longer marks live jobs stale: cells, ablations, campaigns and matrices touch a `heartbeat` sidecar file every `BENCH_RUN_HEARTBEAT_S` seconds (default 30; `0` disables) and GC measures last-seen from the newer of `updated_at` and that mtime. Cross-platform, no pid probing, never deletes (`heartbeat.py`, `results_gc.py`)
- `results gc --root DIR` scanned `DIR` but rewrote metadata through the `BENCH_RUN_ROOT`/cwd persistence, so a disagreeing `--root` skipped every dir and printed `marked: 0`. Persistence is now bound to `--root`; a missing `--root` or unwritable dirs exit `1` with `errors` in the output (`results_gc.py`)
- A missing `figures` extra (or any figure render error) no longer leaves an ablation stuck in `running` with no `stats.json` / `compare.json`: tables are written first, figure rendering degrades to a `log.txt` warning and `metadata.figures_error` (`reporting/*`, `layers/ablation.py`, `layers/matrix.py`, `execution/server/aggregate.py`). `render_ablation_figures` itself still raises
- `metadata.config_stem` for attempts spawned by `CellRun.execute`, ablation and matrix cells is now the config file stem that was fingerprinted, not the `--name` / `[cell].name` label (new optional `CellRun(config_stem=...)`). Fingerprints and reuse are unchanged; existing results are not rewritten
- `CellRun.resume` now starts the CPU timer, so a resumed run records `cpu_s` (CPU seconds of the resumed segment only; earlier segments are not included) instead of silently omitting it (`layers/cell.py`)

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
