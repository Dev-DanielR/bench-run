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
    types: list[str] = field(default_factory=lambda: ["bar"])
    error: str = "std"  # none | std | sem | ci95 | ci99
    show_value: bool = True
    show_n: bool = True
    kind_maps: dict[str, list[str]] = field(default_factory=dict)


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

    types_raw = sec.get("types")
    if types_raw is None:
        types = ["bar"]
    elif isinstance(types_raw, str):
        types = [t.strip().lower() for t in types_raw.split(",") if t.strip()] or ["bar"]
    else:
        types = [str(t).lower() for t in types_raw] or ["bar"]

    error = str(sec.get("error") or "std").lower()
    if error not in ("none", "std", "sem", "ci95", "ci99"):
        error = "std"

    kind_maps: dict[str, list[str]] = {}
    for k in ("confusion", "roc", "series", "heatmap", "histogram", "pie"):
        if k in sec and isinstance(sec[k], list):
            kind_maps[k] = [str(x) for x in sec[k]]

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
        types=types,
        error=error,
        show_value=_bool("show_value", True),
        show_n=_bool("show_n", True),
        kind_maps=kind_maps,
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


def _fmt_num(x: float) -> str:
    """Human-friendly number for bar annotations (avoid ``6.32e+03`` for step counts)."""
    ax = abs(float(x))
    if ax == 0:
        return "0"
    if ax >= 1000 or (ax >= 100 and float(x) == int(x)):
        if float(x) == int(x) or ax >= 100:
            return f"{int(round(x)):,}"
    if ax >= 1:
        return f"{x:.4g}"
    return f"{x:.3g}"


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


def _title_for(metric: str, opts: FigureOptions, baseline: Any) -> str:
    ctx = opts.title_context
    if ctx:
        return f"{ctx} — {metric}"
    if isinstance(baseline, str) and baseline:
        return f"{metric} vs {baseline}"
    return metric


def _error_amounts(entries: list[dict[str, Any]], error: str) -> list[float]:
    out: list[float] = []
    for e in entries:
        n = int(e.get("n") or 0)
        if error == "none" or n < 2:
            out.append(0.0)
            continue
        if error == "sem":
            out.append(float(e.get("sem") or 0.0))
        elif error in ("ci95", "ci99"):
            ci = e.get(error)
            if isinstance(ci, dict) and "lo" in ci and "hi" in ci and "mean" in e:
                out.append(max(float(e["mean"]) - float(ci["lo"]), float(ci["hi"]) - float(e["mean"])))
            else:
                out.append(float(e.get("std") or 0.0))
        else:
            out.append(float(e.get("std") or 0.0))
    return out


def _stem(metric: str, ftype: str, types: list[str]) -> str:
    if len(types) == 1 and ftype in ("bar", "barh"):
        return metric
    if len(types) == 1 and types[0] == ftype:
        return metric
    return f"{metric}_{ftype}"


def _scalar_series(
    compare: dict[str, Any], metric: str
) -> tuple[list[str], list[dict[str, Any]]]:
    """Cells with a mean, plus all-missing cells (n=0) so figures can show 0/k reached."""
    cells = compare.get("cells") or {}
    labels: list[str] = []
    entries: list[dict[str, Any]] = []
    for cid in cells:
        entry = (cells.get(cid) or {}).get(metric)
        if not isinstance(entry, dict):
            continue
        if "mean" in entry or int(entry.get("n") or 0) == 0:
            labels.append(cid)
            entries.append(entry)
    return labels, entries


def _raw_values(
    cell_metrics: dict[str, list[dict[str, Any]]] | None, metric: str
) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    if not cell_metrics:
        return out
    for cid, runs in cell_metrics.items():
        vals: list[float] = []
        for r in runs:
            v = r.get(metric)
            if isinstance(v, bool):
                continue
            if isinstance(v, (int, float)):
                fv = float(v)
                if fv == fv and abs(fv) != float("inf"):
                    vals.append(fv)
        if vals:
            out[cid] = vals
    return out


