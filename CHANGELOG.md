# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
