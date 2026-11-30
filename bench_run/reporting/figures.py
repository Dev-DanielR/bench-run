"""matplotlib Agg bar charts for ablation compare (requires ``bench-run[figures]``)."""

from __future__ import annotations

import io
from typing import Any

from bench_run.extras import FIGURES_EXTRA_HINT


def render_ablation_figures(
    compare: dict[str, Any],
) -> list[tuple[str, bytes]]:
    """Render ``{metric}.png`` bar charts. Returns ``(filename, png_bytes)`` pairs.

    Raises ``ImportError`` when matplotlib is not installed.
    """
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise ImportError(FIGURES_EXTRA_HINT) from exc

    metrics = list(compare.get("metrics") or [])
    cells = compare.get("cells") or {}
    cell_ids = list(cells.keys())
    n_cells = max(len(cell_ids), 1)
    rendered: list[tuple[str, bytes]] = []

    for metric in metrics:
        means: list[float] = []
        stds: list[float] = []
        labels: list[str] = []
        for cid in cell_ids:
            entry = (cells.get(cid) or {}).get(metric)
            if not isinstance(entry, dict) or "mean" not in entry:
                continue
            labels.append(cid)
            means.append(float(entry["mean"]))
            stds.append(float(entry.get("std") or 0.0))
        if not labels:
            continue
        fig, ax = plt.subplots(figsize=(max(6, 1.2 * n_cells), 4))
        ax.bar(labels, means, yerr=stds, capsize=4)
        ax.set_title(metric)
        ax.set_xlabel("cell id")
        ax.set_ylabel(metric)
        ax.grid(True, axis="y", alpha=0.3)
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=120, bbox_inches="tight")
        plt.close(fig)
        rendered.append((f"{metric}.png", buf.getvalue()))
    return rendered
