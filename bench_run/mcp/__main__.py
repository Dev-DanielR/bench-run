"""``python -m bench_run.mcp --bind HOST:PORT``."""

from __future__ import annotations

import argparse
import sys

from bench_run.config import is_loopback_host, require_token_for_non_loopback
from bench_run.extras import MCP_EXTRA_HINT
from bench_run.mcp.settings import (
    DEFAULT_BIND_HOST,
    DEFAULT_BIND_PORT,
    load_settings,
    parse_bind,
)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m bench_run.mcp",
        description="Project-scoped bench-run MCP server (Streamable HTTP).",
    )
    p.add_argument(
        "--bind",
        default=f"{DEFAULT_BIND_HOST}:{DEFAULT_BIND_PORT}",
        help=f"HOST:PORT (default {DEFAULT_BIND_HOST}:{DEFAULT_BIND_PORT})",
    )
    p.add_argument("--root", default=None, help="Workspace root (else BENCH_RUN_ROOT / cwd)")
    p.add_argument("--entry", default=None, help="Project run.py path (else BENCH_RUN_MCP_ENTRY)")
    p.add_argument("--token", default=None, help="Optional MCP bearer (else BENCH_RUN_MCP_TOKEN)")
    p.add_argument("--coord-url", default=None, help="Coordinator base URL")
    p.add_argument(
        "--coord-token-env",
        default=None,
        help="Env var name holding coordinator bearer token",
    )
    p.add_argument("--max-jobs", type=int, default=None, help="Max concurrent subprocess jobs")
    args = p.parse_args(argv)

    try:
        host, port = parse_bind(args.bind)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    settings = load_settings(
        root=args.root,
        entry=args.entry,
        token=args.token,
        coord_url=args.coord_url,
        coord_token_env=args.coord_token_env,
        max_concurrent_jobs=args.max_jobs,
    )

    auth_err = require_token_for_non_loopback(host, settings.token)
    if auth_err:
        print(f"error: {auth_err}", file=sys.stderr)
        return 1
    if not is_loopback_host(host):
        print(
            f"warning: MCP bind {host!r} is non-loopback; bearer token is required "
            "and the control plane is reachable on the network",
            file=sys.stderr,
        )

    try:
        from bench_run.mcp.server import run_server
    except ImportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        if "mcp" in str(exc).lower() or "MCP" in str(exc):
            print(f"hint: {MCP_EXTRA_HINT}", file=sys.stderr)
        return 1

    print(
        f"bench-run MCP listening on http://{host}:{port}/mcp "
        f"(root={settings.root})",
        file=sys.stderr,
    )
    run_server(settings, host=host, port=port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
