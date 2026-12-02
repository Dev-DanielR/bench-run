"""Mutation validate + path jail."""

from __future__ import annotations

import pytest

from bench_run.fs import resolve_under_root
from bench_run.mcp.mutation import validate_mutation


def test_resolve_under_root_ok(tmp_path):
    (tmp_path / "configs").mkdir()
    p = resolve_under_root(tmp_path, "configs")
    assert p == (tmp_path / "configs").resolve()


def test_resolve_under_root_escape(tmp_path):
    with pytest.raises(ValueError):
        resolve_under_root(tmp_path, "../outside")


def test_resolve_under_root_nested_dotdot(tmp_path):
    (tmp_path / "configs").mkdir()
    with pytest.raises(ValueError):
        resolve_under_root(tmp_path, "configs/../../outside")


def test_resolve_under_root_absolute_outside(tmp_path):
    outside = (tmp_path / ".." / "outside_abs").resolve()
    with pytest.raises(ValueError):
        resolve_under_root(tmp_path, outside)


def test_resolve_under_root_symlink_escape(tmp_path):
    outside = tmp_path.parent / f"jail_escape_{tmp_path.name}"
    outside.mkdir(exist_ok=True)
    (outside / "secret.txt").write_text("nope", encoding="utf-8")
    link = tmp_path / "configs"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlink not available: {exc}")
    with pytest.raises(ValueError):
        resolve_under_root(tmp_path, "configs/secret.txt")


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
