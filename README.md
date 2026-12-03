# bench-run

TOML-driven experiment orchestration: single cells, ablations with fingerprint reuse and mean±std figures, phased campaigns with winner hand-off, and an optional coordinator for distributed execution.

- Reproducible run directories (config snapshot, log, metrics, outputs)
- Multi-cell ablations with repeats, fingerprint reuse, stats, compare, and charts
- Multi-phase campaigns that pin winning knobs into later phases
- Preflight on every CellRun before launch; CellRun owns repeats/retries; resume after cancel or fail
- Optional coordinator drives ablations/campaigns; workers claim single CellRun attempts, run locally, and push to one ledger

## Install

Core (local CellRun / Ablation / Campaign; no charts, no distributed):

```bash
pip install "bench-run @ git+https://github.com/Dev-DanielR/bench-run.git"
```

Extras:

| Extra | Adds | Needed for |
|---|---|---|
| `figures` | matplotlib | Ablation PNG charts |
| `coord` | httpx, starlette, uvicorn, python-multipart | `--role coordinator` / `--role worker` |
| `mcp` | mcp | Project-scoped MCP server (`python -m bench_run.mcp`) |
| `dev` | pytest + figures, coord, mcp | Contributors / full test suite |

```bash
pip install "bench-run[figures] @ git+https://github.com/Dev-DanielR/bench-run.git"
pip install "bench-run[figures,coord] @ git+https://github.com/Dev-DanielR/bench-run.git"
```

From a clone:

```bash
pip install -e ".[dev]"
```

Console entry (optional; usually you keep a project `run.py`):

```bash
bench-run --runner my_pkg.run:main --config baseline
```

## Use as a sidecar

bench-run is a side harness next to your app. Product CLIs, web servers, and scripts stay separate; the sidecar only wraps app code for experiments.

Recommended layout (hidden sidecar under the app root):

```text
my_app/
  myapp/                      # your library / domain
  cli.py | web/ | …           # product entrypoints
  .bench-run/                 # experiment sidecar (auto-discovered)
    run.py                    # thin wrapper → main(runner)
    configs/
      cell/baseline.toml
    results/                  # created at runtime
                              # + _index/ locally; + _coordinator/ when distributed
```

Workspace root resolution:

1. `BENCH_RUN_ROOT` if set
2. else `cwd/.bench-run` when that directory exists
3. else `cwd`

So from `my_app/` you can run without exporting the env var:

```bash
cd my_app
python .bench-run/run.py --config baseline.toml
```

```python
# .bench-run/run.py
from bench_run import CellRun, main
from myapp import baseline  # your code

def runner(run: CellRun) -> None:
    accuracy = baseline.run(seed=int(run.params.get("seed", 0)))
    run.add_metric("accuracy", accuracy)

if __name__ == "__main__":
    raise SystemExit(main(runner))
```

```toml
# .bench-run/configs/cell/baseline.toml
[cell]
name = "baseline"

[params]
seed = 0
```

**Importing your app code.** `python .bench-run/run.py` puts `.bench-run/` on `sys.path`, not the app root, so `from myapp import ...` fails with `ModuleNotFoundError` unless your app is importable. Either install it (`pip install -e .` from `my_app/`, needs a `pyproject.toml`), or add the app root at the top of `run.py`:

```python
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # my_app/
```

**Seeds across repeats.** Repeats reuse the same config, so a fixed `seed` param gives identical results (std 0). Derive the seed from the repeat index, see [Runner seeds across repeats](docs/api.md#runner-seeds-across-repeats). Local CLI cell configs honour `[cell].repeats` via `CellRun.execute`.

**Code identity.** Runner and app code are not part of the fingerprint unless you set `--code-ref` or `BENCH_RUN_CODE_REF` (e.g. a git commit or dirty-tree hash). Bump it when you change the runner so reuse does not return stale metrics.

```bash
python .bench-run/run.py --config factor_a.toml          # needs figures extra for PNGs
python .bench-run/run.py --resume results/ablation/<stamp>_factor_a
python .bench-run/run.py --role coordinator --config lab.toml --config factor_a.toml   # needs coord
python .bench-run/run.py --role worker --config lab.toml
```

Or drive layers in code (local):

```python
with CellRun("baseline.toml") as run:
    run.preflight()
    runner(run)

# Or let CellRun own repeats/retries:
# CellRun("baseline.toml", repeats=3).execute(runner)

with AblationRun("factor_a.toml") as ablation:
    ablation.execute(runner)

with CampaignRun("phased.toml") as campaign:
    campaign.execute(runner)
```

## Examples

In-repo demos use a **flat** workspace (example folder = root: `configs/`, `results/`), not `.bench-run/`:

```bash
pip install -e ".[dev]"
cd examples/01_cell
python run.py --config baseline.toml
```

Walk through [`examples/`](examples/) (cell → ablation → campaign → matrix → failure modes → halt/resume → distributed → MCP → improve-loop).

## MCP

Optional project-scoped control plane (one process per workspace): drive local runs as background jobs, inspect/compare `results/`, talk to a coordinator. See [docs/mcp.md](docs/mcp.md).

```bash
pip install -e ".[mcp]"
python -m bench_run.mcp --bind 127.0.0.1:8877
# register agent skills with your host (guide + improve loop):
python -m bench_run.skills install --user
```

See [docs/skills.md](docs/skills.md) and [`bench_run/data/skills/`](bench_run/data/skills/README.md).

## Docs

| Doc | Contents |
|---|---|
| [Changelog](CHANGELOG.md) | Version history |
| [Concepts](docs/concepts.md) | Hierarchy, runner contract, Ledger / Collector / Persistence, behavior |
| [Layout](docs/layout.md) | On-disk layout, `_index` / `_coordinator` / `_mcp`, artifact overview |
| [Artifacts](docs/artifacts.md) | JSON schemas, status enums, figures naming |
| [Lifecycle](docs/lifecycle.md) | Preflight, execute/resume, fingerprint, handoff |
| [Ledger](docs/ledger.md) | Orchestration protocol, cell package, REST, claims |
| [Persistence](docs/persistence.md) | Agnostic byte store |
| [Collector](docs/collector.md) | Telemetry: log, progress, metrics |
| [MCP](docs/mcp.md) | Project-scoped MCP server (jobs, inspect, coord) |
| [Skills](docs/skills.md) | Agent skills: MCP guide + improve loop; install CLI |
| [Improve loop](docs/improve-loop.md) | Hardening checklist for unattended improve loops |
| [Security](docs/security.md) | Threat model, secrets, operator hardening |
| [Config](docs/config.md) | Cell / ablation / campaign / matrix TOML schemas |
| [API](docs/api.md) | Public symbols and usage |
| [CLI](docs/cli.md) | Argv, roles, examples |
| [Execution](docs/execution.md) | Coordinator + workers overview |
| [Package](docs/package.md) | Module layout and dependencies |
| [CI](docs/ci.md) | Local scripts, pre-push hook, optional GitHub Actions |
| [Limitations](docs/limitations.md) | Limits and roadmap |
