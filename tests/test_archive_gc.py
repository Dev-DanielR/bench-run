"""Fingerprint archive GC (keep-last-N + pins)."""

from __future__ import annotations

import json

from bench_run.archive import (
    apply_pin_flags,
    archive_main,
    entry_is_kept,
    gc_fingerprint_bucket,
    gc_local_archive,
    select_gc_victims,
    set_fingerprint_keep,
)
from bench_run.ledger.local import LocalFsLedger


def test_select_gc_victims_keeps_newest():
    entries = [
        {"cell_id": "a", "completed_at": "2020-01-01T00:00:00Z"},
        {"cell_id": "b", "completed_at": "2021-01-01T00:00:00Z"},
        {"cell_id": "c", "completed_at": "2022-01-01T00:00:00Z"},
    ]
    kept, removed = select_gc_victims(entries, keep=2)
    assert {e["cell_id"] for e in kept} == {"b", "c"}
    assert {e["cell_id"] for e in removed} == {"a"}


def test_pins_survive_over_cap():
    entries = [
        {"cell_id": "old", "completed_at": "2020-01-01T00:00:00Z", "keep": True},
        {"cell_id": "mid", "completed_at": "2021-01-01T00:00:00Z"},
        {"cell_id": "new", "completed_at": "2022-01-01T00:00:00Z"},
    ]
    plan = gc_fingerprint_bucket(entries, keep=1)
    ids = {e["cell_id"] for e in plan["kept_entries"]}
    assert "old" in ids
    assert "new" in ids
    assert plan["removed"] == 1
    assert plan["removed_entries"][0]["cell_id"] == "mid"


def test_entry_is_kept_aliases():
    assert entry_is_kept({"keep": True})
    assert entry_is_kept({"pinned": True})
    assert entry_is_kept({"tag": "keep"})
    assert not entry_is_kept({"cell_id": "x"})


def test_apply_pin_flags():
    dest: dict = {"cell_id": "c1"}
    apply_pin_flags({"keep": True}, dest)
    assert dest == {"cell_id": "c1", "keep": True}

    dest2: dict = {"cell_id": "c2"}
    apply_pin_flags({"pinned": True}, dest2)
    assert dest2["keep"] is True
    assert dest2["pinned"] is True

    dest3: dict = {"cell_id": "c3"}
    apply_pin_flags({"tag": "keep"}, dest3)
    assert dest3.get("keep") is None  # tag alone; entry_is_kept still True
    assert dest3["tag"] == "keep"
    assert entry_is_kept(dest3)


def test_gc_local_archive_persists(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    ledger = LocalFsLedger(tmp_path)
    fp = "sha256:deadbeef"
    entries = [
        {"cell_id": f"c{i}", "completed_at": f"2020-01-0{i+1}T00:00:00Z"}
        for i in range(4)
    ]
    ledger._fp_index[fp] = list(entries)
    ledger._persist_fp_index(fp)

    dry = gc_local_archive(ledger, keep=2, dry_run=True)
    assert dry["total_removed"] == 2
    # dry-run must not rewrite
    ledger._index_fingerprints()
    assert len(ledger._fp_index[fp]) == 4

    live = gc_local_archive(ledger, keep=2, dry_run=False)
    assert live["total_removed"] == 2
    ledger._index_fingerprints()
    assert len(ledger._fp_index[fp]) == 2
    remaining = {e["cell_id"] for e in ledger._fp_index[fp]}
    assert remaining == {"c2", "c3"}


def test_set_keep_and_gc(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    ledger = LocalFsLedger(tmp_path)
    fp = "sha256:pinme"
    ledger._fp_index[fp] = [
        {"cell_id": "old", "completed_at": "2020-01-01T00:00:00Z"},
        {"cell_id": "mid", "completed_at": "2021-01-01T00:00:00Z"},
        {"cell_id": "new", "completed_at": "2022-01-01T00:00:00Z"},
    ]
    ledger._persist_fp_index(fp)
    set_fingerprint_keep(ledger, fingerprint=fp, cell_id="old", keep=True)
    out = gc_local_archive(ledger, keep=1)
    # Pins + newest 1 unpinned → old+new; mid removed.
    assert out["total_removed"] == 1
    assert out["buckets"][0]["removed_cell_ids"] == ["mid"]
    ledger._index_fingerprints()
    ids = {e["cell_id"] for e in ledger._fp_index[fp]}
    assert ids == {"old", "new"}


def test_archive_cli_gc(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    ledger = LocalFsLedger(tmp_path)
    fp = "sha256:cli"
    ledger._fp_index[fp] = [
        {"cell_id": "a", "completed_at": "2020-01-01T00:00:00Z"},
        {"cell_id": "b", "completed_at": "2021-01-01T00:00:00Z"},
    ]
    ledger._persist_fp_index(fp)
    rc = archive_main(["gc", "--keep", "1", "--root", str(tmp_path)])
    assert rc == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["total_removed"] == 1


def test_gc_deletes_empty_bucket_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    ledger = LocalFsLedger(tmp_path)
    fp = "sha256:emptyme"
    ledger._fp_index[fp] = [
        {"cell_id": "only", "completed_at": "2020-01-01T00:00:00Z"},
    ]
    ledger._persist_fp_index(fp)
    from bench_run.ledger.local import _fp_index_key

    key = _fp_index_key(fp)
    parent = ledger.persistence.path(key).parent
    assert parent.is_dir()
    out = gc_local_archive(ledger, keep=0)
    assert out["total_removed"] == 1
    assert out["buckets"][0].get("deleted_index") is True
    assert fp not in ledger._fp_index
    assert not ledger.persistence.exists(key)
    assert not parent.exists()
