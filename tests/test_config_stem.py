"""metadata.config_stem matches the stem that was fingerprinted (``--name`` / [cell].name only label)."""

from __future__ import annotations

import pytest

from bench_run import AblationRun, CellRun
from bench_run.config import dump_toml
from bench_run.fingerprint import compute_fingerprint
from bench_run.fs import read_json, read_metadata


@pytest.fixture(autouse=True)
def _bench_root(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCH_RUN_ROOT", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "configs" / "cell").mkdir(parents=True)
    (tmp_path / "configs" / "ablation").mkdir(parents=True)
    return tmp_path


def _write_cell_cfg(tmp_path, stem="stemmed"):
    dump_toml(
        {"cell": {"name": "display", "repeats": 1, "fingerprint_keys": ["seed"]}, "params": {"seed": 3}},
        tmp_path / "configs" / "cell" / f"{stem}.toml",
    )


def test_execute_metadata_config_stem_is_file_stem_with_name_override(tmp_path):
    """--name / [cell].name only labels the dir; config_stem matches what was fingerprinted."""
    _write_cell_cfg(tmp_path)
    cell = CellRun("stemmed.toml", name="alias", log_to_console=False, tty_bar=False)
    state = cell.execute(lambda run: run.add_metric("accuracy", 0.5))
    assert state["status"] == "ok"
    rid = state["completed_cell_ids"][0]
    run_dir = next((tmp_path / "results" / "cell").glob(f"*{rid.split('_', 2)[-1]}"))
    meta = read_metadata(run_dir)
    assert meta["name"] == "alias"
    assert meta["config_stem"] == "stemmed"
    assert meta["fingerprint"] == compute_fingerprint("stemmed", {"seed": 3}, ["seed"])
    # Fingerprint (and so reuse) is unchanged: a differently named launch reuses it.
    again = CellRun("stemmed.toml", name="other", log_to_console=False, tty_bar=False)
    st2 = again.execute(lambda run: pytest.fail("should reuse"))
    assert st2["reused_cell_ids"] == [rid]


def test_dict_config_stem_default_unchanged(tmp_path):
    """Bare dict configs still use the name as stem unless config_stem is given."""
    with CellRun({"cell": {"name": "dname"}, "params": {}}) as run:
        pass
    assert read_metadata(run.dir)["config_stem"] == "dname"
    with CellRun({"cell": {"name": "dname"}, "params": {}}, config_stem="forced") as run2:
        pass
    assert read_metadata(run2.dir)["config_stem"] == "forced"


def test_ablation_cell_metadata_config_stem_is_file_stem(tmp_path):
    """[cell].name differs from the file stem: metadata.config_stem is the stem that was hashed."""
    dump_toml(
        {"cell": {"name": "display_name"}, "params": {"k": 1}},
        tmp_path / "configs" / "cell" / "file_stem.toml",
    )
    dump_toml(
        {
            "ablation": {
                "name": "stem_ab",
                "repeats": 1,
                "cells": [{"id": "c1", "config": "file_stem.toml"}],
            }
        },
        tmp_path / "configs" / "ablation" / "stem_ab.toml",
    )
    ab = AblationRun("stem_ab.toml", log_to_console=False, tty_bar=False)
    ab.execute(lambda run: run.add_metric("accuracy", 0.5))
    rid = ab._manifest["cells"][0]["completed_cell_ids"][0]
    meta = read_json(tmp_path / "results" / "cell" / rid / "metadata.json")
    assert meta["name"] == "display_name"
    assert meta["config_stem"] == "file_stem"
    assert ab._manifest["cells"][0]["config_stem"] == "file_stem"
