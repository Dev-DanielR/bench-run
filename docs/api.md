# API

```python
from bench_run import CellRun, AblationRun, CampaignRun, main, PreflightCancel

def runner(run: CellRun) -> None:
    run.add_metric("accuracy", 0.8)

with CellRun("baseline.toml") as run:
    run.preflight()
    runner(run)

# CellRun owns repeats/retries (also used by AblationRun per cell):
CellRun("baseline.toml", repeats=3).execute(runner)

with AblationRun("factor_a.toml") as ablation:
    ablation.execute(runner)   # per cell → CellRun.execute → stats/compare → figures

with CampaignRun("phased.toml") as campaign:
    campaign.execute(runner)

# Resume an incomplete campaign directory
CampaignRun.resume("results/campaign/<stamp>_phased").execute(runner)

# CLI: local drive, coordinator drive, or worker claim-loop — same runner
if __name__ == "__main__":
    raise SystemExit(main(runner))
```

Workspace root: `BENCH_RUN_ROOT` if set; else `cwd/.bench-run` when that directory exists; else `cwd`. Configs and results live directly under that root.


## `CellRun`

### Constructor

```python
CellRun(
    config: str | Path | dict,
    *,
    name: str | None = None,
    log_to_console: bool = True,
    tty_bar: bool | None = None,
    ledger: Ledger | None = None,
    collector: Collector | None = None,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
    parent: dict | None = None,
    params_overlay: dict | None = None,
    handoff_artifacts: dict[str, Path] | None = None,
    fingerprint: str | None = None,
    repeats: int | None = None,
    max_failures: int | None = None,
)
```

| Param | Notes |
|---|---|
| `config` | Path, stem, or already-loaded dict |
| `name` | Overrides `[cell].name` when set |
| `log_to_console` / `tty_bar` | Used when `collector` is omitted (builds `LocalCollector`) |
| `ledger` | Orchestration; default `LocalFsLedger` |
| `collector` | Telemetry; default `LocalCollector` |
| `preflight_hook` | Optional; return `False` or raise `PreflightCancel` to cancel |
| `parent` | Parent ablation/campaign linkage written into metadata |
| `params_overlay` | Merged onto `[params]` (ablation cell / handoff) |
| `handoff_artifacts` | Stem → Path map materialized for this run |
| `fingerprint` | Precomputed fingerprint when known (e.g. from `CellSpec`) |
| `config_stem` | Stem recorded in `metadata.config_stem` for dict configs (default: `name`). Layers and `execute()` pass the config *file* stem so metadata matches the stem that was hashed; it does not change the fingerprint |
| `repeats` | Target completed attempts; default from `[cell].repeats` or `1` |
| `max_failures` | Failed attempts allowed; default from `[cell].max_failures` or `repeats` |

### Properties

| Property | Type | Notes |
|---|---|---|
| `id` | `str` | Stamp id `YYYYMMDD_HHMMSS_<stem>` |
| `dir` | `Path` | Attempt result directory |
| `status` | `str` | `running` \| `complete` \| `failed` \| `cancelled` |
| `params` | `dict` | Resolved params after overlays / handoff |
| `handoff_artifacts` | `dict[str, Path]` | Stem → path under `cell_dir/handoff/` (and pins) |
| `fingerprint` | `str` | `sha256:…` of canonical fingerprint payload |
| `repeats` / `max_failures` | `int` | Owned shortfall targets |

### Methods

| Method | Notes |
|---|---|
| `preflight()` | Structural `check_config` + optional `preflight_hook`; cancel → `PreflightCancel` / status `cancelled` |
| `check_config()` | Structural defaults; overridable |
| `execute(runner, …)` | Owns reuse + shortfall loop until `repeats` or `max_failures`; returns cell state dict |
| `fill_reuse(cell_state)` | Fill completed ids from fingerprint matches |
| `enqueue_shortfall(cell_state, …)` | Distributed: enqueue one `CellSpec` per remaining attempt |
| `add_metric(key, value)` | Write into `metrics.cell`; use `None` for censored / not-reached values (stats omit them from mean/std and record `n_missing`). Avoid numeric sentinels such as `-1` (or declare them via reporting `missing_values`) |
| `add_item_metric(item_id, key, value)` | Write into `metrics.items[item_id]` |
| `add_item_metrics(item_id, mapping)` | Bulk item metrics |
| `get_metrics()` | Current metrics dict |
| `progress(step, total=None, *, log=False, rate=None, eta_s=None, elapsed=None, **extra)` | Write `progress.json` (step/total/fraction/rate/eta) for `bench-run results status`. Does not append to `log.txt` unless `log=True`. Pass `elapsed` to derive `rate`/`eta_s`. |
| `set_env({…})` | Merge app keys into `metadata.env` (e.g. `torch_threads`) alongside python/platform/`cpu_count` and thread env vars |
| `write_to_log(msg)` | Append to run log |
| `output_path(*parts)` | Path under `run_dir/output/` |
| `write_output(name, data)` | Write bytes/text under `output/` |
| `pin_artifact(stem, path)` | Record pin in `metadata.pins` (path relative to run dir) |
| `complete()` | Mark complete; flush artifacts |
| `fail(exc=None)` | Mark failed |
| `__enter__` / `__exit__` | Single-attempt context manager; `__exit__` finalizes if still `running` |

