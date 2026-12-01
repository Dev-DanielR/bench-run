"""Handoff staging helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from bench_run.config import ConfigError
from bench_run.handoff import normalize_handoff_outputs, resolve_declared_output


def test_normalize_handoff_outputs_string_and_dict():
    got = normalize_handoff_outputs(["ckpt", {"stem": "model", "from": "output/model.pt"}])
    assert got == [
        {"stem": "ckpt", "from": "output/ckpt"},
        {"stem": "model", "from": "output/model.pt"},
    ]


def test_normalize_handoff_outputs_rejects_bad():
    with pytest.raises(ConfigError):
        normalize_handoff_outputs("ckpt")
    with pytest.raises(ConfigError):
        normalize_handoff_outputs([{"from": "x"}])


def test_resolve_declared_output(tmp_path: Path):
    out = tmp_path / "output"
    out.mkdir()
    (out / "ckpt.bin").write_bytes(b"x")
    found = resolve_declared_output(tmp_path, {"stem": "ckpt", "from": "output/ckpt"})
    assert found == out / "ckpt.bin"
