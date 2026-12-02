"""Loopback / non-loopback bearer gate."""

from __future__ import annotations

from bench_run.config import is_loopback_host, require_token_for_non_loopback


def test_is_loopback_host():
    assert is_loopback_host("127.0.0.1")
    assert is_loopback_host("localhost")
    assert is_loopback_host("::1")
    assert is_loopback_host("[::1]")
    assert is_loopback_host("LOCALHOST")
    assert not is_loopback_host("0.0.0.0")
    assert not is_loopback_host("192.168.1.10")
    assert not is_loopback_host("example.com")


def test_require_token_for_non_loopback():
    assert require_token_for_non_loopback("127.0.0.1", None) is None
    assert require_token_for_non_loopback("localhost", "") is None
    assert require_token_for_non_loopback("0.0.0.0", "secret") is None
    err = require_token_for_non_loopback("0.0.0.0", None)
    assert err is not None
    assert "bearer token" in err
    assert require_token_for_non_loopback("0.0.0.0", "   ") is not None
