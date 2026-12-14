# Config schemas

Workspace root: `BENCH_RUN_ROOT` if set; else `cwd/.bench-run` when that directory exists; else process cwd. All relative paths in configs resolve from that root. Configs live under `configs/{cell,ablation,campaign,matrix,execution,reporting}/`. A missing stem error names the resolved root, its origin, and the directories searched.

## Reporting — `configs/reporting/`

Shared stats/figures definitions (not an experiment kind; not launchable via `--config` alone). Ablation/matrix reference them with `reporting = "<stem|path>"`. The merged definition is sealed as `reporting.toml` in the result dir so `bench-run stats|figures` matches lifecycle.

```toml
# configs/reporting/default.toml
[stats]
fields = ["all"]
bootstrap = 0
bootstrap_seed = 0
# missing_values = { steps_to_val_acc_99 = -1 }  # treat sentinel as missing at stats time
# exclude = ["seed", "final_step"]               # omit identifier-like metrics from means
# metrics = ["accuracy", "loss"]                 # if set, only these keys enter stats

[figures]
metrics = ["accuracy"]
types = ["bar"]
error = "std"
show_value = true
show_n = true
```

Inline `[ablation.stats]` / `[ablation.figures]` (and the matrix twins) override the file. Structured metric kinds (`confusion`, `roc`, `series`, `heatmap`, `histogram`, `pie`) are dicts under `metrics.cell` with a `kind` field — see [artifacts.md](artifacts.md).

## CellRun — `configs/cell/`
<a id="cell"></a>

```toml
[cell]
name = "baseline"                 # required unless CellRun(..., name=) is passed
# fingerprint_keys = []           # optional; subset of params keys included in fingerprint
# handoff_artifacts = []          # optional; output stems eligible for pin / campaign handoff
# repeats = 1                     # optional; CellRun.execute / local CLI cell drive (ablation/campaign may override)
# max_failures = 1                # optional; default = repeats when omitted

[data]
# root = "data/my_dataset"        # optional; if set, path must exist at preflight

[params]
# free-form experiment knobs
```

| Key | Default | Notes |
|---|---|---|
| `cell.name` | — | Required in TOML unless constructor `name=` supplied |
| `cell.fingerprint_keys` | `[]` | Params keys folded into fingerprint payload |
| `cell.handoff_artifacts` | `[]` | Stems the runner may `pin_artifact`; campaign may promote them |
| `cell.reuse` | `on` | Archive policy: `on` (fingerprint match) \| `off` |
| `cell.tags` | `[]` | Resource tags attached to distributed CellSpecs |
| `cell.repeats` | `1` | Target completed attempts for `CellRun.execute` and the local CLI cell path (`python run.py --config cell.toml`) |
| `cell.max_failures` | `repeats` | Failed attempts allowed before cell `failed` |
| `data.root` | unset | Dataset root under workspace |
| `params.*` | `{}` | Free-form; merged with ablation overlays and campaign handoff |

On-disk result metadata uses `layer: "cell"` under `results/cell/`.

## Ablation — `configs/ablation/`

```toml
[ablation]
name = "factor_a"
repeats = 1                       # default 1
# max_failures = 1                # default = repeats when omitted
# reporting = "default"           # configs/reporting/<stem>.toml ([stats] + [figures])
# figure_metrics = ["accuracy"]   # alias for [ablation.figures].metrics
# baseline_cell = "on"            # optional; else first cell id in config order

# [ablation.stats]                # optional inline override of reporting [stats]
# bootstrap = 0

# [ablation.figures]              # optional inline override (wins over reporting file)
# metrics = ["accuracy", "loss"]
# types = ["bar"]                 # bar | box | hist | line | scatter | pie | heatmap | confusion | roc
# style = "bar"                   # bar | barh | delta
# error = "std"                   # none | std | sem | ci95 | ci99
# show_value = true
# show_n = true
# highlight_baseline = true
# show_delta = true
# dpi = 120
# figsize = "auto"                # or [width, height]
# formats = ["png"]               # png and/or svg

[[ablation.cells]]
id = "on"
config = "baseline.toml"
# params = { seed = 1 }           # optional overlay dict merged onto run params

[[ablation.cells]]
id = "off"
config = "ablation_off.toml"
```

