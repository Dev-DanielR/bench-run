"""results gc --stale marks abandoned running dirs."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bench_run.main import main
from bench_run.results_cli import list_stale_running, mark_stale, parse_older_than


def test_parse_older_than():
    assert parse_older_than("30m") == timedelta(minutes=30)
    assert parse_older_than("1h") == timedelta(hours=1)
    assert parse_older_than("2d") == timedelta(days=2)
    assert parse_older_than("90s") == timedelta(seconds=90)


def _write_meta(path: Path, *, status: str, updated_at: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "id": path.parent.name,
                "layer": "ablation",
                "status": status,
                "updated_at": updated_at,
                "created_at": updated_at,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def test_mark_stale_skips_fresh_and_marks_old(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    now = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)
    old = (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    fresh = (now - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old_dir = tmp_path / "results" / "ablation" / "20261203_old"
    fresh_dir = tmp_path / "results" / "ablation" / "20261203_fresh"
    _write_meta(old_dir / "metadata.json", status="running", updated_at=old)
    _write_meta(fresh_dir / "metadata.json", status="running", updated_at=fresh)

    # No heartbeat → legacy_unknown by default (pre-0.3.5).
    victims, legacy = list_stale_running(tmp_path, older_than=timedelta(hours=1), now=now)
    assert victims == []
    assert [v["id"] for v in legacy] == ["20261203_old"]

    victims, legacy = list_stale_running(
        tmp_path, older_than=timedelta(hours=1), now=now, include_legacy=True
    )
    assert [v["id"] for v in victims] == ["20261203_old"]
    assert legacy == []

    dry = mark_stale(victims, dry_run=True)
    assert dry["marked"] == 1
    assert json.loads((old_dir / "metadata.json").read_text())["status"] == "running"

    out = mark_stale(victims, dry_run=False)
    assert out["marked"] == 1
    meta = json.loads((old_dir / "metadata.json").read_text())
    assert meta["status"] == "stale"
    assert meta.get("finished_at")
    assert json.loads((fresh_dir / "metadata.json").read_text())["status"] == "running"


def test_results_cli_dry_run(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    old = "2020-01-01T00:00:00Z"
    d = tmp_path / "results" / "cell" / "old_cell"
    _write_meta(d / "metadata.json", status="running", updated_at=old)
    # layer in metadata for cell path
    meta = json.loads((d / "metadata.json").read_text())
    meta["layer"] = "cell"
    (d / "metadata.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    def runner(_run):
        pass

    code = main(runner, argv=["results", "gc", "--stale", "--older-than", "1h", "--dry-run"])
    assert code == 0
    captured = capsys.readouterr()
    printed = json.loads(captured.out)
    assert printed["dry_run"] is True
    assert printed["marked"] == 0
    assert len(printed.get("legacy_unknown") or []) == 1
    assert "no heartbeat" in captured.err

    code = main(
        runner,
        argv=["results", "gc", "--stale", "--older-than", "1h", "--dry-run", "--include-legacy"],
    )
    assert code == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["marked"] == 1
    assert json.loads((d / "metadata.json").read_text())["status"] == "running"


def _old_running(root: Path, name: str = "old_run", layer: str = "ablation") -> Path:
    d = root / "results" / layer / name
    _write_meta(d / "metadata.json", status="running", updated_at="2020-01-01T00:00:00Z")
    return d


def test_results_cli_root_disagrees_with_bench_run_root(tmp_path, monkeypatch, capsys):
    """--root and BENCH_RUN_ROOT differ: list and mark must both use --root."""
    target = tmp_path / "target"
    other = tmp_path / "other"
    other.mkdir()
    d = _old_running(target)
    monkeypatch.setenv("BENCH_RUN_ROOT", str(other))
    monkeypatch.chdir(other)

    def runner(_run):
        pass

    code = main(
        runner,
        argv=[
            "results",
            "gc",
            "--stale",
            "--older-than",
            "1h",
            "--root",
            str(target),
            "--include-legacy",
        ],
    )
    assert code == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["marked"] == 1
    assert "errors" not in printed
    assert json.loads((d / "metadata.json").read_text())["status"] == "stale"


def test_results_cli_root_must_be_directory(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))

    def runner(_run):
        pass

    code = main(
        runner,
        argv=["results", "gc", "--stale", "--older-than", "1h", "--root", str(tmp_path / "nope")],
    )
    assert code == 1
    assert "is not a directory" in capsys.readouterr().err


def test_mark_stale_reports_errors_not_silent_zero(tmp_path):
    """Persistence rooted elsewhere cannot touch the dir: surface it, never just ``marked: 0``."""
    from bench_run.persistence.local import LocalFsPersistence

    root = tmp_path / "ws"
    d = _old_running(root)
    elsewhere = tmp_path / "elsewhere"
    victims, _legacy = list_stale_running(
        root, older_than=timedelta(hours=1), include_legacy=True
    )
    out = mark_stale(victims, persistence=LocalFsPersistence(elsewhere))
    assert out["marked"] == 0
    assert len(out["errors"]) == 1
    assert json.loads((d / "metadata.json").read_text())["status"] == "running"
