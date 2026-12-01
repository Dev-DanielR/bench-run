# Limitations and roadmap

## Limitations

- Campaign/matrix handoff passes params (`handoff_keys`), pin stems, and declared `handoff_outputs` (stage files under the winner cell). It does not pass an arbitrary opaque artifact DAG.
- Distributed execution requires explicit `--role coordinator` or `--role worker`; there is no implicit network use.
- In distributed mode only the coordinator drives `AblationRun` / `CampaignRun` / `MatrixRun`; workers execute claimed `CellRun`s only.
- MCP is one process per workspace root (`--root` / `BENCH_RUN_ROOT`); no multi-project multiplexing in a single process.
- MCP has no write/edit/git-commit tools; agents edit with their own file tools and use `validate_mutation` / `git_status`.
- Fingerprint archive reuses completed **cells** by fingerprint (`[cell_fp, inbound_fp]`; `code_ref` in cell half, `inputs_fp`/handoff in inbound). `reuse=on|off` only. Whole ablation/matrix stamps are never auto-reused as units.
- Matrix `plan_run` walks the phase DAG with real inbound fingerprints. Descendants of archive misses are `inbound_unknown` (no consult) because artifact digests are not knowable until an ancestor hits.
- Coordinator auth is a shared bearer (`auth.token_env`); resource `tags` select work, they are not multi-tenant isolation.
- Figures require the `figures` extra (`matplotlib`); absence raises at figure write with an install hint.
- Distributed roles require the `coord` extra; MCP tools require the `mcp` extra.

## Roadmap

- Fingerprint GC / retention (keep last N per stem, tagged keep)
- Stronger multi-tenant coordinator isolation (beyond bearer + tags)
- Optional MCP-jailed write tools (currently validate-only by design)
- Deeper job lifecycle (timeouts, partial results, concurrent mutation safety)

## Console entry

```text
pip install -e .
bench-run --runner my_pkg.run:main --config baseline
```

Project `run.py` calling `main(runner)` remains the usual path; MCP still spawns that entry.
