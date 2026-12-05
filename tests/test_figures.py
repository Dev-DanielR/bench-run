"""Structural tests for figure options, delta bars, and campaign summary."""

from __future__ import annotations

import pytest

pytest.importorskip("matplotlib")

from bench_run.reporting.figures import (
    FigureOptions,
    figure_filename,
    render_ablation_figures,
    render_campaign_summary,
    resolve_figure_options,
)


def _sample_compare() -> dict:
    return {
        "baseline_cell": "base",
        "metrics": ["accuracy"],
        "cells": {
            "base": {"accuracy": {"mean": 0.5, "std": 0.01, "delta": 0.0}},
            "on": {"accuracy": {"mean": 0.8, "std": 0.02, "delta": 0.3}},
            "off": {"accuracy": {"mean": 0.4, "std": 0.01, "delta": -0.1}},
        },
    }


def test_resolve_defaults_and_flat_metrics_alias():
    opts = resolve_figure_options(None, flat_metrics=["accuracy"])
    assert opts.metrics == ["accuracy"]
    assert opts.style == "bar"
    assert opts.highlight_baseline is True
    assert opts.show_delta is True
    assert opts.dpi == 120
    assert opts.formats == ["png"]
    assert opts.summary is False


def test_resolve_nested_figures_table():
    opts = resolve_figure_options(
        {
            "metrics": ["loss"],
            "style": "delta",
            "dpi": 150,
            "formats": ["png", "svg"],
            "figsize": [8, 3],
            "summary": True,
        }
    )
    assert opts.metrics == ["loss"]
    assert opts.style == "delta"
    assert opts.dpi == 150
    assert opts.formats == ["png", "svg"]
    assert opts.figsize == (8.0, 3.0)
    assert opts.summary is True


def test_figure_filename_png_and_svg():
    assert figure_filename("accuracy") == "accuracy.png"
    assert figure_filename("accuracy.png") == "accuracy.png"
    assert figure_filename("accuracy.svg") == "accuracy.svg"


def test_ablation_renders_png_with_delta_defaults():
    figs = render_ablation_figures(_sample_compare())
    names = [n for n, _ in figs]
    assert names == ["accuracy.png"]
    assert all(len(b) > 100 for _, b in figs)


def test_ablation_box_and_bar_types():
    opts = FigureOptions(types=["bar", "box"], metrics=["accuracy"], formats=["png"])
    cell_metrics = {
        "base": [{"accuracy": 0.5}, {"accuracy": 0.55}],
        "on": [{"accuracy": 0.8}, {"accuracy": 0.82}],
        "off": [{"accuracy": 0.4}, {"accuracy": 0.38}],
    }
    figs = render_ablation_figures(_sample_compare(), opts, cell_metrics=cell_metrics)
    names = sorted(n for n, _ in figs)
    assert "accuracy_bar.png" in names or "accuracy.png" in names
    assert any("box" in n for n in names)


def test_roc_and_confusion_kinds():
    compare = {
        "baseline_cell": "c",
        "metrics": ["roc", "cm"],
        "cells": {
            "c": {
                "roc": {
                    "kind": "roc",
                    "n": 1,
                    "n_missing": 0,
                    "values": [{"kind": "roc", "fpr": [0, 1], "tpr": [0, 1], "auc": 0.5}],
                },
                "cm": {
                    "kind": "confusion",
                    "n": 1,
                    "n_missing": 0,
                    "values": [
                        {"kind": "confusion", "labels": ["a", "b"], "matrix": [[1, 0], [0, 1]]}
                    ],
                },
            }
        },
    }
    opts = FigureOptions(types=["roc", "confusion"], metrics=["roc", "cm"], formats=["png"])
    figs = render_ablation_figures(compare, opts)
    names = sorted(n for n, _ in figs)
    assert any("roc" in n for n in names)
    assert any("confusion" in n or "cm" in n for n in names)


def test_ablation_formats_svg_and_delta_style():
    opts = FigureOptions(style="delta", formats=["png", "svg"], dpi=100)
    figs = render_ablation_figures(_sample_compare(), opts)
    names = sorted(n for n, _ in figs)
    assert names == ["accuracy.png", "accuracy.svg"]


def test_ablation_barh():
    opts = FigureOptions(style="barh")
    figs = render_ablation_figures(_sample_compare(), opts)
    assert len(figs) == 1
    assert figs[0][0] == "accuracy.png"


def test_campaign_summary_emits_summary_png():
    winners = {
        "phases": {
            "1": {
                "cell_id": "a",
                "metric": "accuracy",
                "direction": "max",
                "value": 0.9,
                "ablation_id": "x",
            },
            "2": {
                "cell_id": "b",
                "metric": "accuracy",
                "direction": "max",
                "value": 0.95,
                "ablation_id": "y",
            },
        }
    }
    figs = render_campaign_summary(winners, FigureOptions(summary=True))
    assert len(figs) == 1
    assert figs[0][0] == "summary.png"
    assert len(figs[0][1]) > 100


def test_campaign_summary_empty_without_values():
    assert render_campaign_summary({"phases": {}}) == []
    assert render_campaign_summary({"phases": {"1": {"cell_id": "a", "value": None}}}) == []
