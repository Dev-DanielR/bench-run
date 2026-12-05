"""TOML load, path resolve, classify experiment vs execution."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any


class ConfigError(ValueError):
    """Config load / classification / resolution error."""


SIDECAR_DIRNAME = ".bench-run"
CODE_REF_ENV = "BENCH_RUN_CODE_REF"
INPUTS_FP_ENV = "BENCH_RUN_INPUTS_FP"


def workspace_root_info() -> tuple[Path, str]:
    """Resolve workspace root and its origin label.

    Origin is ``env`` (``BENCH_RUN_ROOT``), ``sidecar`` (``cwd/.bench-run``), or ``cwd``.
    """
    env = os.environ.get("BENCH_RUN_ROOT")
    if env:
        return Path(env).resolve(), "env"
    cwd = Path.cwd().resolve()
    sidecar = cwd / SIDECAR_DIRNAME
    if sidecar.is_dir():
        return sidecar, "sidecar"
    return cwd, "cwd"


def workspace_root() -> Path:
    """Resolve the experiment workspace / persistence root.

    Order: ``BENCH_RUN_ROOT`` if set; else ``cwd/.bench-run`` when that path is
    a directory; else ``cwd``. The workspace holds ``configs/`` and ``results/``
    directly (no nested ``bench_run/`` data dir). Point every git worktree at
    one shared root via ``BENCH_RUN_ROOT`` for cross-branch reuse.
    """
    return workspace_root_info()[0]


def persistence_root() -> Path:
    """Alias of ``workspace_root`` — durable Persistence backend root."""
    return workspace_root()


def bench_run_dir() -> Path:
    """Workspace root (configs/results live directly under it)."""
    return workspace_root()


def resolve_code_ref(explicit: str | None = None) -> str | None:
    """Return app-supplied code identity: explicit arg, else ``BENCH_RUN_CODE_REF``."""
    if explicit is not None and str(explicit).strip():
        return str(explicit).strip()
    env = os.environ.get(CODE_REF_ENV)
    if env is not None and str(env).strip():
        return str(env).strip()
    return None


def resolve_inputs_fp(explicit: str | None = None) -> str | None:
    """Return inputs fingerprint: explicit arg, else ``BENCH_RUN_INPUTS_FP``."""
    if explicit is not None and str(explicit).strip():
        return str(explicit).strip()
    env = os.environ.get(INPUTS_FP_ENV)
    if env is not None and str(env).strip():
        return str(env).strip()
    return None


def load_toml(path: Path | str) -> dict[str, Any]:
    p = Path(path)
    with p.open("rb") as f:
        return tomllib.load(f)


def _stem_name(name: str) -> str:
    n = name.strip()
    if n.lower().endswith(".toml"):
        n = n[:-5]
    return n


def _unique_stem_search(stem: str, *dirs: Path) -> Path:
    matches: list[Path] = []
    searched: list[str] = []
    for d in dirs:
        searched.append(str(d))
        if not d.is_dir():
            continue
        for candidate in (d / f"{stem}.toml", d / stem):
            if candidate.is_file():
                matches.append(candidate.resolve())
    # de-dupe
    uniq: list[Path] = []
    seen: set[Path] = set()
    for m in matches:
        if m not in seen:
            seen.add(m)
            uniq.append(m)
    if len(uniq) == 0:
        root, origin = workspace_root_info()
        origin_note = {
            "env": "BENCH_RUN_ROOT",
            "sidecar": "cwd/.bench-run",
            "cwd": "cwd",
        }.get(origin, origin)
        raise ConfigError(
            f"no config found for stem {stem!r} "
            f"(workspace root {str(root)!r} via {origin_note}; searched {searched})"
        )
    if len(uniq) > 1:
        raise ConfigError(f"ambiguous stem {stem!r}: {[str(p) for p in uniq]}")
    return uniq[0]


def _resolve_under(name: str | Path, subdir: str) -> Path:
    root = bench_run_dir()
    p = Path(name)
    if p.is_absolute() or "/" in str(name).replace("\\", "/") or "\\" in str(name):
        # path-like
        if not p.is_absolute():
            p = (workspace_root() / p).resolve()
        else:
            p = p.resolve()
        if p.is_file():
            return p
        if p.suffix != ".toml":
            alt = p.with_suffix(".toml")
            if alt.is_file():
                return alt
        raise ConfigError(f"config not found: {name}")
    stem = _stem_name(str(name))
    return _unique_stem_search(stem, root / "configs" / subdir)


CELL_KIND = "cell"
CELL_CONFIG_DIR = "cell"


def resolve_config_path(name: str | Path) -> Path:
    """Bare stem → configs/cell/<stem>.toml."""
    return _resolve_under(name, CELL_CONFIG_DIR)


def resolve_ablation_config_path(name: str | Path) -> Path:
    return _resolve_under(name, "ablation")


def resolve_campaign_config_path(name: str | Path) -> Path:
    return _resolve_under(name, "campaign")


def resolve_matrix_config_path(name: str | Path) -> Path:
    return _resolve_under(name, "matrix")


def resolve_execution_config_path(name: str | Path) -> Path:
    return _resolve_under(name, "execution")


def resolve_reporting_config_path(name: str | Path) -> Path:
    """Bare stem → ``configs/reporting/<stem>.toml`` (not an experiment kind)."""
    return _resolve_under(name, "reporting")


EXPERIMENT_KINDS = (CELL_KIND, "ablation", "campaign", "matrix")
EXECUTION_KIND = "execution"
REPORTING_CONFIG_DIR = "reporting"
_EXPERIMENT_PATH_KINDS = (CELL_KIND, "ablation", "campaign", "matrix", "execution")
# Data-only trees under configs/ (not launchable via --config classification).
_DATA_CONFIG_DIRS = frozenset({REPORTING_CONFIG_DIR})


def _path_kind_heuristic(path: Path) -> str | None:
    parts = [p.lower() for p in path.resolve().parts]
    # look for .../configs/{cell|ablation|campaign|matrix|execution}/...
    try:
        idx = parts.index("configs")
    except ValueError:
        return None
    if idx + 1 >= len(parts):
        return None
    kind = parts[idx + 1]
    if kind in _DATA_CONFIG_DIRS:
        return None
    if kind in _EXPERIMENT_PATH_KINDS:
        return kind
    return None


def _section_kind(data: dict[str, Any]) -> str | None:
    has_cell = CELL_KIND in data
    has_ablation = "ablation" in data
    has_campaign = "campaign" in data
    has_matrix = "matrix" in data
    has_coord = "coordinator" in data
    has_worker = "worker" in data
    exp_count = sum([has_cell, has_ablation, has_campaign, has_matrix])
    has_exec = has_coord or has_worker
    if exp_count and has_exec:
        raise ConfigError("config mixes experiment and execution sections")
    if exp_count > 1:
        raise ConfigError("config has multiple experiment section kinds")
    if exp_count == 0 and not has_exec:
        raise ConfigError("config has no recognized sections")
    if has_exec:
        return EXECUTION_KIND
    if has_cell:
        return CELL_KIND
    if has_ablation:
        return "ablation"
    if has_campaign:
        return "campaign"
    if has_matrix:
        return "matrix"
    return None


def classify_config(path: Path | str, data: dict[str, Any] | None = None) -> str:
    """Return 'cell' | 'ablation' | 'campaign' | 'matrix' | 'execution'."""
    p = Path(path)
    kind = _path_kind_heuristic(p)
    if kind is not None:
        return kind
    if data is None:
        data = load_toml(p)
    return _section_kind(data)  # type: ignore[return-value]


def cell_section(data: dict[str, Any]) -> dict[str, Any]:
    """Return the CellRun TOML section (`[cell]`)."""
    sec = data.get(CELL_KIND)
    if isinstance(sec, dict):
        return dict(sec)
    return {}


def resolve_config_for_local(name: str | Path) -> tuple[Path, str, dict[str, Any]]:
    """Resolve a local experiment config. Returns (path, kind, data)."""
    root = bench_run_dir()
    p = Path(name)
    path_str = str(name)

    if p.is_absolute() or "/" in path_str.replace("\\", "/") or "\\" in path_str:
        if not p.is_absolute():
            p = (workspace_root() / p).resolve()
        else:
            p = p.resolve()
        if not p.is_file() and p.suffix != ".toml":
            alt = p.with_suffix(".toml")
            if alt.is_file():
                p = alt
        if not p.is_file():
            raise ConfigError(f"config not found: {name}")
        data = load_toml(p)
        kind = classify_config(p, data)
        if kind == EXECUTION_KIND:
            raise ConfigError("local mode expects an experiment config, got execution")
        return p, kind, data

    stem = _stem_name(path_str)
    try:
        found = _unique_stem_search(
            stem,
            root / "configs" / CELL_CONFIG_DIR,
            root / "configs" / "ablation",
            root / "configs" / "campaign",
            root / "configs" / "matrix",
        )
    except ConfigError:
        raise
    data = load_toml(found)
    kind = classify_config(found, data)
    return found, kind, data


def toml_bytes(data: dict[str, Any]) -> bytes:
    import io

    import tomli_w

    buf = io.BytesIO()
    tomli_w.dump(data, buf)
    return buf.getvalue()


def dump_toml(data: dict[str, Any], path: Path) -> None:
    from bench_run.fs import atomic_write_bytes

    atomic_write_bytes(Path(path), toml_bytes(data))


def config_stem_of(path: Path | str | None, data: dict[str, Any] | None = None) -> str:
    if path is not None:
        p = Path(path)
        return p.stem if p.suffix == ".toml" else p.name
    if data:
        for section in (CELL_KIND, "ablation", "campaign", "matrix"):
            if section in data and isinstance(data[section], dict):
                name = data[section].get("name")
                if name:
                    return str(name)
    return "unnamed"


def section_name(data: dict[str, Any], kind: str) -> str | None:
    sec = data.get(kind)
    if isinstance(sec, dict):
        n = sec.get("name")
        return str(n) if n is not None else None
    return None


def is_loopback_host(host: str) -> bool:
    """True for localhost / loopback listen addresses (IPv4, IPv6, name)."""
    h = str(host).strip().lower()
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    return h in {"127.0.0.1", "::1", "localhost", "ip6-localhost"}


def require_token_for_non_loopback(host: str, token: str | None) -> str | None:
    """If ``host`` is non-loopback and ``token`` is empty, return an error message."""
    if is_loopback_host(host):
        return None
    if token and str(token).strip():
        return None
    return (
        f"non-loopback bind {host!r} requires a bearer token "
        "(set auth / --token / BENCH_RUN_MCP_TOKEN)"
    )
