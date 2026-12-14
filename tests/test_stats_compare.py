"""Missing / censored metrics in stats and compare."""

from __future__ import annotations

from bench_run.reporting.compare import build_compare
from bench_run.reporting.stats import build_stats


def test_build_stats_skips_null_and_reports_n_missing():
    stats = build_stats(
        {
            "tf0.3": [
                {"steps_to_val_acc_99": 9950, "final_val_acc": 0.998},
                {"steps_to_val_acc_99": None, "final_val_acc": 0.084},
                {"steps_to_val_acc_99": None, "final_val_acc": 0.047},
            ]
        }
    )
    cell = stats["cells"]["tf0.3"]
    assert cell["n"] == 3
    steps = cell["steps_to_val_acc_99"]
    assert steps["n"] == 1
    assert steps["n_missing"] == 2
    assert steps["mean"] == 9950
    assert steps["std"] is None
    assert steps["sem"] is None
    assert steps["censored"] is True
    acc = cell["final_val_acc"]
    assert acc["n"] == 3
    assert acc["n_missing"] == 0
    assert "censored" not in acc


def test_build_stats_all_missing_omits_mean():
    stats = build_stats({"c": [{"x": None}, {"x": None}]})
    x = stats["cells"]["c"]["x"]
    assert x["n"] == 0
    assert x["n_missing"] == 2
    assert x["reached_fraction"] == 0.0
    assert "mean" not in x


def test_build_stats_missing_values_sentinel():
    from bench_run.reporting.options import StatsOptions

    stats = build_stats(
        {
            "wd0": [
                {"steps_to_val_acc_99": -1},
                {"steps_to_val_acc_99": -1.0},
                {"steps_to_val_acc_99": -1},
            ],
            "wd0.1": [
                {"steps_to_val_acc_99": 3500},
                {"steps_to_val_acc_99": -1},
                {"steps_to_val_acc_99": 9150},
            ],
        },
        options=StatsOptions(missing_values={"steps_to_val_acc_99": -1}),
    )
    wd0 = stats["cells"]["wd0"]["steps_to_val_acc_99"]
    assert wd0["n"] == 0
    assert wd0["n_missing"] == 3
    assert wd0["reached_fraction"] == 0.0
    assert "mean" not in wd0
    wd01 = stats["cells"]["wd0.1"]["steps_to_val_acc_99"]
    assert wd01["n"] == 2
    assert wd01["n_missing"] == 1
    assert wd01["reached_fraction"] == 2 / 3
    assert wd01["mean"] == (3500 + 9150) / 2


def test_build_compare_passthrough_reached_fraction():
    from bench_run.reporting.options import StatsOptions

    stats = build_stats(
        {
            "base": [{"steps": 100}, {"steps": 200}],
            "other": [{"steps": -1}, {"steps": -1}],
        },
        options=StatsOptions(missing_values={"steps": -1}),
    )
    cmp_ = build_compare(stats, baseline_cell="base")
    other = cmp_["cells"]["other"]["steps"]
    assert other["n"] == 0
    assert other["n_missing"] == 2
    assert other["reached_fraction"] == 0.0
    assert "mean" not in other
    assert "delta" not in other


def test_build_compare_delta_uses_present_means_only():
    stats = build_stats(
        {
            "base": [
                {"steps": 100},
                {"steps": 200},
            ],
            "other": [
                {"steps": 9950},
                {"steps": None},
                {"steps": None},
            ],
        }
    )
    cmp_ = build_compare(stats, baseline_cell="base")
    other = cmp_["cells"]["other"]["steps"]
    assert other["mean"] == 9950
    assert other["n"] == 1
    assert other["n_missing"] == 2
    assert other["delta"] == 9950 - 150.0


def test_build_stats_rich_fields_and_bootstrap():
    from bench_run.reporting.options import StatsOptions

    stats = build_stats(
        {"c": [{"x": 1.0}, {"x": 2.0}, {"x": 3.0}]},
        options=StatsOptions(fields=("all",), bootstrap=20, bootstrap_seed=1),
    )
    x = stats["cells"]["c"]["x"]
    assert x["n"] == 3
    assert x["mean"] == 2.0
    assert x["min"] == 1.0
    assert x["max"] == 3.0
    assert x["median"] == 2.0
    assert "sem" in x
    assert "ci95" in x and "lo" in x["ci95"]
    assert "ci95_boot" in x


def test_build_stats_categorical_mode():
    stats = build_stats({"c": [{"label": "a"}, {"label": "a"}, {"label": "b"}]})
    lab = stats["cells"]["c"]["label"]
    assert lab["mode"] == "a"
    assert lab["counts"]["a"] == 2
    assert "mean" not in lab


def test_build_stats_structured_kind():
    payload = {"kind": "confusion", "labels": ["0", "1"], "matrix": [[1, 0], [0, 1]]}
    stats = build_stats({"c": [{"cm": payload}, {"cm": payload}]})
    cm = stats["cells"]["c"]["cm"]
    assert cm["kind"] == "confusion"
    assert cm["n"] == 2
    assert len(cm["values"]) == 2
