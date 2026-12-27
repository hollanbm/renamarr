# Instrumentation

Set `OTEL_PYTHON_DISABLED_INSTRUMENTATIONS` to turn off specific tracing features. Scans, renames and [command polling](../command-polling.md) still run as configured. [Workflow metrics](index.md#workflow-metrics) still include command waits and poll counts when you disable wait spans.

> **Disabling spans can leave sensitive fields visible.** For example, with `renamarr_items` disabled, HTTP spans can still carry media titles, paths and IDs. Use [trace exclusions](trace-exclusions.md) to remove those fields wherever they appear in traces.

## Supported identifiers

Renamarr reads a comma-separated list, ignores case and surrounding whitespace, and skips identifiers it doesn't recognize. Each selection takes precedence over [trace detail](trace-detail.md).

| Identifier         | What Renamarr disables                                                  | What remains                                                                           |
| ------------------ | ----------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `renamarr_items`   | Individual `renamarr.item` spans in full mode                           | HTTP requests can still appear under the phase. Compact mode already omits item spans. |
| `renamarr_polling` | The `renamarr.command.wait` span for each command                       | Individual status requests can still appear as HTTP spans.                             |
| `urllib3`          | HTTP spans, phase HTTP summaries and trace header injection by Renamarr | Scan, phase, wait and full-mode item spans remain available.                           |

With tracing enabled, Renamarr instruments urllib3 calls to the active Sonarr or Radarr instance by default. Requests carry trace context even when compact mode omits a fast read. Excluding the `http` field category also leaves this propagation enabled.

Renamarr skips HTTP instrumentation and its propagator settings when you disable `urllib3`, turn off tracing or set `OTEL_SDK_DISABLED=true`.

## Keep only scan and phase spans

In the default compact mode, disable command waits and HTTP instrumentation together.

```yaml
environment:
  OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
  OTEL_PYTHON_DISABLED_INSTRUMENTATIONS: renamarr_polling,urllib3
```

Remove `renamarr_polling` from the list to restore one span per command wait.

## Keep every HTTP request without item spans

Use full mode with `renamarr_items` disabled to see fast reads and individual polls without a separate span for each preview or verification.

```yaml
environment:
  OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
  RENAMARR_TRACE_DETAIL: full
  OTEL_PYTHON_DISABLED_INSTRUMENTATIONS: renamarr_items
```
