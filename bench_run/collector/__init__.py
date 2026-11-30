from bench_run.collector.base import (
    Event,
    LogLine,
    MetricSet,
    ProgressLine,
    Scope,
    Collector,
)
from bench_run.collector.local import LocalCollector

__all__ = [
    "Event",
    "LogLine",
    "MetricSet",
    "ProgressLine",
    "Scope",
    "Collector",
    "LocalCollector",
]

try:
    from bench_run.collector.worker import WorkerCollector

    __all__.append("WorkerCollector")
except ImportError:
    pass