def _render_bar(
    plt: Any,
    metric: str,
    compare: dict[str, Any],
    opts: FigureOptions,
    types: list[str],
) -> list[tuple[str, bytes]]:
    labels, entries = _scalar_series(compare, metric)
    if not labels:
        return []
    baseline = compare.get("baseline_cell")
    horizontal = opts.style == "barh"
    means = [float(e["mean"]) if "mean" in e else 0.0 for e in entries]
    has_mean = ["mean" in e for e in entries]
    errs = _error_amounts(entries, opts.error)
    deltas = [float(e.get("delta") or 0.0) if "delta" in e else 0.0 for e in entries]
    ns = [int(e.get("n") or 0) for e in entries]
    n_miss = [int(e.get("n_missing") or 0) for e in entries]
    n = len(labels)
    fig, ax = plt.subplots(figsize=_figsize_for(n, opts, horizontal=horizontal))
    colors = _bar_colors(labels, deltas, baseline if isinstance(baseline, str) else None, opts.style)
    x = list(range(n))
    yerr = [e if hm else 0.0 for e, hm in zip(errs, has_mean)] if opts.error != "none" else None

    bar_kwargs: dict[str, Any] = {
        "color": colors,
        "capsize": 4,
        "edgecolor": "black",
        "linewidth": 0.4,
    }
    if horizontal:
        bars = ax.barh(x, means, xerr=yerr, **bar_kwargs)
        ax.set_yticks(x)
        ax.set_yticklabels(labels)
        ax.set_xlabel(metric)
        ax.set_ylabel("cell id")
        if opts.highlight_baseline and isinstance(baseline, str) and baseline in labels:
            bi = labels.index(baseline)
            if has_mean[bi]:
                ax.axvline(means[bi], color=_COLOR_BASELINE, linestyle="--", linewidth=1.2, alpha=0.85)
    else:
        bars = ax.bar(x, means, yerr=yerr, **bar_kwargs)
        ax.set_xticks(x)
        ax.set_xticklabels(labels, rotation=15 if n > 4 else 0, ha="right" if n > 4 else "center")
        ax.set_xlabel("cell id")
        ax.set_ylabel(metric)
        if opts.highlight_baseline and isinstance(baseline, str) and baseline in labels:
            bi = labels.index(baseline)
            if has_mean[bi]:
                ax.axhline(means[bi], color=_COLOR_BASELINE, linestyle="--", linewidth=1.2, alpha=0.85)

    for i, bar in enumerate(bars):
        censored = bool(entries[i].get("censored")) or n_miss[i] > 0
        if not has_mean[i]:
            bar.set_hatch("///")
            bar.set_alpha(0.45)
        elif censored:
            bar.set_hatch("..")
            bar.set_alpha(0.7)

    for i, (m, err, d, nn, nm, hm) in enumerate(
        zip(means, errs, deltas, ns, n_miss, has_mean)
    ):
        parts: list[str] = []
        if hm and opts.show_value:
            if err and opts.error != "none" and err == err:
                parts.append(f"{_fmt_num(m)}±{_fmt_num(err)}")
            else:
                parts.append(_fmt_num(m))
        if hm and opts.show_delta and "delta" in entries[i]:
            sign = "+" if d >= 0 else ""
            parts.append(f"Δ{sign}{_fmt_num(d)}")
        if opts.show_n:
            total = nn + nm
            if nm or not hm:
                parts.append(f"{nn}/{total} reached")
            else:
                parts.append(f"n={nn}")
        if not parts:
            continue
        label = " ".join(parts)
        if horizontal:
            ax.annotate(label, (m, i), textcoords="offset points", xytext=(6, 0), ha="left", va="center", fontsize=7)
        else:
            ax.annotate(
                label,
                (i, m + (err if err and hm else 0)),
                textcoords="offset points",
                xytext=(0, 4),
                ha="center",
                va="bottom",
                fontsize=7,
            )

    ax.set_title(_title_for(metric, opts, baseline))
    _apply_axes(ax)
    if horizontal:
        ax.grid(True, axis="x", alpha=0.3)
        ax.grid(False, axis="y")
    return _emit(fig, _stem(metric, "bar", types), opts, plt)


