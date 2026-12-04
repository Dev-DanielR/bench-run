"""matplotlib Agg charts for ablation/matrix/campaign (requires ``bench-run[figures]``)."""

from __future__ import annotations

import io
from dataclasses import dataclass, field, replace
from typing import Any, Sequence

from bench_run.extras import FIGURES_EXTRA_HINT

# Baseline / positive-delta / negative-delta / neutral
_COLOR_BASELINE = "#4C78A8"
_COLOR_POS = "#59A14F"
_COLOR_NEG = "#E15759"
_COLOR_NEUTRAL = "#9C755F"
_COLOR_DEFAULT = "#4C78A8"


@dataclass(frozen=True)
class FigureOptions:
    """Render knobs for ablation/matrix bars and campaign summary."""

    metrics: list[str] = field(default_factory=list)
    style: str = "bar"  # bar | barh | delta
    highlight_baseline: bool = True
    show_delta: bool = True
    dpi: int = 120
    figsize: str | tuple[float, float] = "auto"
    formats: list[str] = field(default_factory=lambda: ["png"])
    summary: bool = False  # campaign: emit summary figure
    title_context: str | None = None


def resolve_figure_options(
    section: dict[str, Any] | None = None,
    *,
    flat_metrics: list[str] | None = None,
) -> FigureOptions:
    """Build options from a ``figures`` TOML table plus optional flat ``figure_metrics``."""
    sec = dict(section or {})
    metrics = list(sec.get("metrics") or [])
    if not metrics and flat_metrics:
        metrics = list(flat_metrics)

    style = str(sec.get("style") or "bar").lower()
    if style not in ("bar", "barh", "delta"):
        style = "bar"

    formats_raw = sec.get("formats")
    if formats_raw is None:
        formats = ["png"]
    elif isinstance(formats_raw, str):
        formats = [formats_raw.lower()]
    else:
        formats = [str(f).lower() for f in formats_raw]
    formats = [f for f in formats if f in ("png", "svg")] or ["png"]

    figsize: str | tuple[float, float] = "auto"
    raw_fig = sec.get("figsize", "auto")
    if isinstance(raw_fig, (list, tuple)) and len(raw_fig) == 2:
        figsize = (float(raw_fig[0]), float(raw_fig[1]))
    elif raw_fig not in (None, "auto"):
        figsize = "auto"

    def _bool(key: str, default: bool) -> bool:
        if key not in sec:
            return default
        return bool(sec[key])

    summary = bool(sec.get("summary", sec.get("enabled", False)))

    return FigureOptions(
        metrics=metrics,
        style=style,
        highlight_baseline=_bool("highlight_baseline", True),
        show_delta=_bool("show_delta", True),
        dpi=int(sec.get("dpi") or 120),
        figsize=figsize,
        formats=formats,
        summary=summary,
        title_context=sec.get("title_context"),
    )


def _import_pyplot():
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        return plt
    except ImportError as exc:
        raise ImportError(FIGURES_EXTRA_HINT) from exc


def _apply_axes(ax: Any) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(True, axis="y", alpha=0.3)
    ax.tick_params(labelsize=9)


def _figsize_for(n: int, options: FigureOptions, *, horizontal: bool = False) -> tuple[float, float]:
    if isinstance(options.figsize, tuple):
        return options.figsize
    if horizontal:
        return (6.0, max(3.0, 0.55 * n))
    return (max(6.0, 1.2 * n), 4.0)


def _savefig(fig: Any, fmt: str, dpi: int) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format=fmt, dpi=dpi, bbox_inches="tight")
    return buf.getvalue()


def _emit(fig: Any, stem: str, options: FigureOptions, plt: Any) -> list[tuple[str, bytes]]:
    out: list[tuple[str, bytes]] = []
    try:
        for fmt in options.formats:
            out.append((f"{stem}.{fmt}", _savefig(fig, fmt, options.dpi)))
    finally:
        plt.close(fig)
    return out


def _bar_colors(
    labels: Sequence[str],
    deltas: Sequence[float],
    baseline: str | None,
    style: str,
) -> list[str]:
    if style != "delta":
        return [_COLOR_DEFAULT] * len(labels)
    colors: list[str] = []
    for lab, d in zip(labels, deltas):
        if baseline is not None and lab == baseline:
            colors.append(_COLOR_BASELINE)
        elif d > 0:
            colors.append(_COLOR_POS)
        elif d < 0:
            colors.append(_COLOR_NEG)
        else:
            colors.append(_COLOR_NEUTRAL)
    return colors


