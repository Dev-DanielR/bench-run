# 07 — Distributed (coordinator + worker)

Same experiments as [02_ablation](../02_ablation/), [03_campaign](../03_campaign/), and [04_matrix](../04_matrix/), driven by a coordinator while workers claim individual cell attempts. The **runner body matches those local demos**; only the execution topology changes.

## Files

| Path | Role |
|---|---|
| `run.py` | Dispatches ablation (`on`/`off`) or phased (`cell1a`…`cell2b`) cells |
| `../project/*` | Shared plain cells |
| `configs/ablation/factor_a.toml` | Ablation study (same as 02) |
| `configs/campaign/phased.toml` | Campaign (same as 03) |
| `configs/matrix/grid.toml` | Matrix product (same as 04) |
| `configs/execution/lab.toml` | `[coordinator]` + `[worker]` on localhost |

## Run (two terminals)

Pick one experiment config. Coordinator drives the layer; workers stay claim-only.

```bash
cd examples/07_distributed

# Terminal 1 — ledger + drive; exits when the experiment is terminal
python run.py --role coordinator --config lab.toml --config factor_a.toml --until-done
# or: --config phased.toml
# or: --config grid.toml

# Terminal 2 — claim loop; exits after idle empty polls (or if coordinator goes down)
python run.py --role worker --config lab.toml --until-done
```

Omit `--until-done` to keep forever-serve / forever-claim (Ctrl+C to stop).

## What to inspect

- Coordinator store under `results/_coordinator/` (cells, ablations/campaigns/matrices, manifests, stats, figures)
- Layer `log.txt` under the matching `_coordinator/<layer>/<id>/` for progress lines
- Workers never call `AblationRun` / `CampaignRun` / `MatrixRun.execute`; they only claim `CellSpec`s
- Matrix uses wave enqueue (ready frontier → wait → expand children)

## Notes

- `lab.toml` binds `127.0.0.1:8765` with no auth (open). Change the port if busy.
- Same experiment `--config` locally (omit `--role`) is the zero-network path.
- For matrix claims, logical cell id is `parent.phase_cell_id` (queue `cell_id` is the DAG node id).

## Docs

[Execution](../../docs/execution.md) · [CLI](../../docs/cli.md) · [Ledger](../../docs/ledger.md)
