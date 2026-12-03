# Persistence

**Persistence** is a swappable, domain-agnostic byte store. Keys are slash-paths relative to a backend root. It has no knowledge of cells, fingerprints, metrics, or claims.

## Protocol

```python
class Persistence(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...
    def list(self, prefix: str = "") -> list[str]: ...
    def append(self, key: str, data: bytes) -> None: ...
```

v1 backend: `LocalFsPersistence(root)` — files under `root`. Local mode uses the workspace root; the coordinator uses `data_dir` (default `results/_coordinator`).

`put` is **atomic** (same-dir temp file + `os.replace`) so a crash mid-write cannot leave a truncated sealed object. `append` (log streams) is not atomic. `fs.write_json` / `dump_toml` use the same atomic helper for Path-direct seals.

`LocalFsPersistence` also exposes `path(key)` / `key_for(path)` for local convenience. Future backends (HTTP, object store) need only the Protocol methods.

## Who uses it

| Layer | Role |
|---|---|
| **Ledger** | Stamp layout; all sealed get/put (metadata/manifests/stats/compare/figures/winners/handoff/paths/outputs/fingerprint index/queue) via Persistence |
| **Collector** | Log/metrics/progress; local seal of package fields via Persistence; TTY OK |
| **Reporting** | Pure build of stats/compare/figure bytes — no FS |
| **Persistence** | Opaque put/get/exists/list/append only |

Durable content (metadata, metrics, config, logs, handoff bytes, stats/compare/figures, queue) always goes through Persistence. Allowed Path-only ops: stamp-dir `mkdir`, runner `output_path` parent mkdir, TTY/console. Resume and worker cell bootstrap read/write via Persistence/`create_cell`. Handoff materialize uses `put_output` / `fetch_artifact_bytes`.

Fingerprint → completed-cell lookup is **Ledger** domain stored as ordinary keys (e.g. `results/_index/fingerprints/<key>/cells.json` locally, `fingerprints/<key>/cells.json` on the coordinator). Index docs are `{fingerprint, cells:[{cell_id, result_rel, code_ref, inputs_fp, completed_at}]}` (legacy `{cell_ids:[…]}` still loads).

## Shared root (worktrees)

`workspace_root()` / `persistence_root()`:

1. `BENCH_RUN_ROOT` if set
2. else `cwd/.bench-run` when that directory exists
3. else `cwd`

Point every git worktree at one shared root via `BENCH_RUN_ROOT` so cross-branch reuse and compare share one Persistence. Setup freeze stays in VCS (commits/tags); results are gitignored under that root.

## `code_ref` and `inputs_fp`

Archive fingerprints are conceptually **`[cell_fp, inbound_fp]`**:

- **cell_fp** — state: config stem, params / `fingerprint_keys`, optional `code_ref` (`--code-ref`, `main(code_ref=...)`, or `BENCH_RUN_CODE_REF`)
- **inbound_fp** — data: optional `inputs_fp` (`--inputs-fp` / `BENCH_RUN_INPUTS_FP`) plus handoff params/artifact digests when present

When inbound is empty, the archive key is `cell_fp` alone. `inputs_fp` and `code_ref` are also stored on cell metadata / archive index entries for humans. `reuse=on` hits on fingerprint match; `reuse=off` skips the archive.

Runner / app code is **not** hashed unless you set `code_ref` (`--code-ref`, `main(code_ref=...)`, or `BENCH_RUN_CODE_REF`). After changing model code or the runner, bump that ref (git HEAD or a dirty-tree hash works) so stale results are not reused.

**Disclaimer (pre-1.0.0):** the fingerprint payload is not versioned. Minor releases may change what is hashed; archive hits can disappear after upgrade. A versioned schema and migration path are planned for 1.0.0.

### Archive GC

```bash
bench-run archive gc --keep 5 [--dry-run] [--fingerprint FP] [--root DIR]
bench-run archive keep --fingerprint FP --cell-id ID [--clear] [--root DIR]
```

Per fingerprint key, GC keeps all pinned entries (`keep` / `pinned` / tag `keep`) plus the newest `--keep` unpinned entries. Canonical pin **writes** use `keep=true` (`archive keep` / `set_fingerprint_keep`); reads accept `pinned` and tag aliases via `apply_pin_flags` / `entry_is_kept`. Only the index under `results/_index/fingerprints/` is rewritten; cell result directories stay on disk. Empty buckets delete the index doc and empty parent dir. MCP tools: `archive_gc`, `archive_keep`.
