"""Campaign/matrix handoff staging helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bench_run.config import ConfigError


def normalize_handoff_outputs(raw: Any) -> list[dict[str, str]]:
    """Parse phase ``handoff_outputs`` into ``[{stem, from}]``.

    String entries use stem as both name and default ``output/<stem>`` source.
    Dict/table entries need ``stem`` and optional ``from`` (default ``output/<stem>``).
    """
    if not raw:
        return []
    if not isinstance(raw, list):
        raise ConfigError("handoff_outputs must be a list")
    out: list[dict[str, str]] = []
    for item in raw:
        if isinstance(item, str):
            stem = item.strip()
            if not stem:
                continue
            out.append({"stem": stem, "from": f"output/{stem}"})
        elif isinstance(item, dict):
            stem = str(item.get("stem") or "").strip()
            if not stem:
                raise ConfigError("handoff_outputs entry missing stem")
            src = str(item.get("from") or f"output/{stem}").strip().replace("\\", "/")
            out.append({"stem": stem, "from": src})
        else:
            raise ConfigError(f"invalid handoff_outputs entry: {item!r}")
    return out


def resolve_declared_output(cell_dir: Path, declaration: dict[str, str]) -> Path | None:
    """Locate a declared handoff file under a completed cell directory."""
    rel = declaration["from"].replace("\\", "/").lstrip("/")
    cand = cell_dir / rel
    if cand.is_file():
        return cand
    stem = declaration["stem"]
    out_dir = cell_dir / "output"
    if out_dir.is_dir():
        direct = out_dir / stem
        if direct.is_file():
            return direct
        matches = sorted(out_dir.glob(f"{stem}.*"))
        if len(matches) == 1 and matches[0].is_file():
            return matches[0]
    return None
