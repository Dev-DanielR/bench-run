"""configs/reporting resolve, merge, and seal."""

from __future__ import annotations

from pathlib import Path

import pytest

from bench_run.config import ConfigError, classify_config, dump_toml, resolve_reporting_config_path
from bench_run.reporting.options import (
    load_reporting_options,
    reporting_toml_bytes,
    seal_reporting_toml,
)


def test_resolve_reporting_stem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    d = tmp_path / "configs" / "reporting"
    d.mkdir(parents=True)
    dump_toml(
        {"stats": {"bootstrap": 10}, "figures": {"types": ["bar", "box"], "metrics": ["accuracy"]}},
        d / "default.toml",
    )
    p = resolve_reporting_config_path("default")
    assert p == (d / "default.toml").resolve()
    opts = load_reporting_options("default")
    assert opts.stats.bootstrap == 10
    assert opts.figures.types == ["bar", "box"]
    assert opts.figures.metrics == ["accuracy"]


def test_inline_overrides_reporting_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    d = tmp_path / "configs" / "reporting"
    d.mkdir(parents=True)
    dump_toml({"figures": {"types": ["bar"], "error": "std"}}, d / "base.toml")
    opts = load_reporting_options(
        "base",
        inline_figures={"error": "sem", "show_n": False},
        inline_stats={"bootstrap": 50},
    )
    assert opts.figures.error == "sem"
    assert opts.figures.show_n is False
    assert opts.figures.types == ["bar"]
    assert opts.stats.bootstrap == 50


def test_missing_ref_uses_defaults():
    opts = load_reporting_options(None)
    assert opts.figures.types == ["bar"]
    assert opts.stats.bootstrap == 0
    assert "mean" in opts.stats.fields or opts.stats.include_all_fields


def test_reporting_path_not_experiment_kind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    d = tmp_path / "configs" / "reporting"
    d.mkdir(parents=True)
    path = d / "only.toml"
    dump_toml({"stats": {}, "figures": {}}, path)
    # heuristic returns None; section classify errors (no experiment section)
    with pytest.raises(ConfigError):
        classify_config(path)


def test_seal_reporting_toml(tmp_path: Path):
    opts = load_reporting_options(None, inline_figures={"metrics": ["loss"]})
    out = tmp_path / "reporting.toml"
    seal_reporting_toml(out, opts)
    assert out.is_file()
    assert b"loss" in reporting_toml_bytes(opts)