def _render_box(
    plt: Any,
    metric: str,
    cell_metrics: dict[str, list[dict[str, Any]]] | None,
    opts: FigureOptions,
    types: list[str],
    baseline: Any,
) -> list[tuple[str, bytes]]:
    raw = _raw_values(cell_metrics, metric)
    if not raw:
        return []
    labels = list(raw.keys())
    data = [raw[k] for k in labels]
    fig, ax = plt.subplots(figsize=_figsize_for(len(labels), opts))
    try:
        ax.boxplot(data, tick_labels=labels, patch_artist=True)
    except TypeError:
        ax.boxplot(data, labels=labels, patch_artist=True)
    ax.set_ylabel(metric)
    ax.set_xlabel("cell id")
    ax.set_title(_title_for(metric, opts, baseline))
    _apply_axes(ax)
    return _emit(fig, _stem(metric, "box", types), opts, plt)


def _render_hist(
    plt: Any,
    metric: str,
    cell_metrics: dict[str, list[dict[str, Any]]] | None,
    compare: dict[str, Any],
    opts: FigureOptions,
    types: list[str],
) -> list[tuple[str, bytes]]:
    raw = _raw_values(cell_metrics, metric)
    baseline = compare.get("baseline_cell")
    # kind=histogram payloads
    cells = compare.get("cells") or {}
    kind_vals: list[float] = []
    for cid, cdata in cells.items():
        entry = (cdata or {}).get(metric)
        if isinstance(entry, dict) and entry.get("kind") == "histogram":
            for payload in entry.get("values") or []:
                if isinstance(payload, dict) and isinstance(payload.get("values"), list):
                    kind_vals.extend(float(x) for x in payload["values"] if isinstance(x, (int, float)))
    if raw:
        fig, ax = plt.subplots(figsize=_figsize_for(max(len(raw), 1), opts))
        for cid, vals in raw.items():
            ax.hist(vals, bins="auto", alpha=0.45, label=cid)
        ax.legend(fontsize=8)
        ax.set_xlabel(metric)
        ax.set_ylabel("count")
        ax.set_title(_title_for(metric, opts, baseline))
        _apply_axes(ax)
        return _emit(fig, _stem(metric, "hist", types), opts, plt)
    if kind_vals:
        fig, ax = plt.subplots(figsize=_figsize_for(1, opts))
        ax.hist(kind_vals, bins="auto", color=_COLOR_DEFAULT, alpha=0.8)
        ax.set_xlabel(metric)
        ax.set_ylabel("count")
        ax.set_title(_title_for(metric, opts, baseline))
        _apply_axes(ax)
        return _emit(fig, _stem(metric, "hist", types), opts, plt)
    return []


def _first_kind_payloads(compare: dict[str, Any], metric: str, kind: str) -> list[dict[str, Any]]:
    cells = compare.get("cells") or {}
    out: list[dict[str, Any]] = []
    for cdata in cells.values():
        entry = (cdata or {}).get(metric)
        if not isinstance(entry, dict):
            continue
        if entry.get("kind") == kind:
            for v in entry.get("values") or []:
                if isinstance(v, dict):
                    out.append(v)
        elif isinstance(entry.get("values"), list) and entry.get("kind") == kind:
            out.extend(v for v in entry["values"] if isinstance(v, dict))
    return out


def _metric_forced_kind(metric: str, opts: FigureOptions) -> str | None:
    for kind, keys in (opts.kind_maps or {}).items():
        if metric in keys:
            return kind
    return None