| Key | Default | Notes |
|---|---|---|
| `ablation.name` | — | Required |
| `ablation.repeats` | `1` | Passed into each cell’s `CellRun` as the repeats target |
| `ablation.max_failures` | `repeats` | Passed into each cell’s `CellRun`; cell fails when exhausted |
| `ablation.reporting` | — | Stem or path under `configs/reporting/`; sealed as result `reporting.toml` |
| `ablation.stats.*` | library defaults | Inline override of reporting `[stats]` (fields, bootstrap, …) |
| `ablation.figure_metrics` | `[]` | Alias for `[ablation.figures].metrics`; empty → built-in preference list |
| `ablation.figures.*` | see below | Nested figure knobs (optional; override reporting file) |
| `ablation.baseline_cell` | first cell id | Used by `compare.json` |
| `ablation.reuse` | `on` | Archive policy for child cells |
| `ablation.tags` | `[]` | Default resource tags for child CellSpecs (cell overlay wins) |
| `ablation.cells[].id` | — | Required unique cell id |
| `ablation.cells[].config` | — | Cell config path or stem |
| `ablation.cells[].params` | `{}` | Overlay merged onto the child cell's `[params]` |

Campaign-driven ablations: use the child ablation's `max_failures`, unless `[campaign].max_failures` is set (then that override applies).

## Campaign — `configs/campaign/`

```toml
[campaign]
name = "phased"
repeats = 5                       # applied to child ablations when driving a phase
# max_failures = 5                # optional override of child ablation max_failures
continue_on_fail = false
# [campaign.figures]
# summary = true                  # write figures/summary.png from winners.json

[[campaign.phases]]
id = 1                            # int or string
name = "stage_a"
ablation = "factor_a.toml"
winner_metric = "accuracy"
winner_direction = "max"          # default "max"
handoff_keys = ["mode_a"]
# handoff_outputs = ["model"]     # copy stage files from winner output/ (or {stem, from})
# winner_cell = "on"              # optional force-select; alias: force_cell
# force_cell = "on"               # same as winner_cell; both supported, identical meaning
```

| Key | Default | Notes |
|---|---|---|
| `campaign.name` | — | Required |
| `campaign.repeats` | — | When driving a phase, overrides the child ablation's `repeats` |
| `campaign.max_failures` | unset | When set, overrides the child ablation's `max_failures` |
| `campaign.continue_on_fail` | `false` | If true, continue later phases after a failed phase; preflight cancel still halts |
| `campaign.reuse` | `on` | Archive policy passed to child ablations |
| `campaign.tags` | `[]` | Resource tags passed to child ablations / CellSpecs |
| `campaign.figures.summary` / `enabled` | `false` | When true, write `figures/summary.png` from `winners.json` |
| `campaign.figures.*` | same knobs as ablation | `dpi`, `formats`, etc. for the summary plot |
| `phases[].id` | — | Int or string phase id |
| `phases[].name` | — | Display name |
| `phases[].ablation` | — | Ablation config path or stem |
| `phases[].winner_metric` | — | Metric key from stats / run scalars |
| `phases[].winner_direction` | `"max"` | `"max"` or `"min"` |
| `phases[].handoff_keys` | `[]` | Param keys copied from winner into cumulative handoff |
| `phases[].handoff_outputs` | `[]` | Declared stage outputs to copy (string stem → `output/<stem>`, or `{stem, from}`) |
| `phases[].winner_cell` / `force_cell` | unset | Force the winner cell; both keys are aliases of each other |

## Matrix — `configs/matrix/`

