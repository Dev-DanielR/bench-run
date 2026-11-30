# 01 — Single CellRun

Teaches the smallest useful project: attach a `runner`, call `main(runner)`, drive one cell TOML config.

## Files

| Path | Role |
|---|---|
| `run.py` | Entrypoint; wraps [`project.baseline`](../project/baseline.py) |
| `../project/baseline.py` | Plain cell: score + note text |
| `configs/cell/baseline.toml` | Experiment knobs under `[cell]` / `[params]` |

## Run

```bash
cd examples/01_cell
python run.py --config baseline.toml
```

## What to inspect

Under `results/cell/<stamp>_baseline/`:

- `config.toml` — snapshot of the experiment config
- `metadata.json` — id, status, timestamps
- `metrics.json` — `accuracy` from the runner
- `output/note.txt` — file written via `output_path`
- `log.txt` — cell log

## Docs

[API](../../docs/api.md) · [Config — Cell](../../docs/config.md#cell) · [CLI](../../docs/cli.md)