def _render_line_scatter(
    plt: Any,
    metric: str,
    compare: dict[str, Any],
    opts: FigureOptions,
    types: list[str],
    ftype: str,
) -> list[tuple[str, bytes]]:
    payloads = _first_kind_payloads(compare, metric, "series")
    if not payloads:
        # mean vs ordinal cell index as a weak line fallback when requested
        labels, entries = _scalar_series(compare, metric)
        if len(labels) < 2:
            return []
        xs = list(range(len(labels)))
        ys = [float(e["mean"]) for e in entries]
        fig, ax = plt.subplots(figsize=_figsize_for(len(labels), opts))
        if ftype == "scatter":
            ax.scatter(xs, ys, color=_COLOR_DEFAULT)
        else:
            ax.plot(xs, ys, marker="o", color=_COLOR_DEFAULT)
        ax.set_xticks(xs)
        ax.set_xticklabels(labels, rotation=15 if len(labels) > 4 else 0)
        ax.set_ylabel(metric)
        ax.set_title(_title_for(metric, opts, compare.get("baseline_cell")))
        _apply_axes(ax)
        return _emit(fig, _stem(metric, ftype, types), opts, plt)

    fig, ax = plt.subplots(figsize=_figsize_for(1, opts))
    for i, p in enumerate(payloads):
        x, y = p.get("x") or [], p.get("y") or []
        if ftype == "scatter":
            ax.scatter(x, y, label=f"run{i}", alpha=0.8)
        else:
            ax.plot(x, y, marker="o", label=f"run{i}", alpha=0.8)
    if len(payloads) > 1:
        ax.legend(fontsize=7)
    ax.set_title(_title_for(metric, opts, compare.get("baseline_cell")))
    _apply_axes(ax)
    return _emit(fig, _stem(metric, ftype, types), opts, plt)


def _render_pie(
    plt: Any,
    metric: str,
    compare: dict[str, Any],
    opts: FigureOptions,
    types: list[str],
) -> list[tuple[str, bytes]]:
    payloads = _first_kind_payloads(compare, metric, "pie")
    if payloads:
        p = payloads[0]
        labels, sizes = list(p.get("labels") or []), [float(s) for s in (p.get("sizes") or [])]
    else:
        # categorical counts from first cell with counts
        labels, sizes = [], []
        for cdata in (compare.get("cells") or {}).values():
            entry = (cdata or {}).get(metric)
            if isinstance(entry, dict) and isinstance(entry.get("counts"), dict):
                labels = list(entry["counts"].keys())
                sizes = [float(v) for v in entry["counts"].values()]
                break
        if not labels:
            return []
    fig, ax = plt.subplots(figsize=_figsize_for(1, opts))
    ax.pie(sizes, labels=labels, autopct="%1.1f%%")
    ax.set_title(_title_for(metric, opts, compare.get("baseline_cell")))
    return _emit(fig, _stem(metric, "pie", types), opts, plt)


def _render_matrix_image(
    plt: Any,
    metric: str,
    compare: dict[str, Any],
    opts: FigureOptions,
    types: list[str],
    kind: str,
) -> list[tuple[str, bytes]]:
    payloads = _first_kind_payloads(compare, metric, kind)
    if not payloads:
        return []
    # Aggregate confusion by sum when labels match
    if kind == "confusion":
        labels0 = list(payloads[0].get("labels") or [])
        n = len(labels0)
        acc = [[0.0] * n for _ in range(n)]
        ok = True
        for p in payloads:
            if list(p.get("labels") or []) != labels0:
                ok = False
                break
            for i, row in enumerate(p.get("matrix") or []):
                for j, v in enumerate(row):
                    acc[i][j] += float(v)
        matrix = acc if ok else payloads[0].get("matrix")
        x_labels = y_labels = labels0
    else:
        p = payloads[0]
        matrix = p.get("matrix")
        x_labels = list(p.get("x_labels") or [])
        y_labels = list(p.get("y_labels") or [])
    if not isinstance(matrix, list) or not matrix:
        return []
    fig, ax = plt.subplots(figsize=_figsize_for(max(len(matrix), 1), opts))
    im = ax.imshow(matrix, cmap="Blues")
    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    if x_labels:
        ax.set_xticks(range(len(x_labels)))
        ax.set_xticklabels(x_labels, rotation=45, ha="right")
    if y_labels:
        ax.set_yticks(range(len(y_labels)))
        ax.set_yticklabels(y_labels)
    ax.set_title(_title_for(metric, opts, compare.get("baseline_cell")))
    return _emit(fig, _stem(metric, kind, types), opts, plt)


