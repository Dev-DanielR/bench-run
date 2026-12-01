"""Read configs and sealed results under a project workspace."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from bench_run.fs import resolve_under_root

LAYERS = ("cell", "ablation", "campaign", "matrix", "execution")
RESULT_LAYERS = ("cell", "ablation", "campaign", "matrix")
MAX_ARTIFACT_BYTES = 256_000


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def list_configs(root: Path) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for layer in LAYERS:
        d = root / "configs" / layer
        stems: list[str] = []
        if d.is_dir():
            for p in sorted(d.iterdir()):
                if p.is_file() and p.suffix.lower() == ".toml":
                    stems.append(p.stem)
        out[layer] = stems
    return out


def list_results(root: Path) -> dict[str, Any]:
    by_layer: dict[str, list[str]] = {}
    for layer in RESULT_LAYERS:
        d = root / "results" / layer
        ids: list[str] = []
        if d.is_dir():
            for p in sorted(d.iterdir(), key=lambda x: x.name, reverse=True):
                if p.is_dir():
                    ids.append(p.name)
        by_layer[layer] = ids
    results = root / "results"
    return {
        "by_layer": by_layer,
        "has_index": (results / "_index").is_dir(),
        "has_coordinator": (results / "_coordinator").is_dir(),
        "has_mcp_journal": (results / "_mcp").is_dir(),
    }


def resolve_result_dir(root: Path, results_dir: str) -> Path:
    root_r = Path(root).resolve()
    # allow id-only under results/{layer}/ before jail (name-only, no slash)
    raw = Path(results_dir)
    if not raw.is_absolute() and "/" not in results_dir and "\\" not in results_dir:
        name = raw.name
        for layer in RESULT_LAYERS:
            cand = root_r / "results" / layer / name
            if cand.is_dir():
                return cand
    d = resolve_under_root(root_r, results_dir)
    if not d.is_dir():
        name = Path(results_dir).name
        for layer in RESULT_LAYERS:
            cand = root_r / "results" / layer / name
            if cand.is_dir():
                return cand
        raise FileNotFoundError(f"result dir not found: {results_dir}")
    return d


def get_result(root: Path, results_dir: str, *, include_manifest: bool = True) -> dict[str, Any]:
    d = resolve_result_dir(root, results_dir)
    meta = _read_json(d / "metadata.json") or {}
    out: dict[str, Any] = {
        "dir": str(d),
        "metadata": meta,
    }
    if include_manifest:
        manifest = _read_json(d / "manifest.json")
        if manifest is not None:
            summary = _manifest_summary(manifest)
            out["manifest_summary"] = summary
            out["manifest"] = manifest
    return out


def _manifest_summary(manifest: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    cells = manifest.get("cells")
    if isinstance(cells, list):
        counts: dict[str, int] = {}
        for c in cells:
            st = str((c or {}).get("status") or "unknown")
            counts[st] = counts.get(st, 0) + 1
        summary["cells"] = {"n": len(cells), "by_status": counts}
    phases = manifest.get("phases")
    if isinstance(phases, list):
        counts = {}
        for p in phases:
            st = str((p or {}).get("status") or "unknown")
            counts[st] = counts.get(st, 0) + 1
        summary["phases"] = {"n": len(phases), "by_status": counts}
    nodes = manifest.get("nodes")
    if isinstance(nodes, list):
        counts = {}
        for n in nodes:
            st = str((n or {}).get("status") or "unknown")
            counts[st] = counts.get(st, 0) + 1
        summary["nodes"] = {"n": len(nodes), "by_status": counts}
    return summary


def get_stats(root: Path, results_dir: str) -> dict[str, Any] | None:
    d = resolve_result_dir(root, results_dir)
    return _read_json(d / "stats.json")


def get_compare(root: Path, results_dir: str) -> dict[str, Any] | None:
    d = resolve_result_dir(root, results_dir)
    return _read_json(d / "compare.json")


def get_log(root: Path, results_dir: str, *, max_lines: int = 100) -> dict[str, Any]:
    d = resolve_result_dir(root, results_dir)
    path = d / "log.txt"
    if not path.is_file():
        return {"dir": str(d), "lines": [], "missing": True}
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    if max_lines > 0 and len(lines) > max_lines:
        lines = lines[-max_lines:]
    return {"dir": str(d), "lines": lines, "missing": False}


def read_artifact(
    root: Path,
    rel_or_abs: str,
    *,
    max_bytes: int = MAX_ARTIFACT_BYTES,
) -> dict[str, Any]:
    p = resolve_under_root(root, rel_or_abs)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    data = p.read_bytes()
    truncated = len(data) > max_bytes
    if truncated:
        data = data[:max_bytes]
    text: str | None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    out: dict[str, Any] = {
        "path": str(p),
        "size": p.stat().st_size,
        "truncated": truncated,
    }
    if text is not None:
        out["text"] = text
        try:
            out["json"] = json.loads(text)
        except json.JSONDecodeError:
            pass
    else:
        out["base64_prefix"] = True
        import base64

        out["base64"] = base64.b64encode(data).decode("ascii")
    return out
