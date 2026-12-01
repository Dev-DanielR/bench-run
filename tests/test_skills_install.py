"""Bundled skills install CLI."""

from __future__ import annotations

from pathlib import Path

import pytest

from bench_run.skills.install import (
    SKILL_NAMES,
    find_skills_source,
    install_skills,
    list_src,
    resolve_dest,
)


def test_find_skills_source_has_bundled():
    src = find_skills_source()
    assert src.is_dir()
    for name in SKILL_NAMES:
        assert (src / name / "SKILL.md").is_file()


def test_list_src():
    names = list_src()
    assert "bench-run-mcp-guide" in names
    assert "bench-run-improve-loop" in names


def test_resolve_dest_project(tmp_path: Path):
    d = resolve_dest(project=tmp_path)
    assert d == (tmp_path / ".grok" / "skills").resolve()


def test_resolve_dest_exclusive():
    with pytest.raises(ValueError, match="exactly one"):
        resolve_dest(global_=True, user=True)


def test_install_project(tmp_path: Path):
    dest = tmp_path / ".grok" / "skills"
    written = install_skills(dest)
    assert len(written) == len(SKILL_NAMES)
    for p in written:
        assert (p / "SKILL.md").is_file()
    with pytest.raises(FileExistsError):
        install_skills(dest)
    written2 = install_skills(dest, force=True, skills=["bench-run-mcp-guide"])
    assert len(written2) == 1
    assert written2[0].name == "bench-run-mcp-guide"


def test_install_unknown_skill(tmp_path: Path):
    with pytest.raises(FileNotFoundError, match="unknown"):
        install_skills(tmp_path / "skills", skills=["no-such-skill"])


def test_main_list_src():
    from bench_run.skills.__main__ import main

    assert main(["list-src"]) == 0


def test_main_install_project(tmp_path: Path):
    from bench_run.skills.__main__ import main

    assert main(["install", "--project", str(tmp_path), "--force"]) == 0
    assert (tmp_path / ".grok" / "skills" / "bench-run-mcp-guide" / "SKILL.md").is_file()
