# Examples

Self-contained demos for **bench-run**. Each folder is its own flat workspace (`configs/`, `results/`): `run.py` sets `BENCH_RUN_ROOT` to that folder via [`_bootstrap.py`](_bootstrap.py).

Domain logic lives in [`project/`](project/) (plain modules, one cell per file, no `bench_run` imports). Each example’s `run.py` imports from `project` and wraps a thin runner for the harness. Bootstrap puts `examples/` on `sys.path` so `import project` works.

```bash
pip install -e ".[dev]"
cd examples/01_cell
python run.py --config baseline.toml
```

| Example | Teaches |
|---|---|
| [01_cell](01_cell/) | Single CellRun via `main(runner)`, metrics, outputs |
| [02_ablation](02_ablation/) | Ablation study, repeats, stats / compare / figures |
| [03_campaign](03_campaign/) | Phased campaign, winner selection, param + file handoff |
| [04_matrix](04_matrix/) | Cartesian phase paths (dual of campaign), prefix DAG reuse |
| [05_failure_modes](05_failure_modes/) | Preflight cancel vs runtime fail (`max_failures`) |
| [06_halt_resume](06_halt_resume/) | Fail halt + resume, and `continue_on_fail=true` contrast |
| [07_distributed](07_distributed/) | Coordinator + worker: ablation, campaign, and matrix |
| [08_mcp](08_mcp/) | Launch MCP, `start_run` / `wait_job`, inspect via tools |
| [09_improve_loop](09_improve_loop/) | Improve-loop skill cookbook: mutate, validate, `plan_run`, measure |

Suggested order: **01 → 02 → 03 → 04 → 05 → 06 → 07 → 08 → 09**.

Reference docs: [concepts](../docs/concepts.md), [config](../docs/config.md), [cli](../docs/cli.md), [lifecycle](../docs/lifecycle.md), [execution](../docs/execution.md), [mcp](../docs/mcp.md).