def _render_roc(
    plt: Any,
    metric: str,
    compare: dict[str, Any],
    opts: FigureOptions,
    types: list[str],
) -> list[tuple[str, bytes]]:
    payloads = _first_kind_payloads(compare, metric, "roc")
    if not payloads:
        return []
    fig, ax = plt.subplots(figsize=_figsize_for(1, opts))
    ax.plot([0, 1], [0, 1], linestyle="--", color="#bbbbbb", linewidth=1)
    for i, p in enumerate(payloads):
        fpr, tpr = p.get("fpr") or [], p.get("tpr") or []
        auc = p.get("auc")
        label = f"run{i}" + (f" auc={auc:.3g}" if isinstance(auc, (int, float)) else "")
        ax.plot(fpr, tpr, label=label)
    ax.set_xlabel("FPR")
    ax.set_ylabel("TPR")
    ax.set_title(_title_for(metric, opts, compare.get("baseline_cell")))
    if len(payloads) > 1:
        ax.legend(fontsize=7)
    _apply_axes(ax)
    return _emit(fig, _stem(metric, "roc", types), opts, plt)


def render_ablation_figures(
    compare: dict[str, Any],
    options: FigureOptions | None = None,
    *,
    cell_metrics: dict[str, list[dict[str, Any]]] | None = None,
) -> list[tuple[str, bytes]]:
    """Render configured figure types. Returns ``(filename, bytes)`` pairs.

    Raises ``ImportError`` when matplotlib is not installed.
    Pass ``cell_metrics`` (cell_id → list of cell metric dicts) for box/hist over raw repeats.
    """
    opts = options or FigureOptions()
    plt = _import_pyplot()
    types = [t.lower() for t in (opts.types or ["bar"])]
    if opts.style == "barh" and "bar" in types:
        types = ["barh" if t == "bar" else t for t in types]

    metrics = list(opts.metrics or compare.get("metrics") or [])
    if not metrics:
        metrics = list(compare.get("metrics") or [])
    rendered: list[tuple[str, bytes]] = []
    baseline = compare.get("baseline_cell")

    for metric in metrics:
        forced = _metric_forced_kind(metric, opts)
        # Detect kind from compare entry
        detected = None
        for cdata in (compare.get("cells") or {}).values():
            entry = (cdata or {}).get(metric)
            if isinstance(entry, dict) and entry.get("kind"):
                detected = str(entry["kind"])
                break
        kind = forced or detected

        for ftype in types:
            if ftype in ("bar", "barh") and (kind is None or kind not in ("confusion", "roc", "pie", "heatmap")):
                if ftype == "barh":
                    rendered.extend(
                        _render_bar(plt, metric, compare, replace(opts, style="barh"), types)
                    )
                else:
                    rendered.extend(_render_bar(plt, metric, compare, opts, types))
            elif ftype == "box":
                rendered.extend(_render_box(plt, metric, cell_metrics, opts, types, baseline))
            elif ftype == "hist":
                rendered.extend(_render_hist(plt, metric, cell_metrics, compare, opts, types))
            elif ftype in ("line", "scatter"):
                rendered.extend(_render_line_scatter(plt, metric, compare, opts, types, ftype))
            elif ftype == "pie" or kind == "pie":
                if ftype == "pie" or kind == "pie":
                    rendered.extend(_render_pie(plt, metric, compare, opts, types))
            elif ftype in ("heatmap", "confusion") or kind in ("heatmap", "confusion"):
                use = ftype if ftype in ("heatmap", "confusion") else kind
                if use in ("heatmap", "confusion"):
                    rendered.extend(_render_matrix_image(plt, metric, compare, opts, types, use))
            elif ftype == "roc" or kind == "roc":
                rendered.extend(_render_roc(plt, metric, compare, opts, types))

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
    *,
    cell_metrics: dict[str, list[dict[str, Any]]] | None = None,
) -> list[tuple[str, bytes]]:
    """Like :func:`render_ablation_figures`, but degrade instead of raising.

    When ``errors`` is a list, any rendering failure (including the missing
    ``figures`` extra) is appended as a message and ``[]`` is returned, so
    stats/compare and run status never depend on matplotlib. With ``errors``
    ``None`` this is exactly ``render_ablation_figures`` (fail-closed).
    """
    if errors is None:
        return render_ablation_figures(compare, options, cell_metrics=cell_metrics)
    try:
        return render_ablation_figures(compare, options, cell_metrics=cell_metrics)
    except Exception as exc:
        errors.append(str(exc) if isinstance(exc, ImportError) else f"{type(exc).__name__}: {exc}")
        return []
