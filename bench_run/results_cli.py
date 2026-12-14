"""Result-directory CLI: ``gc``, ``ls``, ``show``, ``status`` (never deletes)."""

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
from bench_run.heartbeat import last_heartbeat, read_liveness, read_progress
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


def _age_s(ts: datetime | None, now: datetime) -> float | None:
    if ts is None:
        return None
    return max(0.0, (now - ts).total_seconds())


def _iter_result_dirs(root: Path, layers: tuple[str, ...] | None = None):
    results = Path(root) / "results"
    if not results.is_dir():
        return
    for layer in layers or _LAYER_DIRS:
        parent = results / layer
        if not parent.is_dir():
            continue
        for d in sorted(parent.iterdir()):
            if d.is_dir():
                yield layer, d


def _load_meta(d: Path) -> dict[str, Any] | None:
    meta_path = d / "metadata.json"
    if not meta_path.is_file():
        return None
    try:
        return json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _tail_log_line(d: Path, max_bytes: int = 4096) -> str | None:
    log = d / "log.txt"
    if not log.is_file():
        return None
    try:
        data = log.read_bytes()
        if len(data) > max_bytes:
            data = data[-max_bytes:]
        text = data.decode("utf-8", errors="replace")
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return lines[-1] if lines else None
    except OSError:
        return None


def _timing_note(
    cpu_s: float | None,
    wall_s: float | None,
    *,
    paused_s: float | None = None,
    active_s: float | None = None,
) -> tuple[float | None, str | None]:
    """Soft timing label for ``results show``.

    Prefer ``paused_s`` fraction of wall when known; else cpu/wall ratio.
    """
    note = None
    ratio = None
    denom = active_s if active_s is not None and active_s > 0 else wall_s
    if cpu_s is not None and denom is not None and denom > 0:
        ratio = float(cpu_s) / float(denom)
    if (
        paused_s is not None
        and wall_s is not None
        and wall_s > 0
        and float(paused_s) / float(wall_s) >= 0.05
    ):
        note = "paused"
    elif ratio is not None and wall_s is not None and wall_s > 0 and float(cpu_s or 0) / float(wall_s) < 0.05:
        note = "suspended_or_io"
    elif ratio is not None and ratio > 1.5:
        note = "threaded"
    return ratio, note


