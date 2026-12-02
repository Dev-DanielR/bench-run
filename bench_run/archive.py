"""Fingerprint archive GC and keep/pin helpers."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from bench_run.config import workspace_root
from bench_run.ledger.local import LocalFsLedger


def _completed_sort_key(entry: dict[str, Any]) -> str:
    return str(entry.get("completed_at") or entry.get("finished_at") or "")


def entry_is_kept(entry: dict[str, Any]) -> bool:
    """True when the entry is pinned against GC (``keep`` / ``pinned``)."""
    if entry.get("keep") is True or entry.get("pinned") is True:
        return True
    tag = str(entry.get("tag") or entry.get("keep_tag") or "").strip().lower()
    return tag in {"keep", "pin", "pinned"}


def apply_pin_flags(src: dict[str, Any], dest: dict[str, Any]) -> dict[str, Any]:
    """Copy pin-related fields from ``src`` onto ``dest``.

    Canonical mutator for new pins is ``set_fingerprint_keep`` (writes
    ``keep=True``). This helper preserves read-tolerant aliases when coercing
    index docs: ``keep``, ``pinned``, and ``tag`` / ``keep_tag``.
    """
    if src.get("keep") is True or src.get("pinned") is True:
        dest["keep"] = True
    if src.get("pinned") is True:
        dest["pinned"] = True
    tag = src.get("tag") or src.get("keep_tag")
    if tag:
        dest["tag"] = tag
    return dest


def select_gc_victims(
    entries: list[dict[str, Any]],
    *,
    keep: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split ``entries`` into (kept, removed) under keep-last-N + pin rules.

    Keep all pinned rows plus the newest ``keep`` unpinned rows. Older
    unpinned rows are removed. The bucket may exceed ``keep`` when pins exist.
    """
    if keep < 0:
        raise ValueError(f"keep must be >= 0, got {keep}")
    pinned = [e for e in entries if entry_is_kept(e)]
    unpinned = [e for e in entries if not entry_is_kept(e)]
    newest_first = sorted(unpinned, key=_completed_sort_key, reverse=True)
    keep_unpinned = newest_first[:keep]
    removed = newest_first[keep:]
    return pinned + keep_unpinned, removed


def gc_fingerprint_bucket(
    entries: list[dict[str, Any]],
    *,
    keep: int,
) -> dict[str, Any]:
    """Return a GC plan for one fingerprint bucket (pure; no IO)."""
    kept, removed = select_gc_victims(entries, keep=keep)
    return {
        "before": len(entries),
        "after": len(kept),
        "removed": len(removed),
        "kept_entries": kept,
        "removed_entries": removed,
        "pinned_remaining": sum(1 for e in kept if entry_is_kept(e)),
    }


def gc_local_archive(
    ledger: LocalFsLedger,
    *,
    keep: int = 5,
    dry_run: bool = False,
    fingerprint: str | None = None,
) -> dict[str, Any]:
    """Trim local fingerprint index buckets to ``keep`` (pins preserved).

    Does not delete cell result directories — only index entries under
    ``results/_index/fingerprints/``.
    """
    ledger._index_fingerprints()
    fps = [fingerprint] if fingerprint else sorted(ledger._fp_index.keys())
    buckets: list[dict[str, Any]] = []
    total_removed = 0
    for fp in fps:
        if fp not in ledger._fp_index:
            continue
        entries = list(ledger._fp_index.get(fp) or [])
        plan = gc_fingerprint_bucket(entries, keep=keep)
        bucket_report = {
            "fingerprint": fp,
            "before": plan["before"],
            "after": plan["after"],
            "removed": plan["removed"],
            "pinned_remaining": plan["pinned_remaining"],
            "removed_cell_ids": [e.get("cell_id") for e in plan["removed_entries"]],
        }
        buckets.append(bucket_report)
        total_removed += plan["removed"]
        if plan["removed"] and not dry_run:
            if plan["kept_entries"]:
                ledger._fp_index[fp] = plan["kept_entries"]
                ledger._persist_fp_index(fp)
            else:
                ledger._delete_fp_index(fp)
                bucket_report["deleted_index"] = True
    return {
        "ok": True,
        "dry_run": dry_run,
        "keep": keep,
        "buckets": buckets,
        "total_removed": total_removed,
    }


def set_fingerprint_keep(
    ledger: LocalFsLedger,
    *,
    fingerprint: str,
    cell_id: str,
    keep: bool = True,
) -> dict[str, Any]:
    """Set or clear the keep/pin flag on one index entry."""
    ledger._index_fingerprints()
    bucket = ledger._fp_index.get(fingerprint)
    if not bucket:
        raise KeyError(f"fingerprint not in archive index: {fingerprint}")
    cid = str(cell_id).strip()
    for entry in bucket:
        if str(entry.get("cell_id") or "").strip() == cid:
            entry["keep"] = bool(keep)
            if not keep:
                entry.pop("pinned", None)
            ledger._persist_fp_index(fingerprint)
            return {"ok": True, "fingerprint": fingerprint, "entry": dict(entry)}
    raise KeyError(f"cell_id {cid!r} not under fingerprint {fingerprint}")


def archive_main(argv: list[str] | None = None) -> int:
    """CLI: ``bench-run archive gc|keep …`` (no runner required)."""
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--root",
        default=None,
        help="Workspace root (else BENCH_RUN_ROOT / cwd)",
    )
    p = argparse.ArgumentParser(
        prog="bench-run archive",
        description="Fingerprint archive maintenance (index only; cells kept on disk).",
        parents=[shared],
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    gc_p = sub.add_parser(
        "gc",
        parents=[shared],
        help="Trim index buckets to keep-last-N (pins preserved)",
    )
    gc_p.add_argument(
        "--keep",
        type=int,
        default=5,
        metavar="N",
        help="Max newest unpinned entries per fingerprint (default 5); pins always kept",
    )
    gc_p.add_argument(
        "--dry-run",
        action="store_true",
        help="Report victims without rewriting index docs",
    )
    gc_p.add_argument(
        "--fingerprint",
        default=None,
        metavar="FP",
        help="Limit GC to one fingerprint key",
    )

    keep_p = sub.add_parser(
        "keep",
        parents=[shared],
        help="Pin or unpin an index entry against GC",
    )
    keep_p.add_argument("--fingerprint", required=True, metavar="FP")
    keep_p.add_argument("--cell-id", required=True, metavar="ID")
    keep_p.add_argument(
        "--clear",
        action="store_true",
        help="Clear keep/pin (default is set keep=true)",
    )

    args = p.parse_args(argv)
    root = Path(args.root).resolve() if args.root else workspace_root()
    ledger = LocalFsLedger(root)

    try:
        if args.cmd == "gc":
            if args.keep < 0:
                print("error: --keep must be >= 0", file=sys.stderr)
                return 1
            out = gc_local_archive(
                ledger,
                keep=args.keep,
                dry_run=bool(args.dry_run),
                fingerprint=args.fingerprint,
            )
        else:
            out = set_fingerprint_keep(
                ledger,
                fingerprint=args.fingerprint,
                cell_id=args.cell_id,
                keep=not args.clear,
            )
    except KeyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(out, indent=2))
    return 0
