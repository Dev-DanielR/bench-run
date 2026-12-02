"""Canonical fingerprint: sha256 of sorted JSON payload.

Archive identity is conceptually ``[cell_fp, inbound_fp]``:

- **cell_fp** — state: config stem, params / fingerprint_keys, optional ``code_ref``
- **inbound_fp** — data: optional ``inputs_fp``, plus handoff params/artifact digests

When inbound is empty, the archive key is ``cell_fp`` alone (plain cells stay stable).
When inbound is present, the archive key hashes ``{cell_fp, inbound_fp}``.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any


class FingerprintError(ValueError):
    """Raised when fingerprint payload contains non-JSON or non-finite floats."""


def _reject_nonfinite(obj: Any, path: str = "") -> Any:
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            raise FingerprintError(f"non-finite float at {path or 'root'}: {obj!r}")
        return obj
    if isinstance(obj, dict):
        return {k: _reject_nonfinite(v, f"{path}.{k}" if path else k) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_reject_nonfinite(v, f"{path}[{i}]") for i, v in enumerate(obj)]
    return obj


def _fingerprint_fields(params: dict[str, Any], fingerprint_keys: list[str] | None) -> dict[str, Any]:
    if not fingerprint_keys:
        return {}
    out: dict[str, Any] = {}
    for key in fingerprint_keys:
        if key in params:
            out[key] = params[key]
    return out


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hash_payload(payload: dict[str, Any]) -> str:
    payload = _reject_nonfinite(payload)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def compute_cell_fingerprint(
    config_stem: str,
    params: dict[str, Any] | None,
    fingerprint_keys: list[str] | None = None,
    *,
    code_ref: str | None = None,
) -> str:
    """State half: stem + fingerprint_fields/params + optional ``code_ref``.

    ``fingerprint_keys`` only fills ``fingerprint_fields`` (the named subset).
    The full ``params`` dict is always included in the hash; keys omitted from
    ``fingerprint_keys`` still change the fingerprint.
    """
    params = dict(params or {})
    fields = _fingerprint_fields(params, fingerprint_keys)
    payload: dict[str, Any] = {
        "config_stem": config_stem,
        "fingerprint_fields": fields,
        "params": params,
    }
    if code_ref:
        payload["code_ref"] = str(code_ref)
    return _hash_payload(payload)


def compute_inbound_fingerprint(
    *,
    inputs_fp: str | None = None,
    handoff: dict[str, Any] | None = None,
    root: Path | str | None = None,
) -> str | None:
    """Data half. ``None`` when there is nothing to hash.

    Includes non-empty ``inputs_fp`` and/or handoff ``params`` / artifact digests.
    Artifact values are file sha256 when ``root`` is set and the relative path
    resolves; otherwise the relative path string is used as a stand-in.
    """
    payload: dict[str, Any] = {}
    ifp = (inputs_fp or "").strip()
    if ifp:
        payload["inputs_fp"] = ifp

    handoff = dict(handoff or {})
    params = dict(handoff.get("params") or {})
    artifacts = dict(handoff.get("artifacts") or {})
    if params:
        payload["params"] = params
    if artifacts:
        root_path = Path(root).resolve() if root is not None else None
        art_hashes: dict[str, str] = {}
        for stem, rel in sorted(artifacts.items()):
            digest = ""
            rel_s = str(rel).replace("\\", "/").lstrip("/")
            if root_path is not None and rel_s:
                try:
                    from bench_run.persistence.local import LocalFsPersistence

                    # Slash-keys via get(); read_path resolves relative paths against CWD.
                    digest = _sha256_bytes(LocalFsPersistence(root_path).get(rel_s))
                except (KeyError, ValueError, OSError):
                    try:
                        direct = (root_path / rel_s).resolve()
                        if direct.is_file() and direct.is_relative_to(root_path):
                            digest = _sha256_bytes(direct.read_bytes())
                    except OSError:
                        digest = ""
            art_hashes[str(stem)] = digest or rel_s
        payload["artifacts"] = art_hashes

    if not payload:
        return None
    return _hash_payload({"config_stem": "_inbound", "fingerprint_fields": {}, "params": payload})


def _compound_fingerprint(cell_fp: str, inbound_fp: str) -> str:
    return _hash_payload(
        {
            "config_stem": "_compound",
            "fingerprint_fields": {},
            "params": {"cell_fp": cell_fp, "inbound_fp": inbound_fp},
        }
    )


def combine_fingerprints(cell_fp: str, inbound_fp: str | None) -> str:
    """Archive key from halves: ``cell_fp`` alone when inbound is omitted."""
    if inbound_fp is None:
        return cell_fp
    return _compound_fingerprint(cell_fp, inbound_fp)


def compute_fingerprint(
    config_stem: str,
    params: dict[str, Any] | None,
    fingerprint_keys: list[str] | None = None,
    *,
    code_ref: str | None = None,
    inputs_fp: str | None = None,
    handoff: dict[str, Any] | None = None,
    root: Path | str | None = None,
) -> str:
    """Archive key: ``cell_fp``, or compound ``{cell_fp, inbound_fp}`` when inbound present."""
    cell_fp = compute_cell_fingerprint(
        config_stem, params, fingerprint_keys, code_ref=code_ref
    )
    inbound_fp = compute_inbound_fingerprint(
        inputs_fp=inputs_fp, handoff=handoff, root=root
    )
    return combine_fingerprints(cell_fp, inbound_fp)
