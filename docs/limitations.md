# Limitations and roadmap

## Limitations

- Campaign/matrix handoff passes params (`handoff_keys`), pin stems, and declared `handoff_outputs` (stage files under the winner cell). It does not pass an arbitrary opaque artifact DAG.
- Distributed execution requires explicit `--role coordinator` or `--role worker`; there is no implicit network use.
- In distributed mode only the coordinator drives `AblationRun` / `CampaignRun` / `MatrixRun`; workers execute claimed `CellRun`s only. The coordinator driver is single-process (intentional for coherence).
- MCP is one live service per project repo (`--root` / `BENCH_RUN_ROOT`); it supports concurrent runs inside that root. No multi-project multiplexing in a single process. Full multi-tenant / SaaS isolation is out of scope.
- MCP has no write/edit/git-commit tools; agents edit with their own file tools and use `validate_mutation` / `git_status`. Path jail: `resolve_under_root` (symlinks followed); mutation adds an allow-list.
- Fingerprint archive reuses completed **cells** by fingerprint (`[cell_fp, inbound_fp]`; `code_ref` in cell half, `inputs_fp`/handoff in inbound). `reuse=on|off` only. Whole ablation/matrix stamps are never auto-reused as units. Sealed Persistence `put` / `write_json` are atomic (temp + replace); log `append` is not. Index GC (`bench-run archive gc --keep N`) drops oldest **unpinned** entries per fingerprint; `archive keep` pins entries. GC does not delete cell result dirs.
- **Fingerprint schema is not versioned before 1.0.0.** Payload shape and hashing rules may change in 0.x minors; existing archive entries can miss after an upgrade. Treat the archive as best-effort cache until 1.0.0 freezes a versioned contract (and optional migration).
- Matrix `plan_run` walks the phase DAG with real inbound fingerprints. Descendants of archive misses are `inbound_unknown` (no consult) because artifact digests are not knowable until an ancestor hits.
- Resource `tags` filter claims (subset match); they are not multi-tenant isolation or a GPU/memory scheduler.
- Coordinator / MCP auth is a shared bearer. Non-loopback bind **requires** a token (process exits `1` otherwise) and prints a network-exposure warning.
- HTTP retry (`BENCH_RUN_HTTP_RETRIES` / `BACKOFF`) applies to coordinator RPC clients; the worker’s one-shot `/health` probe does not retry (see [security.md](security.md)).
- Console entry `bench-run --runner PKG.MOD:FN` exists; project `run.py` calling `main(runner)` remains the usual path; MCP still spawns that entry.
- Figures require the `figures` extra (`matplotlib`). Without it, ablation/matrix runs still write `stats.json` / `compare.json` and finish `complete`; figures are skipped with a log warning and `metadata.figures_error` (ablation) carries the install hint. Calling `render_ablation_figures` directly still raises `ImportError`.
- Distributed roles require the `coord` extra; MCP tools require the `mcp` extra.

## Roadmap

### 0.x (still open)

- Real disk-full volume chaos (constrained mount); in-tree chaos covers seal/journal ENOSPC mocks, external OS kill of MCP job children, worker `/health` probe fail → exit 4, and RetryingClient exhaust
- Optional MCP-jailed write tools (validate-only today; only if a real improve-loop need appears)

### 1.0.0

- Versioned fingerprint schema + migration note
- Plugin API for external storage, pub/sub, metrics, and related backends
- Light multi-user support later if needed; full multi-tenant isolation stays out of scope

### Non-goals

- Multi-root MCP mux / multi-project multiplexing in one process
- Whole ablation/matrix auto-reuse; opaque artifact DAG
- MCP git tools; SaaS-style multi-tenant coordinator

## Console entry

```text
pip install -e .
bench-run --runner my_pkg.run:main --config baseline
```

Project `run.py` calling `main(runner)` remains the usual path; MCP still spawns that entry.
