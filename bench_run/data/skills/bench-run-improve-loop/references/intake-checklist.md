# Frozen contract (structured)

After conversational intake, write this block into `results/_agent/benchmark_status.md` under heading `## Frozen contract`, show it to the user, and **wait for explicit confirm** before any mutate/commit.

Use these **exact** `###` headings and bullet keys. Fill every required key; use `n/a` only when truly inapplicable.

```markdown
## Frozen contract

### Workspace
- root: <absolute path>
- mcp_bind: 127.0.0.1:8877
- mcp_url: http://127.0.0.1:8877/mcp
- mcp_running: <yes|no — start if no>

### Benchmark
- layer: <cell|ablation|campaign|matrix>
- config: <stem or path>
- mode: <local|distributed>
- execution_config: <lab.toml or n/a>

### Metrics
- primary: <name>
- direction: <up|down>
- secondary: <name>|n/a
- epsilon: <number or rule>
- noise_rule: <e.g. mean of repeats; single shot; …>
- aggregate: <how to read stats for this layer — cell metric | ablation cell X | campaign winner | matrix node|…>

### Northstar
- kind: <own_best|external_code|paper|qualitative|other>
- description: <one paragraph>
- compare_how: <beat baseline by ε | reach absolute target | …>

### Baseline
- result_dir: <path or "seed_on_first_run">
- notes:

### Budget
- max_iterations: <int>
- max_wall_clock: <duration or n/a>
- max_fix_attempts: 3

### Commit policy
- on_improvement: commit
- message_style: <short imperative / conventional / …>
- allow_dirty_start: <yes|no>
- include_paths: <globs or "touched only">

### Rollback
- vcs: git
- on_fix_exhausted: restore to base_sha
```

Confirm phrase from user must clearly accept this contract (e.g. “confirmed”, “looks good, proceed”). Ambiguous assent ⇒ ask again.
