# 04_matrix — cartesian phase paths

`MatrixRun` is the dual of `CampaignRun` (`03_campaign`):

| | Campaign | Matrix |
|---|---|---|
| Phases | Ordered ablation vectors | Same |
| Between phases | Pick winner + handoff | Every cell combo + per-path handoff |
| Work | One path | `∏ \|cells\|` paths with prefix DAG reuse |

```bash
cd examples/04_matrix
python run.py --config grid
```

Expect 4 paths (`a+a`, `a+b`, `b+a`, `b+b`), 6 DAG nodes (2 phase-1 + 4 phase-2), `results/matrix/…/paths.json`, and path-level `stats.json` / `compare.json`.

Distributed form of this study: [07_distributed](../07_distributed/) with `--config grid.toml`.
