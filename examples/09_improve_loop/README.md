# 09 — Improve-loop cookbook

End-to-end workspace for skill **`bench-run-improve-loop`**: freeze a contract, mutate `project/toy_score.py`, validate, `plan_run`, measure via MCP, commit or roll back.

The experiment is a two-cell ablation on metric **`score`**. Raising `BASE` in [`../project/toy_score.py`](../project/toy_score.py) is the intended improvement.

## Files

| Path | Role |
|---|---|
| `run.py` | CLI / MCP entry |
| `../project/toy_score.py` | Tunable `BASE` (edit target) |
| `configs/cell/baseline.toml` | seed=0 |
| `configs/cell/boost.toml` | seed=1 |
| `configs/ablation/improve.toml` | Ablation comparing both |

## Prerequisites

```bash
pip install -e ".[mcp]"
python -m bench_run.skills install --user   # installs improve-loop + mcp-guide
```

## 1. Sanity without MCP

```bash
cd examples/09_improve_loop
python run.py --config improve.toml
```

Expect `results/ablation/<stamp>_improve/` with stats for `baseline` and `boost`.

## 2. Start MCP (terminal A)

From the repo root:

```bash
python -m bench_run.mcp --bind 127.0.0.1:8877 --root examples/09_improve_loop
```

## 3. Skill walkthrough (agent)

Follow **`bench-run-improve-loop`** with a frozen contract roughly:

- workspace: this folder; layer: ablation `improve.toml`
- metric: `score` (higher better); aggregate: mean of cells or baseline cell
- northstar: raise baseline `score` above the first measured value
- mutation allow: `project/**`, `configs/**`, `results/_agent/**`
- budget: `max_fix_attempts=3`

Per exploration iteration:

1. `git_status` → record `base_sha`
2. Hypothesis (e.g. raise `BASE` from `0.70` to `0.80`)
3. Edit `project/toy_score.py` with agent file tools
4. `validate_mutation(paths=["project/toy_score.py"])`
5. `plan_run(config="improve.toml", code_ref="toy")` — note hits/misses
6. `start_run(config="improve.toml", code_ref="toy")` → `wait_job`
7. `get_stats` / `compare_results` → verdict vs baseline
8. Improved → commit allowed paths; regressed → Phase C fix loop then `git restore` to `base_sha`

Pass `--inputs-fp` / `inputs_fp` when the dataset identity should change the fingerprint; `reuse=off` forces a fresh run.

## 4. Preview / CLI helpers

```bash
cd examples/09_improve_loop
python run.py --config improve.toml --plan-run --code-ref toy
```

## Docs

[Skills](../../docs/skills.md) · [MCP](../../docs/mcp.md) · skill `bench-run-improve-loop` · [limitations](../../docs/limitations.md)
