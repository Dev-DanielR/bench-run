# State file schemas (Markdown)

Default paths (workspace root = MCP `--root`):

| File | Path |
|---|---|
| Exploration ledger | `results/_agent/benchmark_status.md` |
| Active fix loop | `results/_agent/failure_feedback.md` |

Human-readable Markdown with **fixed headings**. Optional YAML frontmatter for machine-oriented stamps.

## `benchmark_status.md`

```markdown
---
status: active|paused|done
updated: <ISO-8601>
---

# Benchmark status

## Frozen contract
<paste structured contract from intake-checklist.md — required before mutate>

## Baseline snapshot
- result_dir:
- primary_metric_value:
- captured_at:

## History

### <iteration_id>
- hypothesis:
- base_sha:
- paths_touched: <list>
- result_dir:
- primary_delta:
- verdict: improved|regressed|neutral|error
- commit: <sha or n/a>
- notes:

## Next ideas
- …
```

Update `## Frozen contract` only via re-freeze + user confirm.

## `failure_feedback.md`

Present only while a fix loop is active. Remove or move aside after success commit or rollback.

```markdown
---
status: fixing
iteration_id: <id>
base_sha: <git sha>
updated: <ISO-8601>
---

# Failure feedback

## Intention
<original hypothesis / what this iteration tried to achieve>

## Failure evidence
- result_dir:
- primary_metric_value:
- expected:
- mcp_outcome:
- log_summary: <short; or path via get_log>

## Attempts

### 1
- change:
- result_dir:
- primary_delta:
- verdict:

### 2
…

## Stop
- reason: <improved_commit|rollback_exhausted|user_abort>
- final_sha:
```

Max attempts = frozen `max_fix_attempts` (default **3**).