def list_stale_running(
    root: Path,
    *,
    older_than: timedelta,
    now: datetime | None = None,
    include_legacy: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Find abandoned ``running`` dirs.

    Returns ``(victims, legacy_unknown)``. Dirs with no heartbeat file are
    ``legacy_unknown`` unless ``include_legacy`` (then they use ``updated_at`` only).
    """
    now = now or datetime.now(timezone.utc)
    cutoff = now - older_than
    hits: list[dict[str, Any]] = []
    legacy: list[dict[str, Any]] = []
    for layer, d in _iter_result_dirs(root):
        meta = _load_meta(d)
        if not meta or meta.get("status") != "running":
            continue
        updated = _parse_iso(meta.get("updated_at") or meta.get("created_at"))
        if updated is None:
            continue
        beat = last_heartbeat(d)
        entry = {
            "id": meta.get("id") or d.name,
            "layer": meta.get("layer") or layer,
            "path": str(d),
            "updated_at": meta.get("updated_at"),
            "status": "running",
            "has_heartbeat": beat is not None,
        }
        if beat is None:
            # Pre-heartbeat bench-run (or disabled HB): cannot tell live vs dead.
            if not include_legacy:
                if updated <= cutoff:
                    legacy.append(entry)
                continue
            last_seen = updated
        else:
            last_seen = max(updated, datetime.fromtimestamp(beat, tz=timezone.utc))
        if last_seen > cutoff:
            continue
        hits.append(entry)
    return hits, legacy


def count_abandoned_running(
    root: Path,
    *,
    older_than: timedelta | None = None,
) -> int:
    """Count running dirs that look abandoned (for plan-run nudge)."""
    older = older_than or timedelta(hours=1)
    victims, legacy = list_stale_running(root, older_than=older, include_legacy=False)
    # legacy without heartbeat that are old also count as "look abandoned"
    return len(victims) + len(legacy)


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


def list_results(
    root: Path,
    *,
    layer: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    layers = (layer,) if layer else _LAYER_DIRS
    out: list[dict[str, Any]] = []
    for lyr, d in _iter_result_dirs(root, layers):
        meta = _load_meta(d)
        if not meta:
            continue
        st = str(meta.get("status") or "")
        if status and st != status:
            continue
        entry: dict[str, Any] = {
            "id": meta.get("id") or d.name,
            "name": meta.get("name"),
            "layer": meta.get("layer") or lyr,
            "status": st,
            "created_at": meta.get("created_at"),
            "updated_at": meta.get("updated_at"),
            "finished_at": meta.get("finished_at"),
            "path": str(d),
            "bench_run_version": meta.get("bench_run_version"),
        }
        # Cheap counts from sibling manifests when present
        for fname, key in (
            ("manifest.json", "cells"),
            ("phases.json", "phases"),
            ("paths.json", "paths"),
        ):
            p = d / fname
            if not p.is_file():
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            items = data.get(key) if isinstance(data, dict) else None
            if isinstance(items, list):
                entry[f"n_{key}"] = len(items)
                if key == "cells":
                    done = sum(1 for c in items if (c.get("completed_cell_ids") or []))
                    entry["cells_with_runs"] = done
                    target = sum(int(c.get("target_repeats") or 0) for c in items)
                    completed = sum(len(c.get("completed_cell_ids") or []) for c in items)
                    entry["repeats_complete"] = completed
                    entry["repeats_target"] = target
        out.append(entry)
    return out


def resolve_result_dir(root: Path, ident: str) -> Path:
    """Resolve a result directory by path or id under ``root/results/*``."""
    cand = Path(ident)
    if cand.is_dir():
        return cand.resolve()
    if not cand.is_absolute():
        for base in (Path.cwd(), Path(root), Path(root) / "results"):
            hit = base / cand
            if hit.is_dir():
                return hit.resolve()
    dirs: list[Path] = []
    for _, d in _iter_result_dirs(root):
        meta = _load_meta(d)
        if meta and (meta.get("id") == ident or d.name == ident or d.name.endswith(ident)):
            dirs.append(d)
    if not dirs:
        searched = [
            str(Path(root) / "results" / layer) for layer in _LAYER_DIRS
        ]
        raise FileNotFoundError(
            f"no result dir matching {ident!r}; searched under {', '.join(searched)} "
            f"(workspace root={root})"
        )
    return dirs[0]


def show_result(root: Path, ident: str) -> dict[str, Any]:
    """Resolve by id or path; return metadata + stats/compare summary."""
    d = resolve_result_dir(root, ident)
    meta = _load_meta(d) or {}
    out: dict[str, Any] = {
        "id": meta.get("id") or d.name,
        "path": str(d),
        "metadata": meta,
    }
    stats_path = d / "stats.json"
    compare_path = d / "compare.json"
    if stats_path.is_file():
        try:
            stats = json.loads(stats_path.read_text(encoding="utf-8"))
            cells = stats.get("cells") or {}
            table: dict[str, Any] = {}
            for cid, cell in cells.items():
                row: dict[str, Any] = {"n_runs": cell.get("n")}
                for mk, mv in cell.items():
                    if mk == "n" or not isinstance(mv, dict):
                        continue
                    item: dict[str, Any] = {
                        "n": mv.get("n"),
                        "n_missing": mv.get("n_missing"),
                        "reached_fraction": mv.get("reached_fraction"),
                    }
                    if "mean" in mv:
                        item["mean"] = mv["mean"]
                        item["std"] = mv.get("std")
                    row[mk] = item
                table[cid] = row
            out["stats_table"] = table
        except (OSError, json.JSONDecodeError):
            pass
    if compare_path.is_file():
        try:
            out["compare"] = json.loads(compare_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    timing = _collect_timing(root, d, meta)
    if timing:
        out["timing"] = timing
    return out


def _cell_metrics_paths(root: Path, cell_ids: list[str]) -> list[Path]:
    """Locate sealed metrics.json for attempt ids under results/cell/."""
    cell_root = Path(root) / "results" / "cell"
    paths: list[Path] = []
    if not cell_root.is_dir():
        return paths
    wanted = set(cell_ids)
    for d in cell_root.iterdir():
        if not d.is_dir():
            continue
        meta = _load_meta(d)
        rid = (meta or {}).get("id") or d.name
        if rid in wanted or d.name in wanted:
            p = d / "metrics.json"
            if p.is_file():
                paths.append(p)
    return paths


def _collect_timing(root: Path, d: Path, meta: dict[str, Any]) -> dict[str, Any] | None:
    """Soft cpu/wall/pause signal from this dir or child cell attempts (ablation/matrix)."""
    samples: list[dict[str, float | None]] = []

    def _add_from_metrics(path: Path) -> None:
        try:
            m = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        cell = (m or {}).get("cell") or {}
        def _f(key: str) -> float | None:
            v = cell.get(key)
            return float(v) if isinstance(v, (int, float)) else None

        row = {
            "cpu_s": _f("cpu_s"),
            "wall_s": _f("wall_s"),
            "paused_s": _f("paused_s"),
            "active_s": _f("active_s"),
        }
        if any(v is not None for v in row.values()):
            samples.append(row)

    own = d / "metrics.json"
    if own.is_file():
        _add_from_metrics(own)

    child_metas: list[dict[str, Any]] = []
    if not samples:
        cell_ids: list[str] = []
        for fname, key in (("manifest.json", "cells"), ("paths.json", "paths")):
            p = d / fname
            if not p.is_file():
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            for entry in data.get(key) or []:
                if not isinstance(entry, dict):
                    continue
                for rid in entry.get("completed_cell_ids") or []:
                    cell_ids.append(str(rid))
                tip = entry.get("tip_cell_id")
                if tip:
                    cell_ids.append(str(tip))
        for mp in _cell_metrics_paths(root, cell_ids):
            _add_from_metrics(mp)
            try:
                cm = _load_meta(mp.parent)
                if cm:
                    child_metas.append(cm)
            except Exception:
                pass

    paused_meta = meta.get("paused_s")
    active_meta = meta.get("active_s")
    wall_meta = meta.get("wall_s")

    if not samples and paused_meta is None and wall_meta is None:
        return None

    def _mean(key: str) -> float | None:
        vals = [s[key] for s in samples if s.get(key) is not None]
        return sum(vals) / len(vals) if vals else None  # type: ignore[arg-type]

    cpu_mean = _mean("cpu_s")
    wall_mean = _mean("wall_s")
    paused_mean = _mean("paused_s")
    active_mean = _mean("active_s")
    if wall_mean is None and isinstance(wall_meta, (int, float)):
        wall_mean = float(wall_meta)
    if paused_mean is None and isinstance(paused_meta, (int, float)):
        paused_mean = float(paused_meta)
    if active_mean is None and isinstance(active_meta, (int, float)):
        active_mean = float(active_meta)

    ratio, note = _timing_note(
        cpu_mean, wall_mean, paused_s=paused_mean, active_s=active_mean
    )
    out: dict[str, Any] = {
        "cpu_s": cpu_mean,
        "wall_s": wall_mean,
        "paused_s": paused_mean,
        "active_s": active_mean,
        "cpu_wall_ratio": ratio,
        "timing_note": note,
        "n_samples": max(len(samples), 1 if wall_mean is not None or paused_mean is not None else 0),
        "source": "cell" if (d / "metrics.json").is_file() and len(samples) == 1 else "attempts",
    }
    # Env mismatch across sibling attempts (same ablation cell).
    envs = []
    for cm in child_metas:
        e = cm.get("env")
        if isinstance(e, dict) and e:
            envs.append(json.dumps(e, sort_keys=True))
    if meta.get("env") and not envs:
        pass
    elif len(set(envs)) > 1:
        out["env_mismatch"] = True
        out["env_variants"] = len(set(envs))
    return out


def status_running(root: Path, *, now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    out: list[dict[str, Any]] = []
    for layer, d in _iter_result_dirs(root):
        meta = _load_meta(d)
        if not meta or meta.get("status") != "running":
            continue
        created = _parse_iso(meta.get("created_at"))
        updated = _parse_iso(meta.get("updated_at") or meta.get("created_at"))
        beat = last_heartbeat(d)
        beat_dt = datetime.fromtimestamp(beat, tz=timezone.utc) if beat is not None else None
        progress = read_progress(d)
        liveness = read_liveness(d)
        entry: dict[str, Any] = {
            "id": meta.get("id") or d.name,
            "name": meta.get("name"),
            "layer": meta.get("layer") or layer,
            "status": "running",
            "path": str(d),
            "created_at": meta.get("created_at"),
            "updated_at": meta.get("updated_at"),
            "age_s": _age_s(created, now),
            "updated_age_s": _age_s(updated, now),
            "heartbeat_age_s": _age_s(beat_dt, now) if beat_dt else None,
            "has_heartbeat": beat is not None,
            "last_log_line": _tail_log_line(d),
            "progress": progress,
            "liveness": liveness,
            "paused_s": (liveness or {}).get("paused_s") if liveness else None,
        }
        # repeat hints from manifest
        man = d / "manifest.json"
        if man.is_file():
            try:
                data = json.loads(man.read_text(encoding="utf-8"))
                cells = data.get("cells") or []
                completed = sum(len(c.get("completed_cell_ids") or []) for c in cells)
                target = sum(int(c.get("target_repeats") or 0) for c in cells)
                entry["repeats"] = f"{completed}/{target}" if target else None
            except (OSError, json.JSONDecodeError):
                pass
        out.append(entry)
    return out


def results_main(argv: list[str] | None = None) -> int:
    """CLI: ``bench-run results gc|ls|show|status`` (no runner required)."""
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--root",
        default=None,
        help="Workspace root (else BENCH_RUN_ROOT / cwd)",
    )
    p = argparse.ArgumentParser(
        prog="bench-run results",
        description="Result-directory inspection and maintenance (never deletes).",
        parents=[shared],
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    gc_p = sub.add_parser("gc", parents=[shared], help="Mark abandoned running dirs as stale")
    gc_p.add_argument("--stale", action="store_true", required=True, help="Select status=running dirs")
    gc_p.add_argument(
        "--older-than",
        required=True,
        metavar="DURATION",
        help="Age threshold on last-seen (e.g. 30m, 1h, 2d)",
    )
    gc_p.add_argument("--dry-run", action="store_true", help="Report without rewriting metadata")
    gc_p.add_argument(
        "--include-legacy",
        action="store_true",
        help="Also mark pre-heartbeat dirs using updated_at alone (default: list as legacy_unknown)",
    )

    ls_p = sub.add_parser("ls", parents=[shared], help="List result directories")
    ls_p.add_argument("--layer", choices=_LAYER_DIRS, default=None)
    ls_p.add_argument("--status", default=None, help="Filter by metadata.status")

    show_p = sub.add_parser("show", parents=[shared], help="Show one result (id or path)")
    show_p.add_argument("id", help="Result id, directory name, or path")

    sub.add_parser("status", parents=[shared], help="List running jobs with heartbeat/progress")

    args = p.parse_args(argv)
    root = Path(args.root).resolve() if args.root else workspace_root()
    if not root.is_dir():
        print(f"error: --root {str(root)!r} is not a directory", file=sys.stderr)
        return 1
    if not (root / "results").is_dir():
        print(f"warning: no results/ directory under {str(root)!r}", file=sys.stderr)

    if args.cmd == "gc":
        try:
            older = parse_older_than(args.older_than)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        victims, legacy = list_stale_running(
            root,
            older_than=older,
            include_legacy=bool(args.include_legacy),
        )
        out = mark_stale(
            victims,
            dry_run=bool(args.dry_run),
            persistence=LocalFsPersistence(root),
        )
        if legacy:
            out["legacy_unknown"] = legacy
            print(
                f"warning: {len(legacy)} running dir(s) have no heartbeat file "
                f"(pre-0.3.5 or HB disabled); skipped. Pass --include-legacy to mark them.",
                file=sys.stderr,
            )
        print(json.dumps(out, indent=2))
        if out.get("errors"):
            print(
                f"error: {len(out['errors'])} result dir(s) could not be updated",
                file=sys.stderr,
            )
            return 1
        return 0

    if args.cmd == "ls":
        print(json.dumps(list_results(root, layer=args.layer, status=args.status), indent=2))
        return 0

    if args.cmd == "show":
        try:
            print(json.dumps(show_result(root, args.id), indent=2))
        except FileNotFoundError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        return 0

    if args.cmd == "status":
        print(json.dumps(status_running(root), indent=2))
        return 0

    print("error: unknown results command", file=sys.stderr)
    return 1


def status_main(argv: list[str] | None = None) -> int:
    """Top-level ``bench-run status`` alias for ``results status``."""
    return results_main(["status", *(argv or [])])
