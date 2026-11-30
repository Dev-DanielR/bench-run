"""Agnostic persistence protocol: opaque bytes at slash-keys."""

from __future__ import annotations

from typing import Protocol


class Persistence(Protocol):
    """Swappable storage backend. No bench-run domain semantics."""

    def put(self, key: str, data: bytes) -> None:
        """Create or replace the object at ``key``."""

    def get(self, key: str) -> bytes:
        """Return object bytes. Raises ``KeyError`` if missing."""

    def exists(self, key: str) -> bool:
        """True if ``key`` is present."""

    def delete(self, key: str) -> None:
        """Remove ``key`` if present. No error if missing."""

    def list(self, prefix: str = "") -> list[str]:
        """List keys under ``prefix`` (inclusive of nested paths)."""

    def append(self, key: str, data: bytes) -> None:
        """Append bytes to ``key``, creating it if missing."""
