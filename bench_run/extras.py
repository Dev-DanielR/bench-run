"""Optional-extra install hints (coord / figures)."""

from __future__ import annotations

_GIT = "git+https://github.com/Dev-DanielR/bench-run.git"

COORD_EXTRA_HINT = (
    "distributed roles require the coord extra: "
    f"pip install 'bench-run[coord]' "
    f"(from git: pip install 'bench-run[coord] @ {_GIT}')"
)

FIGURES_EXTRA_HINT = (
    "ablation figures require the figures extra: "
    f"pip install 'bench-run[figures]' "
    f"(from git: pip install 'bench-run[figures] @ {_GIT}')"
)

MCP_EXTRA_HINT = (
    "MCP server requires the mcp extra: "
    f"pip install 'bench-run[mcp]' "
    f"(from git: pip install 'bench-run[mcp] @ {_GIT}')"
)
