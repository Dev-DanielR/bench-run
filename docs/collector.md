# Collector (telemetry)

**Collector** owns telemetry: logs, progress, and metrics. **Ledger** owns orchestration (claims, manifests, handoff). **Persistence** stores opaque bytes; Collector and Ledger write domain records through it.

## Local vs distributed

| Mode | Gather | Aggregate + durable seal |
|---|---|---|
| Local (`LocalCollector`) | Same process | Same process → Persistence |
| Distributed (`WorkerCollector`) | Worker process | Coordinator receives package → Persistence |

Worker Collector never seals durable records. The coordinator package path aggregates multipart fields and writes through Persistence.

## Events

| Event | Meaning |
|---|---|
| `LogLine(msg)` | Append ISO line to scope `log.txt` (+ optional console) |
| `ProgressLine(msg)` | Same durable path as log; orchestration status |
| `MetricSet(metrics)` | Full `{run, items}` snapshot → `metrics.json` |

`Scope` is `{layer, id, dir}`.

## Protocol

```python
class Collector(Protocol):
    def emit(self, scope: Scope, event: Event) -> None: ...
    def progress_bar(self, scope, total=None, *, title=None, tty_bar=None): ...
    def with_options(self, *, log_to_console=None, tty_bar=None) -> Collector: ...
    def metrics_snapshot(self, scope) -> dict | None: ...
    def log_text(self, scope) -> str | None: ...
```

## Backends

| Class | Role |
|---|---|
| `LocalCollector` | Gather + write under Persistence only; TTY bars (no Path fallback) |
| `WorkerCollector` | Local scratch + buffer for multipart send to coordinator |

`main` builds a collector from CLI flags. If omitted, layers default to `LocalCollector` with the ledger’s Persistence.

Worker package assembly reads log/metrics from `WorkerCollector` (fallback: disk).

## Layer helpers

| Helper | Emits |
|---|---|
| `write_to_log` | `LogLine` |
| `progress_line` | `ProgressLine` |
| `progress_bar` | Collector bar context |
| `add_metric` / `add_item_metric(s)` | `MetricSet` |

`write_output` / `put_output` stay on **Ledger**.

Collector is an internal metrics backend. A public hook (like `preflight_hook`) can come later if apps need custom telemetry.
