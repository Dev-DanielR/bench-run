"""MCP server: tools over Streamable HTTP bound to one project root."""

from __future__ import annotations

from typing import Any

from bench_run.extras import MCP_EXTRA_HINT
from bench_run.mcp.compare_runs import compare_results as compare_results_fn
from bench_run.mcp import inspect as inspect_mod
from bench_run.mcp.jobs import JobSupervisor
from bench_run.mcp.settings import McpSettings


def _load_mcp_server_class():
    try:
        from mcp.server import MCPServer
    except ImportError as exc:
        raise ImportError(MCP_EXTRA_HINT) from exc
    return MCPServer


def create_server(settings: McpSettings):
    """Build an ``MCPServer`` with tools closed over ``settings`` + job supervisor.

    Returns ``(mcp, jobs)``.
    """
    MCPServer = _load_mcp_server_class()
    jobs = JobSupervisor(settings)
    mcp = MCPServer(
        "bench-run",
        instructions=(
            "Project-scoped bench-run control plane. "
            f"Workspace root: {settings.root}. "
            "Use start_run/wait_job for local experiments; "
            "start_distributed for coordinator+worker; "
            "inspect tools for results/; coord_* when BENCH_RUN_COORD_URL is set. "
            "Job records include ok/outcome (worker exit 0 or 4 is ok). "
            "GET /health reports running jobs."
        ),
    )

    @mcp.tool()
    def workspace_info() -> dict[str, Any]:
        """Return MCP workspace root, entry script, and coord URL."""
        return {
            "root": str(settings.root),
            "entry": str(settings.entry),
            "entry_exists": settings.entry.is_file(),
            "python": settings.python,
            "coord_url": settings.coord_url,
            "max_concurrent_jobs": settings.max_concurrent_jobs,
            "token_required": bool(settings.token),
        }

    @mcp.tool()
    def start_run(
        config: str | None = None,
        resume: str | None = None,
        name: str | None = None,
        cell_ids: list[str] | None = None,
        phase_ids: list[str] | None = None,
        no_console_log: bool = False,
        no_progress: bool = True,
        code_ref: str | None = None,
        inputs_fp: str | None = None,
        reuse: str | None = None,
        tags: list[str] | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        """Start a local experiment in the background (project run.py subprocess)."""
        return jobs.start(
            kind="run",
            config=config,
            resume=resume,
            name=name,
            cell_ids=cell_ids,
            phase_ids=phase_ids,
            no_console_log=no_console_log,
            no_progress=no_progress,
            code_ref=code_ref,
            inputs_fp=inputs_fp,
            reuse=reuse,
            tags=tags,
            timeout_s=timeout_s,
        )

    @mcp.tool()
    def start_worker(
        execution_config: str,
        until_done: bool = True,
        idle_polls: int | None = None,
        no_console_log: bool = False,
        no_progress: bool = True,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        """Start a worker claim loop as a background job (until_done default true)."""
        return jobs.start(
            kind="worker",
            role="worker",
            execution_config=execution_config,
            until_done=until_done,
            idle_polls=idle_polls,
            no_console_log=no_console_log,
            no_progress=no_progress,
            timeout_s=timeout_s,
        )

    @mcp.tool()
    def start_coordinator(
        execution_config: str,
        config: str | None = None,
        resume: str | None = None,
        name: str | None = None,
        cell_ids: list[str] | None = None,
        phase_ids: list[str] | None = None,
        until_done: bool = True,
        no_console_log: bool = False,
        no_progress: bool = True,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        """Start a coordinator (optional experiment); until_done defaults true."""
        return jobs.start(
            kind="coordinator",
            role="coordinator",
            execution_config=execution_config,
            experiment_config=config,
            resume=resume,
            name=name,
            cell_ids=cell_ids,
            phase_ids=phase_ids,
            until_done=until_done,
            no_console_log=no_console_log,
            no_progress=no_progress,
            timeout_s=timeout_s,
        )

    @mcp.tool()
    def start_distributed(
        execution_config: str,
        config: str | None = None,
        resume: str | None = None,
        name: str | None = None,
        cell_ids: list[str] | None = None,
        phase_ids: list[str] | None = None,
        until_done: bool = True,
        idle_polls: int | None = None,
        no_console_log: bool = False,
        no_progress: bool = True,
        timeout_s: float | None = None,
        worker_timeout_s: float | None = None,
        coordinator_timeout_s: float | None = None,
    ) -> dict[str, Any]:
        """Start worker then coordinator; returns {worker, coordinator} job dicts."""
        return jobs.start_distributed(
            execution_config=execution_config,
            config=config,
            resume=resume,
            name=name,
            cell_ids=cell_ids,
            phase_ids=phase_ids,
            until_done=until_done,
            idle_polls=idle_polls,
            no_console_log=no_console_log,
            no_progress=no_progress,
            timeout_s=timeout_s,
            worker_timeout_s=worker_timeout_s,
            coordinator_timeout_s=coordinator_timeout_s,
        )

    @mcp.tool()
    def list_jobs() -> list[dict[str, Any]]:
        """List background jobs managed by this MCP process."""
        return jobs.list_jobs()

    @mcp.tool()
    def get_job(job_id: str) -> dict[str, Any]:
        """Get one job status, tails, ok/outcome, and discovered result_dir."""
        return jobs.get_job(job_id)

    @mcp.tool()
    def wait_job(
        job_id: str,
        timeout_s: float = 600.0,
        kill_on_timeout: bool = False,
    ) -> dict[str, Any]:
        """Block until job exits/cancels, or timeout.

        Default: ``timed_out: true`` and job stays running. With
        ``kill_on_timeout=true`` the process is killed and status becomes
        ``timed_out``.
        """
        return jobs.wait_job(
            job_id, timeout_s=timeout_s, kill_on_timeout=kill_on_timeout
        )

    @mcp.tool()
    def cancel_job(job_id: str) -> dict[str, Any]:
        """Cancel a running job (terminate process group)."""
        return jobs.cancel_job(job_id)

    @mcp.tool()
    def jobs_health() -> dict[str, Any]:
        """Running / timed_out / partial job summary for this MCP process."""
        return jobs.health()

    @mcp.tool()
    def archive_gc(
        keep: int = 5,
        dry_run: bool = False,
        fingerprint: str | None = None,
    ) -> dict[str, Any]:
        """Trim local fingerprint index to keep-last-N (pinned entries preserved)."""
        from bench_run.archive import gc_local_archive
        from bench_run.ledger.local import LocalFsLedger

        return gc_local_archive(
            LocalFsLedger(settings.root),
            keep=keep,
            dry_run=dry_run,
            fingerprint=fingerprint,
        )

    @mcp.tool()
    def archive_keep(
        fingerprint: str,
        cell_id: str,
        keep: bool = True,
    ) -> dict[str, Any]:
        """Pin or unpin a fingerprint index entry so archive_gc skips it."""
        from bench_run.archive import set_fingerprint_keep
        from bench_run.ledger.local import LocalFsLedger

        return set_fingerprint_keep(
            LocalFsLedger(settings.root),
            fingerprint=fingerprint,
            cell_id=cell_id,
            keep=keep,
        )

    @mcp.tool()
    def list_configs() -> dict[str, list[str]]:
        """List config stems under configs/{cell,ablation,campaign,matrix,execution}/."""
        return inspect_mod.list_configs(settings.root)

    @mcp.tool()
    def list_results() -> dict[str, Any]:
        """List result stamp ids by layer; note _index / _coordinator / _mcp."""
        return inspect_mod.list_results(settings.root)

    @mcp.tool()
    def results_ls(
        layer: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """Rich result listing (CLI ``results ls``): id, name, status, repeat counts."""
        from bench_run.results_cli import list_results as rich_list

        return rich_list(settings.root, layer=layer, status=status)

    @mcp.tool()
    def results_status() -> list[dict[str, Any]]:
        """Running jobs with heartbeat/progress/paused_s (CLI ``results status``)."""
        from bench_run.results_cli import status_running

        return status_running(settings.root)

    @mcp.tool()
    def get_result(results_dir: str, include_manifest: bool = True) -> dict[str, Any]:
        """Load metadata.json (and optional manifest) for a result directory."""
        return inspect_mod.get_result(
            settings.root, results_dir, include_manifest=include_manifest
        )

    @mcp.tool()
    def get_stats(results_dir: str) -> dict[str, Any] | None:
        """Return stats.json for a result directory, if present."""
        return inspect_mod.get_stats(settings.root, results_dir)

    @mcp.tool()
    def get_compare(results_dir: str) -> dict[str, Any] | None:
        """Return compare.json for a result directory, if present."""
        return inspect_mod.get_compare(settings.root, results_dir)

    @mcp.tool()
    def get_log(results_dir: str, max_lines: int = 100) -> dict[str, Any]:
        """Tail log.txt for a result directory."""
        return inspect_mod.get_log(settings.root, results_dir, max_lines=max_lines)

    @mcp.tool()
    def read_artifact(path: str, max_bytes: int = 256000) -> dict[str, Any]:
        """Read a file under the workspace (size-capped; path jail)."""
        return inspect_mod.read_artifact(
            settings.root, path, max_bytes=max_bytes
        )

    @mcp.tool()
    def compare_results(
        a: str,
        b: str,
        baseline_cell: str | None = None,
    ) -> dict[str, Any]:
        """Compare metrics between two result dirs (stats.json preferred)."""
        return compare_results_fn(
            settings.root, a, b, baseline_cell=baseline_cell
        )

    @mcp.tool()
    def plan_run(
        config: str,
        code_ref: str | None = None,
        inputs_fp: str | None = None,
        cell_ids: list[str] | None = None,
        phase_ids: list[str] | None = None,
        resume: str | None = None,
        name: str | None = None,
        reuse: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Dry-run plan: cells/DAG with reuse hit/miss indicators plus argv (no job)."""
        from bench_run.reuse import plan_run as plan_run_fn

        return plan_run_fn(
            config,
            root=settings.root,
            code_ref=code_ref,
            inputs_fp=inputs_fp,
            cell_ids=cell_ids,
            phase_ids=phase_ids,
            resume=resume,
            name=name,
            reuse=reuse,
            tags=tags,
        )

    @mcp.tool()
    def git_status() -> dict[str, Any]:
        """Git porcelain + HEAD sha for the workspace (mutation contract helper)."""
        from bench_run.mcp.mutation import git_status as git_status_fn

        return git_status_fn(settings.root)

    @mcp.tool()
    def validate_mutation(
        paths: list[str],
        run_tests: bool = False,
        compile_check: bool = True,
    ) -> dict[str, Any]:
        """Jail + allow-list check for agent edits; optional compile/pytest. No writes."""
        from bench_run.mcp.mutation import validate_mutation as validate_mutation_fn

        return validate_mutation_fn(
            settings.root,
            paths,
            run_tests=run_tests,
            compile_check=compile_check,
        )

    def _coord():
        from bench_run.mcp.coord_client import CoordClient

        return CoordClient(settings)

    @mcp.tool()
    def coord_health() -> dict[str, Any]:
        """GET coordinator /health (requires BENCH_RUN_COORD_URL + coord extra)."""
        return _coord().health()

    @mcp.tool()
    def coord_submit(
        layer: str,
        config_path: str | None = None,
        config_toml: str | None = None,
        name: str | None = None,
        cell_ids: list[str] | None = None,
        phase_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Submit ablation/campaign/matrix to the coordinator HTTP API."""
        return _coord().submit(
            layer,
            config_path=config_path,
            config_toml=config_toml,
            name=name,
            cell_ids=cell_ids,
            phase_ids=phase_ids,
        )

    @mcp.tool()
    def coord_resume(
        results_dir: str | None = None,
        layer_id: str | None = None,
    ) -> dict[str, Any]:
        """POST /v1/resume on the coordinator."""
        return _coord().resume(results_dir=results_dir, layer_id=layer_id)

    @mcp.tool()
    def coord_get_manifest(layer: str, layer_id: str) -> dict[str, Any]:
        """Fetch a layer manifest from the coordinator."""
        return _coord().get_manifest(layer, layer_id)

    @mcp.tool()
    def coord_get_cell(cell_id: str) -> dict[str, Any]:
        """GET /v1/cells/{cell_id} from the coordinator."""
        return _coord().get_cell(cell_id)

    return mcp, jobs


def run_server(settings: McpSettings, *, host: str, port: int) -> None:
    import anyio

    mcp, jobs = create_server(settings)

    async def _serve() -> None:
        import uvicorn
        from starlette.applications import Starlette
        from starlette.middleware.base import BaseHTTPMiddleware
        from starlette.requests import Request
        from starlette.responses import JSONResponse, Response
        from starlette.routing import Mount, Route

        async def health(_request: Request) -> JSONResponse:
            body = jobs.health()
            body["root"] = str(settings.root)
            return JSONResponse(body)

        inner = mcp.streamable_http_app(host=host)
        app = Starlette(
            routes=[
                Route("/health", health, methods=["GET"]),
                Mount("/", app=inner),
            ]
        )

        if settings.token:
            expected = settings.token

            class BearerAuthMiddleware(BaseHTTPMiddleware):
                async def dispatch(self, request: Request, call_next) -> Response:
                    if request.url.path == "/health":
                        return await call_next(request)
                    hdr = request.headers.get("authorization") or ""
                    if not hdr.lower().startswith("bearer "):
                        return JSONResponse(
                            {"error": "unauthorized", "detail": "missing bearer token"},
                            status_code=401,
                        )
                    got = hdr[7:].strip()
                    if got != expected:
                        return JSONResponse(
                            {"error": "unauthorized", "detail": "invalid bearer token"},
                            status_code=401,
                        )
                    return await call_next(request)

            app.add_middleware(BearerAuthMiddleware)

        config = uvicorn.Config(app, host=host, port=port, log_level="info")
        server = uvicorn.Server(config)
        await server.serve()

    anyio.run(_serve)
