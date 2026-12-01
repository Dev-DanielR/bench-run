"""Toy scorer for the improve-loop example (09).

Agents improve ``BASE`` (or the formula) under the improve-loop skill; measure
via MCP. Keep this module free of ``bench_run`` imports.
"""

from __future__ import annotations

# Tunable constant — raise this to improve the northstar metric ``score``.
BASE = 0.70


def run(*, seed: int = 0) -> tuple[float, str]:
    score = BASE + seed * 0.01
    note = f"base={BASE} seed={seed}\n"
    return score, note
