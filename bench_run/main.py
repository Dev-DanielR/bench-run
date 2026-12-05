"""CLI entry: parse argv, resolve configs, dispatch to execution runners."""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path
from typing import Callable

from bench_run.config import (
    CODE_REF_ENV,
    INPUTS_FP_ENV,
    ConfigError,
    classify_config,
    load_toml,
    resolve_code_ref,
    resolve_config_for_local,
    resolve_execution_config_path,
    resolve_inputs_fp,
    workspace_root,
)
from bench_run.execution import local as local_exec
from bench_run.extras import COORD_EXTRA_HINT
from bench_run.layers.cell import CellRun
from bench_run.reuse import REUSE_ENV, normalize_reuse


def _parse_tags(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    tags = [t.strip() for t in str(raw).split(",") if t.strip()]
    return tags


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bench_run", description="bench-run experiment harness")
    p.add_argument(
        "--config",
        action="append",
        default=[],
        metavar="NAME|PATH",
        help="Experiment or execution config (repeatable)",
    )
    p.add_argument(
        "--role",
        choices=("coordinator", "worker"),
        default=None,
        help="Device role; omit for local drive",
    )
    p.add_argument("--resume", metavar="DIR", default=None, help="Resume results directory")
    p.add_argument("--name", default=None, help="Override result dir stem")
    p.add_argument(
        "--cell-id",
        action="append",
        default=[],
        dest="cell_ids",
        help="Ablation cell filter (repeatable)",
    )
    p.add_argument(
        "--phase-id",
        action="append",
        default=[],
        dest="phase_ids",
        help="Campaign/matrix phase filter (repeatable)",
    )
    p.add_argument(
        "--no-console-log",
        action="store_true",
        help="Disable console log mirror",
    )
    p.add_argument(
        "--no-progress",
        action="store_true",
        help="Disable TTY progress bars (status lines still go to log files)",
    )
    p.add_argument(
        "--until-done",
        action="store_true",
        help="Coordinator/worker: exit when the experiment finishes (or worker idle/coord down)",
    )
    p.add_argument(
        "--idle-polls",
        type=int,
        default=5,
        metavar="N",
        help="With --until-done on worker: exit after N consecutive empty claims (default 5)",
    )
    p.add_argument(
        "--code-ref",
        default=None,
        metavar="REF",
        help="App code identity for fingerprints/reuse (else BENCH_RUN_CODE_REF)",
    )
    p.add_argument(
        "--inputs-fp",
        default=None,
        metavar="FP",
        help="Inputs identity folded into fingerprint inbound half (else BENCH_RUN_INPUTS_FP)",
    )
    p.add_argument(
        "--reuse",
        choices=("on", "off"),
        default=None,
        help="Archive policy: on=fingerprint match; off=skip (default on)",
    )
    p.add_argument(
        "--tags",
        default=None,
        metavar="A,B",
        help="Comma-separated resource tags for claim filters / CellSpec",
    )
    p.add_argument(
        "--plan-run",
        action="store_true",
        help="Print dry-run plan JSON (cells + reuse hits + argv) for --config and exit",
    )
    p.add_argument(
        "--runner",
        default=None,
        metavar="PKG.MOD:FN",
        help="Import path for runner (console script / bench-run entry)",
    )
    p.add_argument(
        "--preflight-hook",
        default=None,
        metavar="PKG.MOD:FN",
        help="Optional import path for preflight_hook",
    )
    return p


def _load_callable(ref: str) -> Callable:
    if ":" not in ref:
        raise ConfigError(f"expected PKG.MOD:FN, got {ref!r}")
    mod_name, _, attr = ref.partition(":")
    if not mod_name or not attr:
        raise ConfigError(f"expected PKG.MOD:FN, got {ref!r}")
    mod = importlib.import_module(mod_name)
    fn = getattr(mod, attr, None)
    if fn is None or not callable(fn):
        raise ConfigError(f"callable not found: {ref}")
    return fn


def _resolve_execution(name: str) -> tuple[Path, dict]:
    p = Path(name)
    if p.is_absolute() or "/" in str(name).replace("\\", "/") or "\\" in str(name):
        if not p.is_absolute():
            p = (workspace_root() / p).resolve()
        if not p.is_file():
            raise ConfigError(f"config not found: {name}")
        data = load_toml(p)
        kind = classify_config(p, data)
        if kind != "execution":
            raise ConfigError(f"expected execution config, got {kind}")
        return p, data
    path = resolve_execution_config_path(name)
    data = load_toml(path)
    return path, data


def _load_run_coordinator():
    try:
        mod = importlib.import_module("bench_run.execution.server.coordinator")
    except ImportError as exc:
        print(f"error: {COORD_EXTRA_HINT}\n({exc})", file=sys.stderr)
        return None
    return mod.run_coordinator


def _load_worker():
    try:
        return importlib.import_module("bench_run.execution.worker")
    except ImportError as exc:
        print(f"error: {COORD_EXTRA_HINT}\n({exc})", file=sys.stderr)
        return None


def main(
    runner: Callable[[CellRun], None],
    argv: list[str] | None = None,
    *,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
    code_ref: str | None = None,
) -> int:
    import os

    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "archive":
        from bench_run.archive import archive_main

        return archive_main(raw[1:])
    if raw and raw[0] == "results":
        from bench_run.results_cli import results_main

        return results_main(raw[1:])
    if raw and raw[0] == "status":
        from bench_run.results_cli import status_main

        return status_main(raw[1:])
    if raw and raw[0] in ("stats", "figures"):
        from bench_run.report_cli import report_main

        return report_main(raw)

    parser = _build_parser()
    args = parser.parse_args(argv)
    log_to_console = not args.no_console_log
    tty_bar = not args.no_progress

    if args.preflight_hook and preflight_hook is None:
        try:
            preflight_hook = _load_callable(args.preflight_hook)
        except ConfigError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1

    resolved_ref = resolve_code_ref(code_ref if code_ref is not None else args.code_ref)
    if resolved_ref is not None:
        os.environ[CODE_REF_ENV] = resolved_ref
    resolved_ifp = resolve_inputs_fp(args.inputs_fp)
    if resolved_ifp is not None:
        os.environ[INPUTS_FP_ENV] = resolved_ifp
    if args.reuse is not None:
        os.environ[REUSE_ENV] = normalize_reuse(args.reuse)
    resolved_tags = _parse_tags(args.tags)

    if args.plan_run:
        if not args.config or len(args.config) != 1:
            print("error: --plan-run requires exactly one --config", file=sys.stderr)
            return 1
        try:
            from bench_run.reuse import plan_run

            out = plan_run(
                args.config[0],
                code_ref=resolved_ref,
                inputs_fp=resolved_ifp,
                cell_ids=args.cell_ids or None,
                phase_ids=args.phase_ids or None,
                resume=args.resume,
                name=args.name,
                reuse=args.reuse,
                tags=resolved_tags,
            )
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(out, indent=2))
        return 0

    if args.role == "coordinator":
        if not args.config:
            print("error: coordinator requires execution --config", file=sys.stderr)
            return 1
        if len(args.config) > 2:
            print(
                "error: coordinator expects execution config and optional experiment",
                file=sys.stderr,
            )
            return 1
        try:
            _epath, edata = _resolve_execution(args.config[0])
        except ConfigError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        exp: tuple[Path, str, dict] | None = None
        if len(args.config) == 2:
            try:
                exp = resolve_config_for_local(args.config[1])
            except ConfigError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
            except Exception as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        run_coordinator = _load_run_coordinator()
        if run_coordinator is None:
            return 1
        return run_coordinator(
            edata,
            runner,
            experiment=exp,
            resume=args.resume,
            name=args.name,
            cell_ids=args.cell_ids or None,
            phase_ids=args.phase_ids or None,
            until_done=bool(args.until_done),
            log_to_console=log_to_console,
            tty_bar=tty_bar,
        )

    if args.role == "worker":
        if not args.config or len(args.config) != 1:
            print("error: worker expects exactly one execution --config", file=sys.stderr)
            return 1
        try:
            _epath, edata = _resolve_execution(args.config[0])
        except ConfigError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        worker_exec = _load_worker()
        if worker_exec is None:
            return 1
        return worker_exec.run(
            edata,
            runner,
            until_done=bool(args.until_done),
            idle_polls=int(args.idle_polls),
            log_to_console=log_to_console,
            preflight_hook=preflight_hook,
        )

    # local
    if args.resume and not args.config:
        return local_exec.resume(
            args.resume,
            runner,
            log_to_console=log_to_console,
            tty_bar=tty_bar,
            preflight_hook=preflight_hook,
        )

    if not args.config:
        print("error: --config is required (unless --resume alone)", file=sys.stderr)
        return 1

    if len(args.config) != 1:
        print(
            f"error: local mode expects exactly one experiment config, got {len(args.config)}",
            file=sys.stderr,
        )
        return 1

    try:
        path, kind, data = resolve_config_for_local(args.config[0])
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.resume:
        return local_exec.resume(
            args.resume,
            runner,
            log_to_console=log_to_console,
            tty_bar=tty_bar,
            preflight_hook=preflight_hook,
        )

    try:
        return local_exec.run(
            path,
            kind,
            data,
            runner,
            name=args.name,
            cell_ids=args.cell_ids or None,
            phase_ids=args.phase_ids or None,
            log_to_console=log_to_console,
            tty_bar=tty_bar,
            preflight_hook=preflight_hook,
            tags=resolved_tags,
        )
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def console_main(argv: list[str] | None = None) -> int:
    """Console-script entry: require ``--runner PKG.MOD:FN`` then call ``main``."""
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "archive":
        from bench_run.archive import archive_main

        return archive_main(raw[1:])
    if raw and raw[0] == "results":
        from bench_run.results_cli import results_main

        return results_main(raw[1:])
    if raw and raw[0] == "status":
        from bench_run.results_cli import status_main

        return status_main(raw[1:])
    if raw and raw[0] in ("stats", "figures"):
        from bench_run.report_cli import report_main

        return report_main(raw)
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.runner:
        print("error: --runner PKG.MOD:FN is required for the bench-run console script", file=sys.stderr)
        return 1
    try:
        runner = _load_callable(args.runner)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"error: import failed: {exc}", file=sys.stderr)
        return 1
    hook = None
    if args.preflight_hook:
        try:
            hook = _load_callable(args.preflight_hook)
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    return main(runner, argv=argv, preflight_hook=hook)
