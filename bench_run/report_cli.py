"""CLI: ``bench-run stats|figures <result-dir>`` — rebuild derived reports."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from bench_run.config import workspace_root
from bench_run.reporting.rebuild import rebuild_layer_reports


def _parse_missing(items: list[str] | None) -> dict[str, object]:
    """Parse ``KEY=VALUE`` pairs; VALUE is int/float when possible, else str."""
    out: dict[str, object] = {}
    for raw in items or []:
        if "=" not in raw:
            raise ValueError(f"invalid --missing {raw!r}; expected KEY=VALUE")
        key, _, val = raw.partition("=")
        key = key.strip()
        val = val.strip()
        if not key:
            raise ValueError(f"invalid --missing {raw!r}; empty key")
        parsed: object = val
        try:
            parsed = int(val)
        except ValueError:
            try:
                parsed = float(val)
            except ValueError:
                if val.lower() in ("null", "none"):
                    parsed = None
        out[key] = parsed
    return out


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("dir", help="Ablation or matrix result directory")
    p.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Workspace root (sets BENCH_RUN_ROOT for this process)",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Build in memory; do not write stats/compare/figures",
    )
    p.add_argument("--bootstrap", type=int, default=None, help="Override stats bootstrap draws")
    p.add_argument(
        "--missing",
        action="append",
        default=None,
        metavar="KEY=VALUE",
        help="Treat VALUE as missing for KEY at stats time (repeatable; merges into reporting)",
    )
    p.add_argument(
        "--types",
        default=None,
        help="Comma-separated figure types",
    )
    p.add_argument(
        "--error",
        default=None,
        choices=("none", "std", "sem", "ci95", "ci99"),
        help="Bar error whisker mode",
    )


def report_main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw:
        print("usage: bench-run stats|figures <result-dir> [options]", file=sys.stderr)
        return 1
    cmd = raw[0]
    if cmd not in ("stats", "figures"):
        print(f"unknown report command {cmd!r}", file=sys.stderr)
        return 1

    parser = argparse.ArgumentParser(prog=f"bench-run {cmd}")
    _add_common(parser)
    args = parser.parse_args(raw[1:])

    if args.root is not None:
        os.environ["BENCH_RUN_ROOT"] = str(Path(args.root).resolve())

    result_dir = Path(args.dir)
    if not result_dir.is_absolute():
        cand = Path.cwd() / result_dir
        if cand.is_dir():
            result_dir = cand
        else:
            cand2 = workspace_root() / result_dir
            result_dir = cand2 if cand2.is_dir() else cand

    types = None
    if args.types:
        types = [t.strip() for t in str(args.types).split(",") if t.strip()]

    try:
        missing = _parse_missing(args.missing)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    do_figures = cmd == "figures"
    try:
        summary = rebuild_layer_reports(
            result_dir,
            write=not args.dry_run,
            do_stats=True,
            do_figures=do_figures,
            types=types if do_figures else None,
            error=args.error if do_figures else None,
            bootstrap=args.bootstrap,
            missing_values=missing or None,
        )
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(summary, indent=2))
    return 0