On finalize the harness sets `cpu_s` unless the runner already wrote that key, and always records heartbeat `paused_s` / `active_s` (and harness `wall_s` when the runner did not set `wall_s`) into `metrics.cell` and metadata. `cpu_s` is process CPU seconds via `time.process_time()` **across threads** (can exceed active wall when torch/BLAS uses multiple threads). For `CellRun.resume`, `cpu_s`/`wall_s` cover only the resumed segment. Prefer `cpu_s` and `active_s` for compute cost; runner-defined `wall_s` may include OS suspend. `results show` notes `paused` when `paused_s` is a large fraction of wall, and `threaded` when `cpu_s/active_s` ≫ 1. Timestamps use millisecond UTC.

### Runner seeds across repeats

Repeats of a cell run the same config and params, so a runner that reads a fixed `seed` produces identical metrics and a std of 0. Under `CellRun.execute` (directly, or via an ablation / campaign / matrix, local or distributed) each attempt gets `run.parent["repeat_index"]`; derive the seed from it:

```python
def runner(run: CellRun) -> None:
    repeat = int((run.parent or {}).get("repeat_index", 0))
    seed = int(run.params.get("seed", 0)) + repeat
    run.add_metric("accuracy", my_model.run(seed=seed))
```

Notes:

- `run.parent` is `None` for a bare `with CellRun(...)` attempt; the `or {}` fallback yields repeat `0`.
- `repeat_index` counts completed **and failed** attempts, so a retry after a failure gets the next index (and seed), not the failed attempt's.
- Fingerprint-reused runs keep the seed they originally ran with. Params are fingerprinted, so keep `seed` as the base seed and add the repeat in the runner as above, rather than writing per-repeat seeds into params.

### `PreflightCancel`

Exception raised (or signaled via hook returning `False`) to cancel an attempt before the runner body. Does not count as a runtime failure.

## `AblationRun`

### Constructor

```python
AblationRun(
    config: str | Path | dict,
    *,
    name: str | None = None,
    cell_ids: list[str] | None = None,
    ledger: Ledger | None = None,
    collector: Collector | None = None,
    repeats: int | None = None,
    max_failures: int | None = None,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
)
```

| Param | Notes |
|---|---|
| `cell_ids` | Optional filter; only these cells run |
| `repeats` / `max_failures` | Defaults for each cell’s `CellRun` (campaign drive may override) |
| `preflight_hook` | Forwarded to every cell `CellRun` |

### Methods

| Method | Notes |
|---|---|
| `execute(runner)` | Per cell → `CellRun.execute` (reuse/shortfall) → stats/compare → figures. Locally calls `runner`; on coordinator uses `CellRun.enqueue_shortfall` |
| `resume(cls, dir)` | Classmethod: reopen ablation result dir and continue shortfall |
| `compare()` | Rebuild `compare.json` and `figures/` from existing `stats.json` |

## `CampaignRun`

### Constructor

```python
CampaignRun(
    config: str | Path | dict,
    *,
    name: str | None = None,
    phase_ids: list[int | str] | None = None,
    ledger: Ledger | None = None,
    collector: Collector | None = None,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
)
```

| Param | Notes |
|---|---|
| `phase_ids` | Optional filter; only these phases run (others `skipped`) |
| `preflight_hook` | Forwarded to child ablations / cell `CellRun`s |

### Methods

| Method | Notes |
|---|---|
| `execute(runner)` | Phase loop: apply handoff → drive child ablation → `select_winner` → merge handoff |
| `resume(cls, dir)` | Classmethod: reopen campaign dir; restore `handoff.json`; skip ok phases |
| `select_winner(...)` | Internal: pick winner cell from stats (or `winner_cell` / `force_cell`) |

## `main`

```python
main(
    runner: Callable[[CellRun], None],
    argv: list[str] | None = None,
    *,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
) -> int
```

Parses argv and runs local drive, coordinator serve(+drive), or worker claim loop. See [CLI](cli.md).

`preflight_hook` is applied on every `CellRun` the local driver or worker constructs. Coordinators enqueue only; pass the same hook on worker processes.

| Exit code | Meaning |
|---|---|
| `0` | Success |
| `1` | Usage / config error |
| `2` | Cell / ablation / campaign / matrix failed |
| `3` | Cancelled (preflight) |
| `4` | Network / ledger error |

## Path helpers

| Symbol | Behavior |
|---|---|
| `resolve_config_path(name)` | Bare stem → `configs/cell/<stem>.toml`; absolute/relative paths unchanged if they exist |
| `resolve_ablation_config_path(name)` | Same under `configs/ablation/` |
| `resolve_campaign_config_path(name)` | Same under `configs/campaign/` |

Related: [Concepts](concepts.md), [Lifecycle](lifecycle.md), [Artifacts](artifacts.md), [Package](package.md).
