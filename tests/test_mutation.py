"""Mutation validate + path jail."""

from __future__ import annotations

from bench_run.fs import resolve_under_root
from bench_run.mcp.mutation import validate_mutation


def test_resolve_under_root_ok(tmp_path):
    (tmp_path / "configs").mkdir()
    p = resolve_under_root(tmp_path, "configs")
    assert p == (tmp_path / "configs").resolve()


def test_resolve_under_root_escape(tmp_path):
    import pytest

    with pytest.raises(ValueError):
        resolve_under_root(tmp_path, "../outside")


def test_validate_mutation_allow_and_reject(tmp_path):
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "cell.toml").write_text("[cell]\nname='x'\n", encoding="utf-8")
    (tmp_path / "secret.py").write_text("x=1\n", encoding="utf-8")

    ok = validate_mutation(tmp_path, ["configs/cell.toml"], compile_check=False)
    assert ok["ok"] is True

    bad = validate_mutation(tmp_path, ["secret.py"], compile_check=False)
    assert bad["ok"] is False
    assert any("allow list" in e for e in bad["errors"])

    esc = validate_mutation(tmp_path, ["../x"], compile_check=False)
    assert esc["ok"] is False
