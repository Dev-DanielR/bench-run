"""MCP process settings bound to one project workspace."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from bench_run.config import workspace_root

ENTRY_ENV = "BENCH_RUN_MCP_ENTRY"
PYTHON_ENV = "BENCH_RUN_MCP_PYTHON"
TOKEN_ENV = "BENCH_RUN_MCP_TOKEN"
COORD_URL_ENV = "BENCH_RUN_COORD_URL"
COORD_TOKEN_ENV_NAME = "BENCH_RUN_COORD_TOKEN_ENV"
MAX_JOBS_ENV = "BENCH_RUN_MCP_MAX_JOBS"

DEFAULT_MAX_JOBS = 8
DEFAULT_BIND_HOST = "127.0.0.1"
DEFAULT_BIND_PORT = 8877  # avoid clash with examples/07 lab.toml coordinator :8765


@dataclass
class McpSettings:
    """Resolved settings for one MCP process (one project root)."""

    root: Path
    entry: Path
    python: str
    token: str | None = None
    coord_url: str | None = None
    coord_token_env: str | None = None
    max_concurrent_jobs: int = DEFAULT_MAX_JOBS

    @property
    def journal_dir(self) -> Path:
        return self.root / "results" / "_mcp" / "jobs"

    def coord_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.coord_token_env:
            tok = os.environ.get(self.coord_token_env)
            if tok:
                headers["Authorization"] = f"Bearer {tok}"
        return headers


def resolve_entry(root: Path, explicit: str | Path | None = None) -> Path:
    if explicit is not None:
        p = Path(explicit)
        if not p.is_absolute():
            p = root / p
        return p.resolve()
    env = os.environ.get(ENTRY_ENV)
    if env:
        p = Path(env)
        if not p.is_absolute():
            p = root / p
        return p.resolve()
    return (root / "run.py").resolve()


def load_settings(
    *,
    root: Path | str | None = None,
    entry: str | Path | None = None,
    python: str | None = None,
    token: str | None = None,
    coord_url: str | None = None,
    coord_token_env: str | None = None,
    max_concurrent_jobs: int | None = None,
) -> McpSettings:
    if root is not None:
        ws = Path(root).resolve()
    else:
        ws = workspace_root()
    py = python or os.environ.get(PYTHON_ENV) or sys.executable
    tok = token if token is not None else os.environ.get(TOKEN_ENV)
    if tok is not None and not str(tok).strip():
        tok = None
    curl = coord_url if coord_url is not None else os.environ.get(COORD_URL_ENV)
    if curl is not None:
        curl = str(curl).rstrip("/") or None
    ctenv = (
        coord_token_env
        if coord_token_env is not None
        else os.environ.get(COORD_TOKEN_ENV_NAME)
    )
    if ctenv is not None and not str(ctenv).strip():
        ctenv = None
    max_jobs = max_concurrent_jobs
    if max_jobs is None:
        raw = os.environ.get(MAX_JOBS_ENV)
        max_jobs = int(raw) if raw else DEFAULT_MAX_JOBS
    return McpSettings(
        root=ws,
        entry=resolve_entry(ws, entry),
        python=str(py),
        token=tok,
        coord_url=curl,
        coord_token_env=ctenv,
        max_concurrent_jobs=int(max_jobs),
    )


def parse_bind(bind: str) -> tuple[str, int]:
    """Parse ``HOST:PORT`` (IPv4 host). Default host if ``:PORT`` given."""
    s = bind.strip()
    if s.startswith("["):
        # [ipv6]:port — minimal support
        end = s.find("]")
        if end < 0 or end + 1 >= len(s) or s[end + 1] != ":":
            raise ValueError(f"invalid bind address: {bind!r}")
        host = s[1:end]
        port = int(s[end + 2 :])
        return host, port
    if ":" not in s:
        raise ValueError(f"bind must be HOST:PORT, got {bind!r}")
    host, _, port_s = s.rpartition(":")
    if not host:
        host = DEFAULT_BIND_HOST
    return host, int(port_s)
