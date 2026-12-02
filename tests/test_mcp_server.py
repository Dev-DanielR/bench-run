"""MCP server construction (requires mcp extra)."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("mcp")

from bench_run.mcp.server import create_server
from bench_run.mcp.settings import McpSettings, parse_bind


def test_parse_bind():
    assert parse_bind("127.0.0.1:8877") == ("127.0.0.1", 8877)
    assert parse_bind(":9000") == ("127.0.0.1", 9000)


def test_default_bind_port():
    from bench_run.mcp.settings import DEFAULT_BIND_PORT

    assert DEFAULT_BIND_PORT == 8877


def test_create_server_registers_tools(tmp_path: Path):
    settings = McpSettings(
        root=tmp_path,
        entry=tmp_path / "run.py",
        python="python",
    )
    (tmp_path / "run.py").write_text("# stub\n", encoding="utf-8")
    mcp, _jobs = create_server(settings)
    assert mcp.name == "bench-run"
    tools = mcp._tool_manager.list_tools()
    names = {t.name for t in tools}
    assert "wait_job" in names
    assert "start_distributed" in names
    assert "start_run" in names
    assert "start_worker" in names
    assert "preview_reuse" not in names
    assert "plan_run" in names
    assert "git_status" in names
    assert "validate_mutation" in names
    assert "jobs_health" in names
    assert "archive_gc" in names
    assert "archive_keep" in names
