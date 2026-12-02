# Security notes

Short threat model and secret-handling guidance for a single-project MCP + optional coordinator. Full multi-tenant isolation is out of scope.

## Threat model

| Control | Protects | Does not protect |
|---|---|---|
| Path jail (`resolve_under_root`) | Tool reads/writes staying under `--root` after symlink resolve | A compromised agent with shell outside MCP; OS-level escapes |
| Mutation allow-list | Which relative paths `validate_mutation` accepts | Edits made with non-MCP file tools unless the agent also calls `validate_mutation` |
| Bearer token (MCP / coordinator) | Unauthenticated HTTP callers when a token is configured | Shared-token holders acting as each other; no per-user audit |
| Non-loopback bind requires token | Accidental public bind without auth (process exits `1`) | Misconfigured reverse proxies that strip `Authorization` |

Residual risks when an agent can edit code: malicious or buggy mutations, secret leakage into fingerprints/logs if secrets are placed in config params, and reuse of archived cells that embedded sensitive outputs.

## Secrets

- Prefer **environment variables** or files **outside** `configs/` for credentials and API keys.
- Do **not** put secrets in TOML params that are part of `fingerprint_keys`, in `code_ref` / `inputs_fp`, or in paths that become handoff artifacts under `results/`.
- MCP job journals under `results/_mcp/jobs/` store argv and stdout/stderr tails — avoid printing secrets in the entry script.
- Coordinator and MCP bearers: set via `--token` / `BENCH_RUN_MCP_TOKEN` and `BENCH_RUN_COORD_TOKEN_ENV` (env **name** whose value is the token). Do not commit token values.
- Rotate shared bearers if a workspace is shared or a token may have leaked.

## HTTP retries vs health probes

`RetryingClient` (`BENCH_RUN_HTTP_RETRIES`, `BENCH_RUN_HTTP_BACKOFF`) wraps coordinator RPC and MCP `coord_*` clients so transient transport failures do not abort a run. The worker’s coordinator **liveness** check (`GET /health` via `execution/worker.py:_health_ok`) is a one-shot ~2s probe and intentionally does **not** use `RetryingClient` — retries would delay exit when the coordinator is gone. MCP and coordinator `GET /health` endpoints stay probe-friendly (MCP `/health` skips bearer auth).

## Hardening checklist (operators)

1. Bind MCP and coordinator to `127.0.0.1` unless you intentionally expose them; non-loopback **requires** a token.
2. Keep one MCP process per project root; do not point `--root` at a multi-tenant home directory.
3. For unattended improve loops, freeze an allow-list and run `validate_mutation` before measure (see [Improve-loop hardening](improve-loop.md)).
4. Run `archive gc` periodically; pin important fingerprint entries with `archive keep`.
