"""Filesystem helpers: JSON IO, stamps, metadata/metrics/manifest."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CELL_RESULTS_DIR = "cell"
CELL_STORE_DIR = "cells"


def utc_now_iso() -> str:
    """UTC timestamp with millisecond precision (``...SSS Z``)."""
    now = datetime.now(timezone.utc)
    # Trim to milliseconds; keep trailing Z.
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(now.microsecond / 1000):03d}Z"


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def cell_results_parent(results_root: Path) -> Path:
    """Parent for new CellRun result directories."""
    return Path(results_root) / CELL_RESULTS_DIR


def find_cell_result_dir(results_root: Path, cell_id: str) -> Path | None:
    """Locate a CellRun dir under results/cell/."""
    d = Path(results_root) / CELL_RESULTS_DIR / cell_id
    return d if d.is_dir() else None


def iter_cell_result_dirs(results_root: Path) -> list[Path]:
    """All CellRun result dirs under results/cell/."""
    parent = Path(results_root) / CELL_RESULTS_DIR
    if not parent.is_dir():
        return []
    return [d for d in parent.iterdir() if d.is_dir()]


def cell_store_parent(data_dir: Path) -> Path:
    """Coordinator-store parent for new CellRun dirs."""
    return Path(data_dir) / CELL_STORE_DIR


def find_cell_store_dir(data_dir: Path, cell_id: str) -> Path | None:
    d = Path(data_dir) / CELL_STORE_DIR / cell_id
    return d if d.is_dir() else None


def iter_cell_store_dirs(data_dir: Path) -> list[Path]:
    parent = Path(data_dir) / CELL_STORE_DIR
    if not parent.is_dir():
        return []
    return [d for d in parent.iterdir() if d.is_dir()]


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def json_bytes(data: Any) -> bytes:
    """Encode JSON the same way as ``write_json`` (indent=2, trailing newline)."""
    return (json.dumps(data, indent=2, sort_keys=False, ensure_ascii=True) + "\n").encode(
        "utf-8"
    )


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` via a same-dir temp file + ``os.replace``.

    Sealed artifacts (metadata, metrics, manifests, Persistence ``put``) use this
    so a crash mid-write cannot leave a truncated final file. Log ``append``
    streams do not use this helper.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    try:
        with tmp.open("wb") as fp:
            fp.write(data)
            fp.flush()
            try:
                os.fsync(fp.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
    except Exception:
        try:
            if tmp.is_file():
                tmp.unlink()
        except OSError:
            pass
        raise


def write_json(path: Path, data: Any) -> None:
    atomic_write_bytes(Path(path), json_bytes(data))


def allocate_stamp_dir(parent: Path, stem: str) -> tuple[str, Path]:
    """Create unique ``YYYYMMDD_HHMMSS_<stem>[_N]`` under parent. Returns (id, path)."""
    parent.mkdir(parents=True, exist_ok=True)
    base = f"{utc_stamp()}_{stem}"
    candidate = parent / base
    if not candidate.exists():
        candidate.mkdir(parents=True, exist_ok=False)
        return base, candidate
    n = 2
    while True:
        name = f"{base}_{n}"
        candidate = parent / name
        if not candidate.exists():
            candidate.mkdir(parents=True, exist_ok=False)
            return name, candidate
        n += 1


def write_metadata(dir_path: Path, metadata: dict[str, Any]) -> None:
    metadata = dict(metadata)
    metadata["updated_at"] = utc_now_iso()
    write_json(dir_path / "metadata.json", metadata)


def read_metadata(dir_path: Path) -> dict[str, Any]:
    return read_json(dir_path / "metadata.json")


def write_metrics(dir_path: Path, metrics: dict[str, Any]) -> None:
    write_json(dir_path / "metrics.json", metrics)


def read_metrics(dir_path: Path) -> dict[str, Any]:
    p = dir_path / "metrics.json"
    if not p.is_file():
        return {"cell": {}, "items": {}}
    return read_json(p)


def write_manifest(dir_path: Path, manifest: dict[str, Any]) -> None:
    manifest = dict(manifest)
    manifest["updated_at"] = utc_now_iso()
    write_json(dir_path / "manifest.json", manifest)


def read_manifest(dir_path: Path) -> dict[str, Any]:
    return read_json(dir_path / "manifest.json")


def resolve_under_root(root: Path | str, user_path: str | Path) -> Path:
    """Resolve ``user_path`` under ``root``; raise ``ValueError`` on escape.

    Relative paths join ``root``. Absolute paths must stay inside ``root``
    after ``resolve()`` (follows symlinks).
    """
    root_r = Path(root).resolve()
    p = Path(user_path)
    if not p.is_absolute():
        p = root_r / p
    resolved = p.resolve()
    if not resolved.is_relative_to(root_r):
        raise ValueError(f"path escapes workspace: {user_path}")
    return resolved
