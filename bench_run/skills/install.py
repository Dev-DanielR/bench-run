"""Locate bundled skills under ``bench_run/data/skills`` and copy into host dirs."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

SKILL_NAMES: tuple[str, ...] = (
    "bench-run-mcp-guide",
    "bench-run-improve-loop",
)


def _grok_home() -> Path:
    env = os.environ.get("GROK_HOME")
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / ".grok").resolve()


def find_skills_source() -> Path:
    """Return ``bench_run/data/skills`` (editable checkout and wheels)."""
    src = Path(__file__).resolve().parents[1] / "data" / "skills"
    if src.is_dir() and any((src / n / "SKILL.md").is_file() for n in SKILL_NAMES):
        return src
    raise FileNotFoundError(
        f"bundled skills not found at {src} (expected bench_run/data/skills)"
    )


def resolve_dest(*, global_: bool = False, user: bool = False, project: Path | None = None) -> Path:
    if sum(bool(x) for x in (global_, user, project is not None)) != 1:
        raise ValueError("choose exactly one of --global, --user, --project")
    if project is not None:
        return (project / ".grok" / "skills").resolve()
    # --global and --user both map to $GROK_HOME/skills (Grok has no separate user tree)
    return (_grok_home() / "skills").resolve()


def list_src() -> list[str]:
    src = find_skills_source()
    return sorted(
        p.name for p in src.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()
    )


def install_skills(
    dest: Path,
    *,
    skills: list[str] | None = None,
    force: bool = False,
) -> list[Path]:
    """Copy skill directories into ``dest``. Returns paths written."""
    src_root = find_skills_source()
    names = list(skills) if skills else list(SKILL_NAMES)
    unknown = [n for n in names if not (src_root / n / "SKILL.md").is_file()]
    if unknown:
        raise FileNotFoundError(f"unknown skill(s): {unknown}; have {list_src()}")
    dest.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name in names:
        src = src_root / name
        target = dest / name
        if target.exists():
            if not force:
                raise FileExistsError(
                    f"{target} exists (pass --force to overwrite)"
                )
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        shutil.copytree(src, target)
        written.append(target)
    return written
