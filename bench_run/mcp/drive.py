"""Build argv for the project entry script (mirrors local CLI)."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def build_argv(
    *,
    python: str,
    entry: Path | str,
    config: str | None = None,
    resume: str | None = None,
    name: str | None = None,
    cell_ids: list[str] | None = None,
    phase_ids: list[str] | None = None,
    role: str | None = None,
    execution_config: str | None = None,
    experiment_config: str | None = None,
    until_done: bool = False,
    idle_polls: int | None = None,
    no_console_log: bool = False,
    no_progress: bool = False,
    code_ref: str | None = None,
    inputs_fp: str | None = None,
    reuse: str | None = None,
    tags: list[str] | None = None,
) -> list[str]:
    """Return ``[python, entry, ...]`` argv for a local or role spawn."""
    argv: list[str] = [str(python), str(entry)]

    if role:
        argv.extend(["--role", role])
        if not execution_config:
            raise ValueError(f"--role {role} requires execution_config")
        argv.extend(["--config", execution_config])
        if experiment_config:
            argv.extend(["--config", experiment_config])
    elif config:
        argv.extend(["--config", config])
    elif not resume:
        raise ValueError("config or resume required for local drive")

    if resume:
        argv.extend(["--resume", resume])
    if name:
        argv.extend(["--name", name])
    for cid in cell_ids or []:
        argv.extend(["--cell-id", cid])
    for pid in phase_ids or []:
        argv.extend(["--phase-id", pid])
    if until_done:
        argv.append("--until-done")
    if idle_polls is not None:
        argv.extend(["--idle-polls", str(int(idle_polls))])
    if no_console_log:
        argv.append("--no-console-log")
    if no_progress:
        argv.append("--no-progress")
    if code_ref:
        argv.extend(["--code-ref", code_ref])
    if inputs_fp:
        argv.extend(["--inputs-fp", inputs_fp])
    if reuse:
        argv.extend(["--reuse", reuse])
    if tags:
        argv.extend(["--tags", ",".join(str(t) for t in tags)])
    return argv


def classify_layer_from_config_hint(config: str | None) -> str | None:
    """Best-effort layer name from a config path/stem for result discovery."""
    if not config:
        return None
    s = config.replace("\\", "/").lower()
    for layer in ("cell", "ablation", "campaign", "matrix"):
        if f"configs/{layer}/" in s or f"/{layer}/" in s:
            return layer
        if s.startswith(f"{layer}/") or f"/{layer}." in s:
            return layer
    return None


def config_stem(config: str | None, name: str | None = None) -> str | None:
    if name:
        return name
    if not config:
        return None
    p = Path(config)
    stem = p.stem if p.suffix else p.name
    if stem.lower().endswith(".toml"):
        stem = stem[:-5]
    return stem


def discover_result_dir(
    root: Path,
    *,
    started_at: float,
    resume: str | None = None,
    config: str | None = None,
    name: str | None = None,
    layer_hint: str | None = None,
) -> dict[str, Any]:
    """Find result dir after a job exits.

    Returns ``{result_dir, candidates}``. ``result_dir`` may be None.
    """
    if resume:
        d = Path(resume)
        if not d.is_absolute():
            d = root / d
        if d.is_dir():
            return {"result_dir": str(d), "candidates": [str(d)]}
        return {"result_dir": None, "candidates": []}

    layers = [layer_hint] if layer_hint else ["cell", "ablation", "campaign", "matrix"]
    stem = config_stem(config, name)
    candidates: list[tuple[float, Path]] = []
    for layer in layers:
        if not layer:
            continue
        parent = root / "results" / layer
        if not parent.is_dir():
            continue
        for child in parent.iterdir():
            if not child.is_dir():
                continue
            try:
                mtime = child.stat().st_mtime
            except OSError:
                continue
            if mtime + 1.0 < started_at:
                continue
            if stem and stem not in child.name:
                continue
            candidates.append((mtime, child))

    candidates.sort(key=lambda t: t[0], reverse=True)
    paths = [str(p) for _, p in candidates]
    return {
        "result_dir": paths[0] if len(paths) == 1 else (paths[0] if paths else None),
        "candidates": paths,
    }
