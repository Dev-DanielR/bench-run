"""CLI: ``bench-run stats|figures <result-dir|id>`` — rebuild derived reports."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from bench_run.config import workspace_root
from bench_run.reporting.options import ALL_FIGURE_TYPES
from bench_run.reporting.rebuild import rebuild_layer_reports
from bench_run.results_cli import resolve_result_dir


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


_TYPES_HELP = (
    "Comma-separated figure types: "
    + ", ".join(sorted(ALL_FIGURE_TYPES))
    + " (unknown names are warned and skipped)"
)


def _add_common(p: argparse.ArgumentParser, *, cmd: str) -> None:
    if cmd == "stats":
        p.description = "Rebuild stats.json and compare.json only (no figures)."
    else:
        p.description = "Rebuild stats/compare, then figures under figures/."
    p.add_argument(
        "dir",
        help="Ablation or matrix result directory path, or result id under the workspace",
    )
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
        "--exclude",
        default=None,
        help="Comma-separated metric keys to omit from stats (e.g. seed,final_step)",
    )
    if cmd == "figures":
        p.add_argument(
            "--types",
            default=None,
            help=_TYPES_HELP,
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
        print(
            "usage: bench-run stats|figures <result-dir|id> [options]\n"
            "  stats    — rebuild stats.json + compare.json\n"
            "  figures  — rebuild stats/compare then figures",
            file=sys.stderr,
        )
        return 1
    cmd = raw[0]
    if cmd not in ("stats", "figures"):
        print(f"unknown report command {cmd!r}", file=sys.stderr)
        return 1

    parser = argparse.ArgumentParser(prog=f"bench-run {cmd}")
    _add_common(parser, cmd=cmd)
    args = parser.parse_args(raw[1:])

    if args.root is not None:
        os.environ["BENCH_RUN_ROOT"] = str(Path(args.root).resolve())

    root = workspace_root()
    try:
        result_dir = resolve_result_dir(root, str(args.dir))
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    types = None
    if cmd == "figures" and getattr(args, "types", None):
        raw_types = [t.strip().lower() for t in str(args.types).split(",") if t.strip()]
        unknown = [t for t in raw_types if t not in ALL_FIGURE_TYPES]
        types = [t for t in raw_types if t in ALL_FIGURE_TYPES]
        for u in unknown:
            print(
                f"warning: unknown figure type {u!r}; "
                f"valid: {', '.join(sorted(ALL_FIGURE_TYPES))}",
                file=sys.stderr,
            )
        if raw_types and not types:
            print("error: no valid figure types after filtering unknowns", file=sys.stderr)
            return 1

    try:
        missing = _parse_missing(args.missing)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    exclude = None
    if args.exclude:
        exclude = [p.strip() for p in str(args.exclude).split(",") if p.strip()]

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
            exclude=exclude,
        )
    except Exception as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(summary, indent=2))
    return 0
