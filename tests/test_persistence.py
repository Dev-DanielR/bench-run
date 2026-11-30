"""Agnostic LocalFsPersistence backend."""

from __future__ import annotations

import pytest

from bench_run.persistence.local import LocalFsPersistence


def test_put_get_exists_delete(tmp_path):
    p = LocalFsPersistence(tmp_path)
    p.put("results/cell/a/meta.json", b'{"ok":1}')
    assert p.exists("results/cell/a/meta.json")
    assert p.get("results/cell/a/meta.json") == b'{"ok":1}'
    p.delete("results/cell/a/meta.json")
    assert not p.exists("results/cell/a/meta.json")
    with pytest.raises(KeyError):
        p.get("results/cell/a/meta.json")


def test_append_and_list(tmp_path):
    p = LocalFsPersistence(tmp_path)
    p.append("results/cell/a/log.txt", b"one\n")
    p.append("results/cell/a/log.txt", b"two\n")
    assert p.get("results/cell/a/log.txt") == b"one\ntwo\n"
    keys = p.list("results/cell")
    assert "results/cell/a/log.txt" in keys


def test_key_escape_rejected(tmp_path):
    p = LocalFsPersistence(tmp_path)
    with pytest.raises(ValueError):
        p.put("../outside", b"x")
    with pytest.raises(ValueError):
        p.put("a/../../b", b"x")


def test_key_for_roundtrip(tmp_path):
    p = LocalFsPersistence(tmp_path)
    p.put("results/x.bin", b"abc")
    path = p.path("results/x.bin")
    assert p.key_for(path) == "results/x.bin"
