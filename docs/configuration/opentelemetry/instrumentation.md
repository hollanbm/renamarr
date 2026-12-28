# Instrumentation

If your [trace](traces.md) is hard to read, you can turn off the parts you don’t need. For example, hiding command waits leaves [status checks](../command-polling.md) running as usual. [Metrics](metrics.md) still count those checks and measure the wait.

> **Disabling spans can leave sensitive fields visible.** For example, with `renamarr_items` disabled, HTTP spans can still carry media titles, paths and IDs. Use [trace exclusions](trace-exclusions.md) to remove those fields wherever they appear in traces.

## Supported identifiers

Set `OTEL_PYTHON_DISABLED_INSTRUMENTATIONS` to one or more names from the table, separated by commas. The setting applies in [both trace modes](trace-detail.md). Renamarr ignores case, surrounding spaces and unknown names.

| Identifier         | What Renamarr disables                                                  | What remains                                                                           |
| ------------------ | ----------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `renamarr_items`   | Individual `renamarr.item` spans in full mode                           | HTTP requests can still appear under the phase. Compact mode already omits item spans. |
| `renamarr_polling` | The `renamarr.command.wait` span for each command                       | Individual status requests can still appear as HTTP spans.                             |
| `urllib3`          | HTTP spans, phase HTTP summaries and trace header injection by Renamarr | Scan, phase, wait and full-mode item spans remain available.                           |

With tracing enabled, Renamarr instruments urllib3 calls to the active Sonarr or Radarr instance by default. Requests carry trace context even when compact mode omits a fast read. Excluding the `http` field category also leaves this propagation enabled.

Renamarr skips HTTP instrumentation and its propagator settings when you disable `urllib3`, turn off tracing or set `OTEL_SDK_DISABLED=true`.

## Check HTTP span fields

Open a request span such as `GET /api/v3/command/{id}` and check `http.request.method` for `GET` and `url.template` for the route. In decoded OTLP, check that the urllib3 scope’s `schema_url` is `https://opentelemetry.io/schemas/1.21.0`.

Renamarr exports the same HTTP field names and schema URL regardless of `OTEL_SEMCONV_STABILITY_OPT_IN` and leaves your setting unchanged.

| Example result                           | `http.response.status_code` | `error.type`      |
| ---------------------------------------- | --------------------------- | ----------------- |
| Successful response                      | `200`                       | Absent            |
| HTTP error                               | `503`                       | `"503"`           |
| Connection failure                       | Absent                      | `transport_error` |
| Incomplete body after successful headers | `200`                       | `transport_error` |

The [`errors` exclusion](trace-exclusions.md#field-categories) removes `error.type`. The `http` exclusion keeps the method, status code and route template.

## Keep only scan and phase spans

In the default compact mode, disable command waits and HTTP instrumentation together.

```yaml
environment:
  OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: http://alloy:4318/v1/traces
  OTEL_PYTHON_DISABLED_INSTRUMENTATIONS: renamarr_polling,urllib3
```

Remove `renamarr_polling` from the list to restore one span per command wait.

## Keep every HTTP request without item spans

Use full mode with `renamarr_items` disabled to see fast reads and individual polls without a separate span for each preview or verification.

```yaml
environment:
  OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: http://alloy:4318/v1/traces
  RENAMARR_TRACE_DETAIL: full
  OTEL_PYTHON_DISABLED_INSTRUMENTATIONS: renamarr_items
```
