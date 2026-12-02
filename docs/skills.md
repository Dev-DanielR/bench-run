# Agent skills

bench-run ships two skills that teach AI hosts how to use the **MCP** and how to run a **benchmark improvement loop**. Sources live in [`bench_run/data/skills/`](../bench_run/data/skills/README.md).

| Skill | Purpose |
|---|---|
| `bench-run-mcp-guide` | Launch MCP, `wait_job`, `ok`/`outcome`, local vs `start_distributed` |
| `bench-run-improve-loop` | Conversational intake → **structured frozen contract** → measure/mutate/commit or fix/rollback |

## Install

Skills are not auto-copied on `pip install`. Register them with your host:

```bash
python -m bench_run.skills install --user          # $GROK_HOME/skills or ~/.grok/skills
python -m bench_run.skills install --project .     # <project>/.grok/skills
python -m bench_run.skills list-src
```

`--force` overwrites. `--global` is the same destination as `--user` for Grok.

## Layering

1. **MCP** — only control plane for running/inspecting experiments (`docs/mcp.md`).
2. **Guide skill** — how to invoke the MCP well.
3. **Loop skill** — improvement policy; always measures via MCP; uses git for commit/rollback.

## Loop state (Markdown)

Under the workspace (MCP root):

| File | Role |
|---|---|
| `results/_agent/benchmark_status.md` | Frozen contract + history + next ideas |
| `results/_agent/failure_feedback.md` | Active fix loop (intention, attempts) |

Freeze writes a **structured contract** (fixed headings/keys) and requires explicit user confirm before edits or commits. Schemas: `bench_run/data/skills/bench-run-improve-loop/references/`.

Hands-on cookbook: [`examples/09_improve_loop`](../examples/09_improve_loop/README.md). Hardening: [`docs/improve-loop.md`](improve-loop.md), [`docs/security.md`](security.md).
