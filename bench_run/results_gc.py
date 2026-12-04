"""Mark abandoned ``running`` result dirs as ``stale`` (never deletes)."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from bench_run.config import workspace_root
from bench_run.fs import utc_now_iso
from bench_run.heartbeat import last_heartbeat
from bench_run.persistence.local import LocalFsPersistence

_LAYER_DIRS = ("cell", "ablation", "campaign", "matrix")
_DURATION_RE = re.compile(r"^(\d+)\s*([smhd])$", re.IGNORECASE)


def parse_older_than(raw: str) -> timedelta:
    """Parse ``30m``, ``1h``, ``2d``, ``90s`` into a timedelta."""
    s = str(raw).strip()
    m = _DURATION_RE.match(s)
    if not m:
        raise ValueError(f"invalid --older-than {raw!r}; use e.g. 30m, 1h, 2d, 90s")
    n = int(m.group(1))
    unit = m.group(2).lower()
    if unit == "s":
        return timedelta(seconds=n)
    if unit == "m":
        return timedelta(minutes=n)
    if unit == "h":
        return timedelta(hours=n)
    return timedelta(days=n)


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts or not isinstance(ts, str):
        return None
    text = ts.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def list_stale_running(
    root: Path,
    *,
    older_than: timedelta,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Find ``results/<layer>/*/metadata.json`` with status running and no sign of life.

    Last seen is the newest of ``updated_at`` (or ``created_at``) and the mtime of the
    run's ``heartbeat`` file (see ``bench_run.heartbeat``), so live jobs are skipped.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = now - older_than
    results = Path(root) / "results"
    hits: list[dict[str, Any]] = []
    if not results.is_dir():
        return hits
    for layer in _LAYER_DIRS:
        parent = results / layer
        if not parent.is_dir():
            continue
        for d in sorted(parent.iterdir()):
            if not d.is_dir():
                continue
            meta_path = d / "metadata.json"
            if not meta_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if meta.get("status") != "running":
                continue
            updated = _parse_iso(meta.get("updated_at") or meta.get("created_at"))
            if updated is None:
                continue
            beat = last_heartbeat(d)
            if beat is not None:
                updated = max(updated, datetime.fromtimestamp(beat, tz=timezone.utc))
            if updated > cutoff:
                continue
            hits.append(
                {
                    "id": meta.get("id") or d.name,
                    "layer": meta.get("layer") or layer,
                    "path": str(d),
                    "updated_at": meta.get("updated_at"),
                    "status": "running",
                }
            )
    return hits


def mark_stale(
    victims: list[dict[str, Any]],
    *,
    dry_run: bool = False,
    persistence: LocalFsPersistence | None = None,
) -> dict[str, Any]:
    """Rewrite metadata status to ``stale``. Does not delete directories."""
    pers = persistence or LocalFsPersistence()
    marked: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for v in victims:
        path = Path(v["path"])
        meta_path = path / "metadata.json"
        try:
            meta = json.loads(pers.read_path(meta_path).decode("utf-8"))
        except (OSError, KeyError, json.JSONDecodeError, ValueError) as exc:
            errors.append({"path": str(path), "error": f"{type(exc).__name__}: {exc}"})
            continue
        if meta.get("status") != "running":
            continue
        entry = {
            "id": meta.get("id") or path.name,
            "layer": meta.get("layer"),
            "path": str(path),
            "updated_at": meta.get("updated_at"),
        }
        if not dry_run:
            now = utc_now_iso()
            meta["status"] = "stale"
            meta["updated_at"] = now
            if not meta.get("finished_at"):
                meta["finished_at"] = now
            data = (json.dumps(meta, indent=2) + "\n").encode("utf-8")
            try:
                pers.put(pers.key_for(meta_path), data)
            except (OSError, ValueError) as exc:
                errors.append({"path": str(path), "error": f"{type(exc).__name__}: {exc}"})
                continue
            entry["status"] = "stale"
        else:
            entry["status"] = "running"
        marked.append(entry)
    out: dict[str, Any] = {
        "dry_run": dry_run,
        "marked": len(marked),
        "entries": marked,
    }
    if errors:
        out["errors"] = errors
    return out


def results_main(argv: list[str] | None = None) -> int:
    """CLI: ``bench-run results gc --stale …`` (no runner required)."""
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--root",
        default=None,
        help="Workspace root (else BENCH_RUN_ROOT / cwd)",
    )
    p = argparse.ArgumentParser(
        prog="bench-run results",
        description="Result-directory maintenance (metadata only; never deletes).",
        parents=[shared],
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    gc_p = sub.add_parser(
        "gc",
        parents=[shared],
        help="Mark abandoned running result dirs as stale",
    )
    gc_p.add_argument(
        "--stale",
        action="store_true",
        required=True,
        help="Select result dirs stuck in status=running",
    )
    gc_p.add_argument(
        "--older-than",
        required=True,
        metavar="DURATION",
        help="Age threshold on updated_at (e.g. 30m, 1h, 2d)",
    )
    gc_p.add_argument(
        "--dry-run",
        action="store_true",
        help="Report victims without rewriting metadata",
    )

    args = p.parse_args(argv)
    root = Path(args.root).resolve() if args.root else workspace_root()
    if not root.is_dir():
        print(f"error: --root {str(root)!r} is not a directory", file=sys.stderr)
        return 1
    if not (root / "results").is_dir():
        print(f"warning: no results/ directory under {str(root)!r}", file=sys.stderr)

    try:
        older = parse_older_than(args.older_than)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.cmd == "gc":
        victims = list_stale_running(root, older_than=older)
        # Bind persistence to the same root we scanned (not workspace_root()), so
        # --root and BENCH_RUN_ROOT/cwd can disagree without silently skipping dirs.
        out = mark_stale(
            victims,
            dry_run=bool(args.dry_run),
            persistence=LocalFsPersistence(root),
        )
        print(json.dumps(out, indent=2))
        if out.get("errors"):
            print(f"error: {len(out['errors'])} result dir(s) could not be updated", file=sys.stderr)
            return 1
        return 0

    print("error: unknown results command", file=sys.stderr)
    return 1
