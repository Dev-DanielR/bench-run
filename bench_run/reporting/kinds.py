"""Metric value shapes: scalars, categoricals, and structured ``kind`` payloads."""

from __future__ import annotations

from typing import Any

KIND_CONFUSION = "confusion"
KIND_ROC = "roc"
KIND_SERIES = "series"
KIND_HEATMAP = "heatmap"
KIND_HISTOGRAM = "histogram"
KIND_PIE = "pie"

KNOWN_KINDS = frozenset(
    {
        KIND_CONFUSION,
        KIND_ROC,
        KIND_SERIES,
        KIND_HEATMAP,
        KIND_HISTOGRAM,
        KIND_PIE,
    }
)


def is_structured(value: Any) -> bool:
    return isinstance(value, dict) and isinstance(value.get("kind"), str)


def structured_kind(value: Any) -> str | None:
    if not is_structured(value):
        return None
    k = str(value["kind"]).strip().lower()
    return k or None


def is_categorical(value: Any) -> bool:
    """bool / str are categorical; int stays numeric (scores)."""
    return isinstance(value, bool) or isinstance(value, str)


def is_numeric_scalar(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        if isinstance(value, float):
            import math

            if math.isnan(value) or math.isinf(value):
                return False
        return True
    return False


def validate_kind_payload(value: dict[str, Any]) -> str | None:
    """Return an error message if invalid; ``None`` if ok or unknown kind."""
    kind = structured_kind(value)
    if kind is None:
        return "missing kind"
    if kind not in KNOWN_KINDS:
        return None
    if kind == KIND_CONFUSION:
        labels = value.get("labels")
        matrix = value.get("matrix")
        if not isinstance(labels, list) or not labels:
            return "confusion: labels required"
        if not isinstance(matrix, list) or len(matrix) != len(labels):
            return "confusion: matrix must match labels"
        for row in matrix:
            if not isinstance(row, list) or len(row) != len(labels):
                return "confusion: matrix must be square"
        return None
    if kind == KIND_ROC:
        fpr, tpr = value.get("fpr"), value.get("tpr")
        if not isinstance(fpr, list) or not isinstance(tpr, list) or len(fpr) != len(tpr):
            return "roc: fpr and tpr lists of equal length required"
        return None
    if kind == KIND_SERIES:
        x, y = value.get("x"), value.get("y")
        if not isinstance(x, list) or not isinstance(y, list) or len(x) != len(y):
            return "series: x and y lists of equal length required"
        return None
    if kind == KIND_HEATMAP:
        matrix = value.get("matrix")
        if not isinstance(matrix, list) or not matrix or not isinstance(matrix[0], list):
            return "heatmap: matrix required"
        return None
    if kind == KIND_HISTOGRAM:
        if "values" in value and isinstance(value.get("values"), list):
            return None
        if isinstance(value.get("bins"), list) and isinstance(value.get("counts"), list):
            return None
        return "histogram: values or bins+counts required"
    if kind == KIND_PIE:
        labels, sizes = value.get("labels"), value.get("sizes")
        if not isinstance(labels, list) or not isinstance(sizes, list) or len(labels) != len(sizes):
            return "pie: labels and sizes lists of equal length required"
        return None
    return None
