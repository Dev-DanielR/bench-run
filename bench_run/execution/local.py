"""Local in-process drive: run / ablation / campaign / matrix + resume."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable

from bench_run.config import workspace_root
from bench_run.layers.campaign import CampaignRun
from bench_run.layers.ablation import AblationRun
from bench_run.layers.cell import CellRun, PreflightCancel
from bench_run.layers.matrix import MatrixRun
from bench_run.collector.local import LocalCollector
from bench_run.persistence.local import LocalFsPersistence


def make_local_collector(*, log_to_console: bool, tty_bar: bool) -> LocalCollector:
    return LocalCollector(
        log_to_console=log_to_console,
        tty_bar=tty_bar,
        persistence=LocalFsPersistence(),
    )


def _read_resume_metadata(results_dir: Path) -> dict[str, Any]:
    p = LocalFsPersistence()
    return json.loads(p.read_path(results_dir / "metadata.json").decode("utf-8"))


def layer_exit_code(layer: Any) -> int:
    status = getattr(layer, "status", None)
    if status == "cancelled":
        return 3
    if status == "failed":
        return 2
    if hasattr(layer, "_manifest") and isinstance(getattr(layer, "_manifest", None), dict):
        cells = layer._manifest.get("cells") or []
        if cells:
            any_cancel = any(c.get("status") == "cancelled" for c in cells)
            any_fail = any(c.get("status") == "failed" for c in cells)
            any_ok = any(c.get("status") == "ok" for c in cells)
            if any_cancel and not any_ok:
                return 3
            if any_fail and not any_ok:
                return 2
        nodes = layer._manifest.get("nodes") or []
        if nodes:
            any_cancel = any(n.get("status") == "cancelled" for n in nodes)
            any_fail = any(n.get("status") == "failed" for n in nodes)
            any_ok = any(n.get("status") == "ok" for n in nodes)
            if any_cancel and not any_ok:
                return 3
            if any_fail and not any_ok:
                return 2
    return 0


def _drive_run(
    path: Path,
    runner: Callable[[CellRun], None],
    *,
    name: str | None,
    log_to_console: bool,
    tty_bar: bool,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
    tags: list[str] | None = None,
) -> int:
    collector = make_local_collector(log_to_console=log_to_console, tty_bar=tty_bar)
    try:
        with CellRun(
            path,
            name=name,
            collector=collector,
            preflight_hook=preflight_hook,
            tags=tags,
        ) as run:
            run.preflight()
            run.progress_line(f"run body start id={run.id}")
            with run.progress_bar(None, title=f"run:{run.config_stem}"):
                runner(run)
            run.progress_line(f"run body end status={run.status}")
        if run.status == "cancelled":
            return 3
        if run.status == "failed":
            return 2
        return 0
    except PreflightCancel:
        return 3


def _drive_ablation(
    path: Path,
    runner: Callable[[CellRun], None],
    *,
    name: str | None,
    cell_ids: list[str] | None,
    log_to_console: bool,
    tty_bar: bool,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
    tags: list[str] | None = None,
) -> int:
    collector = make_local_collector(log_to_console=log_to_console, tty_bar=tty_bar)
    ablation = AblationRun(
        path,
        name=name,
        cell_ids=cell_ids,
        collector=collector,
        preflight_hook=preflight_hook,
        tags=tags,
    )
    ablation.execute(runner)
    return layer_exit_code(ablation)


def _drive_campaign(
    path: Path,
    runner: Callable[[CellRun], None],
    *,
    name: str | None,
    phase_ids: list[str] | None,
    log_to_console: bool,
    tty_bar: bool,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
    tags: list[str] | None = None,
) -> int:
    collector = make_local_collector(log_to_console=log_to_console, tty_bar=tty_bar)
    campaign = CampaignRun(
        path,
        name=name,
        phase_ids=phase_ids,
        collector=collector,
        preflight_hook=preflight_hook,
        tags=tags,
    )
    campaign.execute(runner)
    return layer_exit_code(campaign)


def _drive_matrix(
    path: Path,
    runner: Callable[[CellRun], None],
    *,
    name: str | None,
    phase_ids: list[str] | None,
    log_to_console: bool,
    tty_bar: bool,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
    tags: list[str] | None = None,
) -> int:
    collector = make_local_collector(log_to_console=log_to_console, tty_bar=tty_bar)
    matrix = MatrixRun(
        path,
        name=name,
        phase_ids=phase_ids,
        collector=collector,
        preflight_hook=preflight_hook,
        tags=tags,
    )
    matrix.execute(runner)
    return layer_exit_code(matrix)


def run(
    experiment: Path,
    kind: str,
    data: dict,
    runner: Callable[[CellRun], None],
    *,
    name: str | None = None,
    cell_ids: list[str] | None = None,
    phase_ids: list[str] | None = None,
    log_to_console: bool = True,
    tty_bar: bool = True,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
    tags: list[str] | None = None,
) -> int:
    """Drive a local experiment. ``data`` is unused today (path carries config)."""
    del data  # resolved by layer constructors from path
    try:
        if kind == "cell":
            return _drive_run(
                experiment,
                runner,
                name=name,
                log_to_console=log_to_console,
                tty_bar=tty_bar,
                preflight_hook=preflight_hook,
                tags=tags,
            )
        if kind == "ablation":
            return _drive_ablation(
                experiment,
                runner,
                name=name,
                cell_ids=cell_ids,
                log_to_console=log_to_console,
                tty_bar=tty_bar,
                preflight_hook=preflight_hook,
                tags=tags,
            )
        if kind == "campaign":
            return _drive_campaign(
                experiment,
                runner,
                name=name,
                phase_ids=phase_ids,
                log_to_console=log_to_console,
                tty_bar=tty_bar,
                preflight_hook=preflight_hook,
                tags=tags,
            )
        if kind == "matrix":
            return _drive_matrix(
                experiment,
                runner,
                name=name,
                phase_ids=phase_ids,
                log_to_console=log_to_console,
                tty_bar=tty_bar,
                preflight_hook=preflight_hook,
                tags=tags,
            )
        print(f"error: unsupported config kind {kind!r} for local mode", file=sys.stderr)
        return 1
    except PreflightCancel:
        return 3


def resume(
    results_dir: Path | str,
    runner: Callable[[CellRun], None],
    *,
    log_to_console: bool = True,
    tty_bar: bool = True,
    preflight_hook: Callable[[CellRun], bool | None] | None = None,
) -> int:
    d = Path(results_dir)
    if not d.is_absolute():
        d = workspace_root() / d
    if not d.is_dir():
        print(f"error: resume dir not found: {results_dir}", file=sys.stderr)
        return 1
    try:
        meta = _read_resume_metadata(d)
    except (KeyError, ValueError):
        print(f"error: no metadata.json in {results_dir}", file=sys.stderr)
        return 1

    layer = meta.get("layer")
    status = meta.get("status")
    collector = make_local_collector(log_to_console=log_to_console, tty_bar=tty_bar)

    if layer == "cell":
        if status in ("complete", "failed", "cancelled"):
            return 0
        run_obj = CellRun.resume(d, collector=collector)
        if run_obj is None:
            return 0
        try:
            with run_obj.progress_bar(None, title=f"run:{run_obj.config_stem}"):
                runner(run_obj)
            if run_obj.status == "running":
                run_obj.complete()
        except Exception as exc:
            run_obj.fail(exc)
            return 2
        return 0 if run_obj.status == "complete" else (3 if run_obj.status == "cancelled" else 2)

    if layer == "ablation":
        ablation = AblationRun.resume(d, collector=collector, preflight_hook=preflight_hook)
        if ablation.status in ("complete", "cancelled"):
            return 0
        ablation.execute(runner)
        return layer_exit_code(ablation)

    if layer == "campaign":
        campaign = CampaignRun.resume(d, collector=collector, preflight_hook=preflight_hook)
        if campaign.status in ("complete", "cancelled"):
            return 0
        campaign.execute(runner)
        return layer_exit_code(campaign)

    if layer == "matrix":
        matrix = MatrixRun.resume(d, collector=collector, preflight_hook=preflight_hook)
        if matrix.status in ("complete", "cancelled"):
            return 0
        matrix.execute(runner)
        return layer_exit_code(matrix)

    print(f"error: unknown layer {layer!r}", file=sys.stderr)
    return 1
