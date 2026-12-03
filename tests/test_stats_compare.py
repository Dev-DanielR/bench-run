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
    assert steps["std"] == 0.0
    acc = cell["final_val_acc"]
    assert acc["n"] == 3
    assert acc["n_missing"] == 0


def test_build_stats_all_missing_omits_mean():
    stats = build_stats({"c": [{"x": None}, {"x": None}]})
    x = stats["cells"]["c"]["x"]
    assert x == {"n": 0, "n_missing": 2}
    assert "mean" not in x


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
