"""results gc --stale marks abandoned running dirs."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bench_run.main import main
from bench_run.results_gc import list_stale_running, mark_stale, parse_older_than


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

    victims = list_stale_running(tmp_path, older_than=timedelta(hours=1), now=now)
    assert [v["id"] for v in victims] == ["20261203_old"]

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
    printed = json.loads(capsys.readouterr().out)
    assert printed["dry_run"] is True
    assert printed["marked"] == 1
    assert json.loads((d / "metadata.json").read_text())["status"] == "running"
