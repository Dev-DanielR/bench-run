# Agent skills (bench-run)

Bundled skills for AI hosts (Grok Build and similar). They teach agents how to use the **MCP** and how to run a **benchmark improvement loop**. They are not loaded until you copy them into a skills directory the host watches.

Author and ship from this tree only (`bench_run/data/skills/`).

| Skill | Role |
|---|---|
| [`bench-run-mcp-guide`](bench-run-mcp-guide/SKILL.md) | Best practices for launching and calling the bench-run MCP |
| [`bench-run-improve-loop`](bench-run-improve-loop/SKILL.md) | Generic measure → mutate → commit / fix / rollback loop |

Measurement always goes through the MCP. See [docs/mcp.md](../../../docs/mcp.md) and [docs/skills.md](../../../docs/skills.md).

## Install into your host

After `pip install -e ".[mcp]"` (or a normal install):

```bash
# User / global Grok skills (~/.grok/skills or $GROK_HOME/skills)
python -m bench_run.skills install --user

# This git project
python -m bench_run.skills install --project .

# One skill only
python -m bench_run.skills install --project . --skill bench-run-mcp-guide
```

`--force` overwrites an existing copy. `python -m bench_run.skills list-src` shows bundled skill names.
