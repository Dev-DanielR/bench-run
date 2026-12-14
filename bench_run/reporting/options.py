"""Stats / figure options and loading from ``configs/reporting`` (+ inline overrides)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from bench_run.config import (
    ConfigError,
    dump_toml,
    load_toml,
    resolve_reporting_config_path,
    toml_bytes,
)
from bench_run.reporting.figures import FigureOptions, resolve_figure_options

DEFAULT_STATS_FIELDS = [
    "mean",
    "std",
    "sem",
    "min",
    "max",
    "median",
    "q25",
    "q75",
    "ci95",
    "ci99",
]

SCALAR_FIGURE_TYPES = frozenset({"bar", "box", "hist", "line", "scatter"})
KIND_FIGURE_TYPES = frozenset({"pie", "heatmap", "confusion", "roc", "line", "scatter", "hist"})
ALL_FIGURE_TYPES = frozenset(SCALAR_FIGURE_TYPES | KIND_FIGURE_TYPES | {"barh"})


@dataclass(frozen=True)
class StatsOptions:
    """Knobs for ``build_stats``."""

    fields: tuple[str, ...] = tuple(DEFAULT_STATS_FIELDS)
    bootstrap: int = 0
    bootstrap_seed: int = 0
    # Per-metric sentinel → treat as missing at stats time (does not rewrite metrics.json).
    missing_values: dict[str, Any] = field(default_factory=dict)
    # If set, only these metric keys enter stats; ``exclude`` always applied.
    metrics: tuple[str, ...] | None = None
    exclude: tuple[str, ...] = ()

    @property
    def include_all_fields(self) -> bool:
        return not self.fields or self.fields == ("all",) or "all" in self.fields


def _as_str_tuple(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        return tuple(p.strip() for p in raw.split(",") if p.strip())
    return tuple(str(x) for x in raw)


def resolve_stats_options(section: dict[str, Any] | None = None) -> StatsOptions:
    sec = dict(section or {})
    raw_fields = sec.get("fields", "all")
    if raw_fields is None or raw_fields == "all" or raw_fields == ["all"]:
        fields: tuple[str, ...] = ("all",)
    elif isinstance(raw_fields, str):
        fields = tuple(p.strip() for p in raw_fields.split(",") if p.strip()) or ("all",)
    else:
        fields = tuple(str(x) for x in raw_fields) or ("all",)
    raw_missing = sec.get("missing_values") or {}
    missing_values: dict[str, Any] = {}
    if isinstance(raw_missing, dict):
        missing_values = {str(k): v for k, v in raw_missing.items()}
    metrics_t = _as_str_tuple(sec.get("metrics"))
    exclude_t = _as_str_tuple(sec.get("exclude"))
    return StatsOptions(
        fields=fields,
        bootstrap=max(0, int(sec.get("bootstrap") or 0)),
        bootstrap_seed=int(sec.get("bootstrap_seed") or 0),
        missing_values=missing_values,
        metrics=metrics_t or None,
        exclude=exclude_t,
    )


def _expand_figure_section(sec: dict[str, Any]) -> dict[str, Any]:
    """Normalize reporting ``[figures]`` keys onto the resolve_figure_options schema."""
    out = dict(sec)
    types_raw = out.get("types")
    if types_raw is None:
        types = ["bar"]
    elif isinstance(types_raw, str):
        types = [t.strip().lower() for t in types_raw.split(",") if t.strip()]
    else:
        types = [str(t).lower() for t in types_raw]
    types = [t for t in types if t in ALL_FIGURE_TYPES] or ["bar"]
    out["types"] = types

    error = str(out.get("error") or "std").lower()
    if error not in ("none", "std", "sem", "ci95", "ci99"):
        error = "std"
    out["error"] = error

    for key, default in (("show_value", True), ("show_n", True)):
        if key not in out:
            out[key] = default
    return out


def resolve_figure_options_extended(
    section: dict[str, Any] | None = None,
    *,
    flat_metrics: list[str] | None = None,
) -> FigureOptions:
    """Like :func:`resolve_figure_options` with ``types`` / ``error`` / ``show_value`` / ``show_n``."""
    sec = _expand_figure_section(dict(section or {}))
    base = resolve_figure_options(sec, flat_metrics=flat_metrics)
    return replace(
        base,
        types=list(sec["types"]),
        error=str(sec["error"]),
        show_value=bool(sec.get("show_value", True)),
        show_n=bool(sec.get("show_n", True)),
        kind_maps={
            k: list(sec[k]) if isinstance(sec.get(k), list) else []
            for k in ("confusion", "roc", "series", "heatmap", "histogram", "pie")
            if k in sec
        },
    )


@dataclass(frozen=True)
class ReportingOptions:
    stats: StatsOptions = field(default_factory=StatsOptions)
    figures: FigureOptions = field(default_factory=FigureOptions)
    raw: dict[str, Any] = field(default_factory=dict)

    def merged_toml_dict(self) -> dict[str, Any]:
        """Dict suitable for sealing as ``reporting.toml``."""
        if self.raw:
            return dict(self.raw)
        fig = asdict(self.figures)
        # drop non-toml noise
        fig.pop("title_context", None)
        return {"stats": asdict(self.stats), "figures": fig}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_reporting_data(
    ref: str | Path | None,
    *,
    inline_figures: dict[str, Any] | None = None,
    inline_stats: dict[str, Any] | None = None,
    flat_figure_metrics: list[str] | None = None,
) -> dict[str, Any]:
    """Load reporting TOML (or defaults) and merge inline overrides (inline wins)."""
    data: dict[str, Any] = {"stats": {}, "figures": {}}
    if ref is not None and str(ref).strip():
        path = resolve_reporting_config_path(ref)
        loaded = load_toml(path)
        if not isinstance(loaded, dict):
            raise ConfigError(f"reporting config must be a table: {path}")
        data = {
            "stats": dict(loaded.get("stats") or {}),
            "figures": dict(loaded.get("figures") or {}),
        }
        for k, v in loaded.items():
            if k not in ("stats", "figures"):
                data[k] = v
    if inline_stats:
        data["stats"] = _deep_merge(dict(data.get("stats") or {}), dict(inline_stats))
    fig = dict(data.get("figures") or {})
    if flat_figure_metrics and not fig.get("metrics"):
        fig["metrics"] = list(flat_figure_metrics)
    if inline_figures:
        fig = _deep_merge(fig, dict(inline_figures))
    data["figures"] = fig
    return data


def load_reporting_options(
    ref: str | Path | None = None,
    *,
    inline_figures: dict[str, Any] | None = None,
    inline_stats: dict[str, Any] | None = None,
    flat_figure_metrics: list[str] | None = None,
) -> ReportingOptions:
    data = load_reporting_data(
        ref,
        inline_figures=inline_figures,
        inline_stats=inline_stats,
        flat_figure_metrics=flat_figure_metrics,
    )
    return ReportingOptions(
        stats=resolve_stats_options(data.get("stats")),
        figures=resolve_figure_options_extended(
            data.get("figures"),
            flat_metrics=flat_figure_metrics,
        ),
        raw=data,
    )


def reporting_options_from_layer_section(msec: dict[str, Any]) -> ReportingOptions:
    """Resolve ``reporting =`` plus inline ``[stats]`` / ``[figures]`` / ``figure_metrics``."""
    return load_reporting_options(
        msec.get("reporting"),
        inline_figures=msec.get("figures") if isinstance(msec.get("figures"), dict) else None,
        inline_stats=msec.get("stats") if isinstance(msec.get("stats"), dict) else None,
        flat_figure_metrics=list(msec.get("figure_metrics") or []) or None,
    )


def load_sealed_reporting_options(result_dir: Path, msec: dict[str, Any] | None = None) -> ReportingOptions:
    """Prefer ``result_dir/reporting.toml``; else resolve from layer section."""
    sealed = Path(result_dir) / "reporting.toml"
    if sealed.is_file():
        data = load_toml(sealed)
        return ReportingOptions(
            stats=resolve_stats_options(data.get("stats")),
            figures=resolve_figure_options_extended(data.get("figures")),
            raw=dict(data),
        )
    return reporting_options_from_layer_section(dict(msec or {}))


def seal_reporting_toml(path: Path, options: ReportingOptions | dict[str, Any]) -> None:
    """Write merged reporting definition next to a result dir's ``config.toml``."""
    data = options.merged_toml_dict() if isinstance(options, ReportingOptions) else dict(options)
    dump_toml(data, path)


def reporting_toml_bytes(options: ReportingOptions | dict[str, Any]) -> bytes:
    data = options.merged_toml_dict() if isinstance(options, ReportingOptions) else dict(options)
    return toml_bytes(data)
