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

`LocalFsPersistence` also exposes `path(key)` / `key_for(path)` for local convenience. Future backends (HTTP, object store) need only the Protocol methods.

## Who uses it

| Layer | Role |
|---|---|
| **Ledger** | Stamp layout; all sealed get/put (metadata/manifests/stats/compare/figures/winners/handoff/paths/outputs/fingerprint index/queue) via Persistence |
| **Collector** | Log/metrics/progress; local seal of package fields via Persistence; TTY OK |
| **Reporting** | Pure build of stats/compare/figure bytes — no FS |
| **Persistence** | Opaque put/get/exists/list/append only |

Durable content (metadata, metrics, config, logs, handoff bytes, stats/compare/figures, queue) always goes through Persistence. Allowed Path-only ops: stamp-dir `mkdir`, runner `output_path` parent mkdir, TTY/console. Resume and worker cell bootstrap read/write via Persistence/`create_cell`. Handoff materialize uses `put_output` / `fetch_artifact_bytes`.

Fingerprint → completed-cell lookup is **Ledger** domain stored as ordinary keys (e.g. `results/_index/fingerprints/<key>/cells.json` locally, `fingerprints/<key>/cells.json` on the coordinator).

## Shared root (worktrees)

`workspace_root()` / `persistence_root()`:

1. `BENCH_RUN_ROOT` if set
2. else `cwd/.bench-run` when that directory exists
3. else `cwd`

Point every git worktree at one shared root via `BENCH_RUN_ROOT` so cross-branch reuse and compare share one Persistence. Setup freeze stays in VCS (commits/tags); results are gitignored under that root.

## `code_ref`

App-supplied code identity (`--code-ref`, `main(code_ref=...)`, or `BENCH_RUN_CODE_REF`) is stored on cell metadata / CellSpec and folded into fingerprints. Same params with a different `code_ref` miss reuse.
