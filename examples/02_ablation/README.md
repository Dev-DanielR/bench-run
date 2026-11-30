# 02 — Ablation

Teaches a two-cell ablation with repeats: fingerprint reuse, `stats.json`, `compare.json`, and figures.

## Files

| Path | Role |
|---|---|
| `run.py` | Maps `cell_id` `on`/`off` → [`project.on`](../project/on.py) / [`project.off`](../project/off.py) |
| `../project/on.py` / `off.py` | Plain cells (scores + mode string) |
| `configs/cell/on.toml` | Cell “on” config |
| `configs/cell/off.toml` | Cell “off” config |
| `configs/ablation/factor_a.toml` | Cells, repeats, baseline, figure metrics |

## Run

```bash
cd examples/02_ablation
python run.py --config factor_a.toml
```

Distributed form: [07_distributed](../07_distributed/) with `--config factor_a.toml`.

## What to inspect

Under `results/ablation/<stamp>_factor_a/`:

- `manifest.json` — per-cell status and completed run ids
- `stats.json` — mean±std of `accuracy` per cell (`n` = repeats)
- `compare.json` — ablation vs `baseline_cell`
- `figures/accuracy.png` — bar chart (requires `bench-run[figures]`)
- nested cell dirs under the ledger’s cell results for each repeat

Re-run the same command: completed fingerprints are reused when params match.

## Docs

[Concepts](../../docs/concepts.md) · [Config — Ablation](../../docs/config.md#ablation) · [Artifacts](../../docs/artifacts.md)