def render_ablation_figures(
    compare: dict[str, Any],
    options: FigureOptions | None = None,
) -> list[tuple[str, bytes]]:
    """Render ``{metric}.{png|svg}`` bar charts. Returns ``(filename, bytes)`` pairs.

    Raises ``ImportError`` when matplotlib is not installed.
    """
    opts = options or FigureOptions()
    plt = _import_pyplot()

    metrics = list(compare.get("metrics") or [])
    cells = compare.get("cells") or {}
    cell_ids = list(cells.keys())
    baseline = compare.get("baseline_cell")
    horizontal = opts.style == "barh"
    rendered: list[tuple[str, bytes]] = []

    for metric in metrics:
        means: list[float] = []
        stds: list[float] = []
        deltas: list[float] = []
        labels: list[str] = []
        for cid in cell_ids:
            entry = (cells.get(cid) or {}).get(metric)
            if not isinstance(entry, dict) or "mean" not in entry:
                continue
            labels.append(cid)
            means.append(float(entry["mean"]))
            stds.append(float(entry.get("std") or 0.0))
            deltas.append(float(entry.get("delta") or 0.0))
        if not labels:
            continue

        n = len(labels)
        fig, ax = plt.subplots(figsize=_figsize_for(n, opts, horizontal=horizontal))
        colors = _bar_colors(labels, deltas, baseline if isinstance(baseline, str) else None, opts.style)
        x = list(range(n))

        if horizontal:
            ax.barh(x, means, xerr=stds, color=colors, capsize=4, edgecolor="black", linewidth=0.4)
            ax.set_yticks(x)
            ax.set_yticklabels(labels)
            ax.set_xlabel(metric)
            ax.set_ylabel("cell id")
            if opts.highlight_baseline and isinstance(baseline, str) and baseline in labels:
                b_mean = means[labels.index(baseline)]
                ax.axvline(b_mean, color=_COLOR_BASELINE, linestyle="--", linewidth=1.2, alpha=0.85)
            if opts.show_delta:
                for i, (m, d) in enumerate(zip(means, deltas)):
                    ax.annotate(
                        f"{d:+.3g}",
                        (m, i),
                        textcoords="offset points",
                        xytext=(6, 0),
                        ha="left",
                        va="center",
                        fontsize=8,
                    )
        else:
            ax.bar(x, means, yerr=stds, color=colors, capsize=4, edgecolor="black", linewidth=0.4)
            ax.set_xticks(x)
            ax.set_xticklabels(labels, rotation=15 if n > 4 else 0, ha="right" if n > 4 else "center")
            ax.set_xlabel("cell id")
            ax.set_ylabel(metric)
            if opts.highlight_baseline and isinstance(baseline, str) and baseline in labels:
                b_mean = means[labels.index(baseline)]
                ax.axhline(b_mean, color=_COLOR_BASELINE, linestyle="--", linewidth=1.2, alpha=0.85)
            if opts.show_delta:
                y_span = (max(means) - min(means)) if means else 0.0
                offset = max(abs(m) for m in means) * 0.02 if means else 0.02
                offset = max(offset, y_span * 0.03, 0.01)
                for i, (m, s, d) in enumerate(zip(means, stds, deltas)):
                    ax.annotate(
                        f"{d:+.3g}",
                        (i, m + s),
                        textcoords="offset points",
                        xytext=(0, 4),
                        ha="center",
                        va="bottom",
                        fontsize=8,
                    )

        ctx = opts.title_context
        if ctx:
            title = f"{ctx} — {metric}"
        elif isinstance(baseline, str) and baseline:
            title = f"{metric} vs {baseline}"
        else:
            title = metric
        ax.set_title(title)
        _apply_axes(ax)
        if horizontal:
            ax.grid(True, axis="x", alpha=0.3)
            ax.grid(False, axis="y")
        rendered.extend(_emit(fig, metric, opts, plt))

    return rendered


def render_campaign_summary(
    winners: dict[str, Any],
    options: FigureOptions | None = None,
    *,
    title: str = "Campaign winners",
) -> list[tuple[str, bytes]]:
    """Render ``summary.{png|svg}`` from ``winners.json`` phases.

    X = phase id order; Y = winner metric value; annotate winning cell id.
    Raises ``ImportError`` when matplotlib is not installed.
    """
    opts = options or FigureOptions()
    phases = winners.get("phases") or {}
    if not phases:
        return []

    # Preserve insertion order of phase keys (JSON object order).
    items: list[tuple[str, dict[str, Any]]] = []
    for pid, entry in phases.items():
        if isinstance(entry, dict) and entry.get("value") is not None:
            items.append((str(pid), entry))
    if not items:
        return []

    plt = _import_pyplot()
    labels = [pid for pid, _ in items]
    values = [float(e["value"]) for _, e in items]
    cell_ids = [str(e.get("cell_id") or "") for _, e in items]
    metric = next((e.get("metric") for _, e in items if e.get("metric")), None)

    n = len(labels)
    fig, ax = plt.subplots(figsize=_figsize_for(n, opts))
    x = list(range(n))
    ax.plot(x, values, marker="o", color=_COLOR_DEFAULT, linewidth=1.5)
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_xlabel("phase")
    ax.set_ylabel(str(metric) if metric else "value")
    for i, (v, cid) in enumerate(zip(values, cell_ids)):
        if cid:
            ax.annotate(
                cid,
                (i, v),
                textcoords="offset points",
                xytext=(0, 8),
                ha="center",
                fontsize=8,
            )
    ax.set_title(opts.title_context or title)
    _apply_axes(ax)
    return _emit(fig, "summary", opts, plt)


def with_title_context(options: FigureOptions, context: str | None) -> FigureOptions:
    """Return options with ``title_context`` set when provided."""
    if not context:
        return options
    return replace(options, title_context=context)


def figure_filename(name: str) -> str:
    """Ensure ``name`` has a ``.png`` or ``.svg`` suffix."""
    lower = name.lower()
    if lower.endswith((".png", ".svg")):
        return name
    return f"{name}.png"


def render_ablation_figures_safe(
    compare: dict[str, Any],
    options: FigureOptions | None = None,
    errors: list[str] | None = None,
) -> list[tuple[str, bytes]]:
    """Like :func:`render_ablation_figures`, but degrade instead of raising.

    When ``errors`` is a list, any rendering failure (including the missing
    ``figures`` extra) is appended as a message and ``[]`` is returned, so
    stats/compare and run status never depend on matplotlib. With ``errors``
    ``None`` this is exactly ``render_ablation_figures`` (fail-closed).
    """
    if errors is None:
        return render_ablation_figures(compare, options)
    try:
        return render_ablation_figures(compare, options)
    except Exception as exc:
        errors.append(str(exc) if isinstance(exc, ImportError) else f"{type(exc).__name__}: {exc}")
        return []
