"""Mutation validation helpers for improve-loop (no MCP write tools)."""

from __future__ import annotations

import fnmatch
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from bench_run.fs import resolve_under_root

DEFAULT_ALLOW = (
    "configs/**",
    "project/**",
    "run.py",
    "results/_agent/**",
)
MUTATION_ALLOW_ENV = "BENCH_RUN_MUTATION_ALLOW"


def _python_executable() -> str:
    """Interpreter for compile/pytest checks.

    Prefer ``BENCH_RUN_MCP_PYTHON`` when set; otherwise use ``sys.executable``
    so venvs and machines without a ``python`` name on ``PATH`` still work.
    """
    return os.environ.get("BENCH_RUN_MCP_PYTHON") or sys.executable


def _run_python(module_args: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str] | None:
    """Run ``<interpreter> -m ...``. Return ``None`` if the binary is missing."""
    argv = [_python_executable(), *module_args]
    try:
        return subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return None


def _load_allow_globs(root: Path) -> list[str]:
    env = os.environ.get(MUTATION_ALLOW_ENV)
    if env and env.strip():
        return [g.strip() for g in env.split(",") if g.strip()]
    cfg = root / ".bench-run" / "mutation.toml"
    if cfg.is_file():
        try:
            import tomllib

            data = tomllib.loads(cfg.read_text(encoding="utf-8"))
            allow = data.get("allow") or (data.get("mutation") or {}).get("allow")
            if isinstance(allow, list) and allow:
                return [str(x) for x in allow]
        except Exception:
            pass
    return list(DEFAULT_ALLOW)


def _match_allow(rel: str, globs: list[str]) -> bool:
    rel_n = rel.replace("\\", "/")
    for g in globs:
        g_n = g.replace("\\", "/").lstrip("./")
        if fnmatch.fnmatch(rel_n, g_n):
            return True
        # also allow exact directory prefix for /** patterns
        if g_n.endswith("/**"):
            prefix = g_n[:-3]
            if rel_n == prefix or rel_n.startswith(prefix + "/"):
                return True
    return False


def git_status(root: Path) -> dict[str, Any]:
    """Return porcelain status and HEAD sha for the workspace git repo."""
    root_r = Path(root).resolve()

    def _run(args: list[str]) -> tuple[int, str]:
        try:
            proc = subprocess.run(
                ["git", *args],
                cwd=root_r,
                capture_output=True,
                text=True,
                check=False,
            )
            return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
        except FileNotFoundError:
            return 127, "git not found"

    code, head_out = _run(["rev-parse", "HEAD"])
    head = head_out.strip() if code == 0 else None
    code2, porcelain = _run(["status", "--porcelain"])
    dirty = bool(porcelain.strip()) if code2 == 0 else True
    return {
        "root": str(root_r),
        "base_sha": head,
        "dirty": dirty,
        "porcelain": porcelain if code2 == 0 else "",
        "ok": code == 0 and code2 == 0,
        "error": None if (code == 0 and code2 == 0) else (head_out or porcelain).strip(),
    }


def validate_mutation(
    root: Path,
    paths: list[str],
    *,
    run_tests: bool = False,
    compile_check: bool = True,
) -> dict[str, Any]:
    """Jail + allow-list check; optional compileall / pytest."""
    root_r = Path(root).resolve()
    allow = _load_allow_globs(root_r)
    checked: list[dict[str, Any]] = []
    errors: list[str] = []

    for raw in paths:
        try:
            resolved = resolve_under_root(root_r, raw)
        except ValueError as exc:
            errors.append(str(exc))
            checked.append({"path": raw, "ok": False, "error": str(exc)})
            continue
        try:
            rel = str(resolved.relative_to(root_r)).replace("\\", "/")
        except ValueError:
            msg = f"path escapes workspace: {raw}"
            errors.append(msg)
            checked.append({"path": raw, "ok": False, "error": msg})
            continue
        if not _match_allow(rel, allow):
            msg = f"path not in mutation allow list: {rel}"
            errors.append(msg)
            checked.append({"path": raw, "rel": rel, "ok": False, "error": msg})
            continue
        entry: dict[str, Any] = {"path": raw, "rel": rel, "ok": True, "exists": resolved.exists()}
        if compile_check and resolved.suffix == ".py" and resolved.is_file():
            proc = _run_python(["-m", "py_compile", str(resolved)], cwd=root_r)
            if proc is None:
                msg = f"python interpreter not found: {_python_executable()}"
                errors.append(f"{rel}: {msg}")
                entry["ok"] = False
                entry["error"] = msg
            elif proc.returncode != 0:
                msg = (proc.stderr or proc.stdout or "compile failed").strip()
                errors.append(f"{rel}: {msg}")
                entry["ok"] = False
                entry["error"] = msg
        checked.append(entry)

    test_result: dict[str, Any] | None = None
    if run_tests and not errors:
        proc = _run_python(["-m", "pytest", "-q", "--tb=no"], cwd=root_r)
        if proc is None:
            msg = f"python interpreter not found: {_python_executable()}"
            test_result = {
                "ok": False,
                "exit_code": None,
                "stdout_tail": "",
                "stderr_tail": msg,
            }
            errors.append(msg)
        else:
            test_result = {
                "ok": proc.returncode == 0,
                "exit_code": proc.returncode,
                "stdout_tail": (proc.stdout or "")[-2000:],
                "stderr_tail": (proc.stderr or "")[-2000:],
            }
            if proc.returncode != 0:
                errors.append("pytest failed")

    return {
        "ok": not errors,
        "allow": allow,
        "checked": checked,
        "errors": errors,
        "tests": test_result,
    }
