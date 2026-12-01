# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
