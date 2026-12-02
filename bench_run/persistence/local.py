"""Local filesystem Persistence backend."""

from __future__ import annotations

from pathlib import Path

from bench_run.config import workspace_root
from bench_run.fs import atomic_write_bytes


def _norm_key(key: str) -> str:
    k = key.replace("\\", "/").lstrip("/")
    if not k or k.endswith("/"):
        raise ValueError(f"invalid persistence key: {key!r}")
    parts = k.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"invalid persistence key: {key!r}")
    return k


class LocalFsPersistence:
    """Bytes at slash-keys under a filesystem root."""

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root).resolve() if root is not None else workspace_root()
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, key: str) -> Path:
        """Resolve ``key`` to an absolute path under ``root`` (local convenience)."""
        k = _norm_key(key)
        p = (self.root / k).resolve()
        try:
            p.relative_to(self.root)
        except ValueError as exc:
            raise ValueError(f"key escapes persistence root: {key!r}") from exc
        return p

    def key_for(self, path: Path | str) -> str:
        """Return the slash-key for a path under ``root``."""
        p = Path(path).resolve()
        rel = p.relative_to(self.root)
        return rel.as_posix()

    def read_path(self, path: Path | str) -> bytes:
        """Read file bytes via Persistence when ``path`` is under ``root``.

        Raises ``ValueError`` if the path escapes the root; ``KeyError`` if missing.
        """
        return self.get(self.key_for(path))

    def read_path_or_file(self, path: Path | str) -> bytes:
        """Prefer Persistence; fall back to direct read for paths outside ``root``."""
        try:
            return self.read_path(path)
        except ValueError:
            p = Path(path)
            if not p.is_file():
                raise FileNotFoundError(path) from None
            return p.read_bytes()

    def put(self, key: str, data: bytes) -> None:
        """Seal bytes under ``key`` (atomic temp + replace)."""
        atomic_write_bytes(self.path(key), data)

    def get(self, key: str) -> bytes:
        path = self.path(key)
        if not path.is_file():
            raise KeyError(key)
        return path.read_bytes()

    def exists(self, key: str) -> bool:
        try:
            return self.path(key).is_file()
        except ValueError:
            return False

    def delete(self, key: str) -> None:
        try:
            path = self.path(key)
        except ValueError:
            return
        if path.is_file():
            path.unlink()

    def list(self, prefix: str = "") -> list[str]:
        pref = prefix.replace("\\", "/").lstrip("/")
        if pref.endswith("/"):
            pref = pref[:-1]
        out: list[str] = []
        if not self.root.is_dir():
            return out
        for p in self.root.rglob("*"):
            if not p.is_file():
                continue
            key = p.relative_to(self.root).as_posix()
            if not pref or key == pref or key.startswith(pref + "/"):
                out.append(key)
        return sorted(out)

    def append(self, key: str, data: bytes) -> None:
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as fp:
            fp.write(data)