Cartesian dual of campaign: same phase vectors, every cell combination as a path with per-path handoff and prefix DAG reuse. No `winner_*` keys.

```toml
[matrix]
name = "grid"
repeats = 1
# max_failures = 1
# figure_metrics = ["accuracy"]   # alias for [matrix.figures].metrics
# [matrix.figures]                # same knobs as [ablation.figures]

[[matrix.phases]]
id = 1
name = "stage_a"
ablation = "factor_a.toml"
handoff_keys = ["mode_a"]
# handoff_outputs = ["model"]

[[matrix.phases]]
id = 2
name = "stage_b"
ablation = "factor_b.toml"
handoff_keys = ["mode_a"]
```

| Key | Default | Notes |
|---|---|---|
| `matrix.name` | — | Required |
| `matrix.repeats` | `1` | Applied to every DAG node `CellRun` |
| `matrix.max_failures` | `repeats` | Per-node failure cap |
| `matrix.figure_metrics` | `[]` | Alias for `[matrix.figures].metrics` |
| `matrix.figures.*` | see ablation | Path-level figures from tip-cell metrics |
| `matrix.reuse` | `on` | Archive policy for DAG nodes |
| `matrix.tags` | `[]` | Default resource tags for node CellSpecs (cell overlay wins) |
| `phases[].id` | — | Int or string phase id |
| `phases[].name` | — | Display name |
| `phases[].ablation` | — | Ablation config used as a **cell vector** only |
| `phases[].handoff_keys` | `[]` | Param keys copied from a completed node into outbound handoff |
| `phases[].handoff_outputs` | `[]` | Declared stage outputs to copy (string stem → `output/<stem>`, or `{stem, from}`) |

Failed/cancelled nodes prune their descendants; sibling branches keep running. Distributed MatrixRun drive is not in v1.

## Execution — `configs/execution/`

```toml
[coordinator]
name = "lab_cluster"
bind = "127.0.0.1:8443"           # host:port; non-loopback requires auth bearer
# data_dir = "results/_coordinator"   # default
# auth = { token_env = "BENCH_RUN_TOKEN" }
# uvicorn_workers = 1             # always 1: driver is in-process
# lease_scan_s = 10               # reclaim expired leases

[worker]
url = "https://coordinator.example:8443"
# auth = { token_env = "BENCH_RUN_TOKEN" }

[worker.claim]
poll_s = 2.0
lease_s = 300
heartbeat_fraction = 3            # heartbeat every lease_s / 3
# ablation_ids = []                 # optional claim filters
# campaign_ids = []
# matrix_ids = []
# config_stems = []
```

| Key | Default | Notes |
|---|---|---|
| `coordinator.bind` | — | `host:port` listen address; non-loopback host **requires** `auth` bearer |
| `coordinator.data_dir` | `results/_coordinator` | Server-side ledger store root |
| `coordinator.auth.token_env` | unset | Env var holding shared bearer token |
| `coordinator.uvicorn_workers` | `1` | Single process; ablation/campaign/matrix driver lives in-process |
| `coordinator.lease_scan_s` | `10` | How often the server re-queues expired claims |
| `worker.url` | — | Coordinator base URL |
| `worker.auth.token_env` | unset | Same token scheme as coordinator |
| `worker.claim.poll_s` | `2.0` | Idle poll interval seconds |
| `worker.claim.lease_s` | `300` | Claim lease duration seconds |
| `worker.claim.heartbeat_fraction` | `3` | Heartbeat period = `lease_s / heartbeat_fraction` |
| `worker.claim.ablation_ids` | unset | Optional filter: only claim these ablation ids |
| `worker.claim.campaign_ids` | unset | Optional filter: only claim these campaign ids |
| `worker.claim.matrix_ids` | unset | Optional filter: only claim these matrix ids |
| `worker.claim.config_stems` | unset | Optional filter: only claim these run config stems |

See [Distributed execution](execution.md).
