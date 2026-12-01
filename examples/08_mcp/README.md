# 08 — MCP control plane

Teaches how to **launch** the project-scoped MCP and **drive** this workspace through it (jobs + inspect). The experiment itself is the same single cell as [01_cell](../01_cell/); the point is the control plane.

## Files

| Path | Role |
|---|---|
| `run.py` | Entrypoint the MCP spawns (`--entry` default) |
| `../project/baseline.py` | Plain cell (same as 01) |
| `configs/cell/baseline.toml` | One config stem for `list_configs` / `start_run` |

## Prerequisites

```bash
pip install -e ".[mcp]"
```

## 1. Start the MCP (terminal A)

From the **repo root** (or any cwd), bind this folder as the workspace:

```bash
# PowerShell
python -m bench_run.mcp --bind 127.0.0.1:8877 --root examples/08_mcp

# bash
python -m bench_run.mcp --bind 127.0.0.1:8877 --root examples/08_mcp
```

Or `cd examples/08_mcp` and omit `--root` (cwd / `BENCH_RUN_ROOT`).

- Endpoint: `http://127.0.0.1:8877/mcp`
- Default port **8877** (keeps clear of [07_distributed](../07_distributed/) coordinator **8765**)
- One MCP process ↔ one workspace. Switch examples ⇒ restart with a new `--root`.

## 2. Point your host at the server

Register a Streamable HTTP MCP server URL `http://127.0.0.1:8877/mcp` in your agent host (Grok Build, Claude, Cursor, etc.). Optional: install the guide skill:

```bash
python -m bench_run.skills install --user
# or: --project .
```

Skill `bench-run-mcp-guide` is invocation policy; this README is the hands-on walkthrough.

## 3. Drive a local run (via MCP tools)

Typical agent / client sequence:

1. `workspace_info` — confirm `root` ends with `08_mcp` and `entry` is this `run.py`
2. `list_configs` — expect `baseline.toml` (or stem `baseline`)
3. `start_run(config="baseline.toml")` → `job_id`
4. `wait_job(job_id)` → expect `ok=true`, `outcome=complete`, `result_dir` set
5. `list_results` → see `results/cell/<stamp>_baseline/`
6. `get_stats` / `get_result` / `get_log` / `read_artifact` on that id as needed

Prefer `wait_job` over polling `get_job`. Read **`ok`** and **`outcome`** first; `exit_code` is secondary.

Optional before a second iteration: `plan_run(config="baseline.toml")` to see archive hits and dry argv. With a token:

```bash
python -m bench_run.mcp --bind 127.0.0.1:8877 --root examples/08_mcp --token secret
# clients must send Authorization: Bearer secret
```

## 4. Sanity-check without an MCP host

Same entry still works as a normal CLI (proves the workspace):

```bash
cd examples/08_mcp
python run.py --config baseline.toml
```

Job journals from MCP drives land under `results/_mcp/jobs/`.

## Next steps

| Goal | Where |
|---|---|
| Ablation + `compare_results` | Point MCP `--root` at [02_ablation](../02_ablation/) |
| Halt / resume | [06_halt_resume](../06_halt_resume/) (`start_run` then `start_run(resume=…)`) |
| Coordinator + worker | [07_distributed](../07_distributed/) + `start_distributed(execution_config="lab.toml", config=…)` |
| Tool reference | [docs/mcp.md](../../docs/mcp.md) |
| Agent policy | skill `bench-run-mcp-guide` |

## Docs

[MCP](../../docs/mcp.md) · [CLI](../../docs/cli.md) · [Skills](../../docs/skills.md)
