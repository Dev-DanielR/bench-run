"""Distributed demos — ablation / campaign / matrix via coordinator + worker.

Same runners as 02 / 03 / 04; only the execution topology changes.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _bootstrap import bind_example_root

bind_example_root(Path(__file__).resolve().parent)

from bench_run import CellRun, main
from project import cell1a, cell1b, cell2a, cell2b, off, on

ABLATION_CELLS = {
    "on": on,
    "off": off,
}

PHASED_CELLS = {
    (1, "a"): cell1a,
    (1, "b"): cell1b,
    (2, "a"): cell2a,
    (2, "b"): cell2b,
}


def _phased_ids(run: CellRun) -> tuple[int, str] | None:
    parent = run.parent or {}
    layer = parent.get("layer")
    if layer == "matrix":
        phase = int(run.params.get("phase") or parent.get("phase_id") or 1)
        cell_id = str(parent.get("phase_cell_id") or parent.get("cell_id") or "a")
        return phase, cell_id
    if "phase" in run.params or parent.get("phase_id") is not None:
        phase = int(run.params.get("phase") or parent.get("phase_id") or 1)
        cell_id = str(parent.get("cell_id") or "a")
        return phase, cell_id
    return None


def runner(run: CellRun) -> None:
    phased = _phased_ids(run)
    if phased is None:
        parent = run.parent or {}
        cell_id = parent.get("cell_id") or run.params.get("mode", "off")
        mod = ABLATION_CELLS[cell_id]
        mode = run.params.get("mode", cell_id)
        score, mode_out = mod.run(mode=mode)
        run.add_metric("accuracy", score)
        run.output_path("mode.txt").write_text(f"{mode_out}\n", encoding="utf-8")
        return

    phase, cell_id = phased
    mod = PHASED_CELLS[(phase, cell_id)]
    mode = run.params.get("mode", "y")

    if phase == 1:
        score, weights = mod.run(mode=mode)
    else:
        path = run.handoff_artifacts.get("model")
        if path is None:
            raise RuntimeError("phase 2 expected handoff artifact stem 'model' from phase 1")
        prior = Path(path).read_bytes()
        score, weights = mod.run(mode=mode, prior=prior)

    run.add_metric("accuracy", score)
    run.write_output("model.bin", weights)
    run.pin_artifact("model", "output/model.bin")


if __name__ == "__main__":
    raise SystemExit(main(runner))
