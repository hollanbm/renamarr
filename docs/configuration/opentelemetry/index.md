# OpenTelemetry

Renamarr can send logs, traces and metrics to an OTLP HTTP/protobuf collector. **Export is off by default.** No collector or configuration changes are required for [local logging](../logging/index.md).

## Quick start

Add the collector's base URL to the Renamarr service in Docker Compose. This example assumes the collector is reachable as `alloy` on the same private Docker network.

```yaml
services:
  renamarr:
    container_name: renamarr
    environment:
      OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
```

Recreate the container with `docker compose up -d`. The next instance run sends logs to `/v1/logs` and traces to `/v1/traces`. [Metrics](#workflow-metrics) stay off until you enable them. Traces can include titles, paths, IDs, and hostnames. Review [trace exclusions](trace-exclusions.md) before sending data to a shared collector. Renamarr still writes to stdout and any enabled instance files. Neither local log format affects OTLP.

If you already collect container logs, avoid sending the same logs to the same backend twice. You can keep collecting stdout and enable **traces only**.

```yaml
environment:
  OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
  OTEL_LOGS_EXPORTER: none
```

For **logs only**, set `OTEL_TRACES_EXPORTER: none` instead, or provide just the full log endpoint.

```yaml
environment:
  OTEL_EXPORTER_OTLP_LOGS_ENDPOINT: http://alloy:4318/v1/logs
```

## Workflow metrics

To send **logs, traces and metrics** to the same collector, enable the metrics exporter alongside the shared endpoint. Make sure the collector [routes metrics to a backend](#grafana-alloy-example).

```yaml
environment:
  OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
  OTEL_METRICS_EXPORTER: otlp
```

For **metrics only**, use the full metrics URL and omit the shared, log and trace endpoints.

```yaml
environment:
  OTEL_EXPORTER_OTLP_METRICS_ENDPOINT: http://alloy:4318/v1/metrics
```

Set `OTEL_METRICS_EXPORTER: none` to turn metrics off even with a metrics endpoint configured. Trace sampling, trace exclusions and disabled tracing features leave metrics unchanged. Every metric includes the Arr service and the configured instance name (`renamarr.instance`). Metric labels omit media details, IDs, URLs and error messages unless you include them in the instance name. Choose a non-sensitive name because Renamarr redacts only the active Arr API key and URL credentials.

Use the [workflow metric reference](reference.md#workflow-metrics) to distinguish proposals from completed work. For example, a dry run can propose eight files for one series. A live run counts one successful series and eight verified files only if the follow-up preview finds no pending changes.

If you stop Renamarr during a command wait, the interrupted phase and scan count as failed. The unfinished wait contributes no duration or polls because its result is unknown.

### Verify delivery

Run `docker compose up -d` and follow `docker compose logs -f renamarr` until an enabled instance finishes a scan. A dry run works too. Renamarr exports metrics every 60 seconds by default and flushes on exit. Look for `renamarr.scan.count` at the collector.

In Grafana Explore, select the Mimir data source and run this PromQL query. It matches the scan counter with or without the [optional `_total` suffix](https://grafana.com/docs/mimir/latest/configure/configuration-parameters/).

```promql
{__name__=~"renamarr_scan_count(_total)?"}
```

Check the `renamarr_service`, `renamarr_instance`, `renamarr_dry_run` and `renamarr_outcome` labels. Each scan adds one to the matching series. Counters accumulate across scheduled runs and reset when Renamarr restarts.

## Choosing trace settings

A trace follows one scan. Each span measures an operation within that scan, and its fields describe the operation. You can combine all three settings.

| Goal                                                            | Setting                                 | Guide                                   |
| --------------------------------------------------------------- | --------------------------------------- | --------------------------------------- |
| Choose between a compact trace and every instrumented request   | `RENAMARR_TRACE_DETAIL`                 | [Trace detail](trace-detail.md)         |
| Turn off item spans, command wait spans or HTTP instrumentation | `OTEL_PYTHON_DISABLED_INSTRUMENTATIONS` | [Instrumentation](instrumentation.md)   |
| Hide fields such as titles or paths while keeping timings       | `RENAMARR_TRACE_EXCLUDE`                | [Trace exclusions](trace-exclusions.md) |

See the [telemetry reference](reference.md) for span names, log attributes, field types and allowed values.

## Configuration

A shared endpoint enables logs and traces by default. A signal-specific endpoint overrides the shared URL for that signal and must include the full path. Without a shared endpoint, only signals with their own endpoint are eligible. Setting an exporter to `none` takes precedence over either URL.

| Variable                                                                 | Behavior                                                                                                           |
| ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------ |
| `OTEL_SDK_DISABLED`                                                      | Set to `true` to disable all signals and local correlation.                                                        |
| `OTEL_EXPORTER_OTLP_ENDPOINT`                                            | Base HTTP or HTTPS URL. The SDK appends each signal's path.                                                        |
| `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT`, `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | Complete URLs for the respective signals.                                                                          |
| `OTEL_LOGS_EXPORTER`, `OTEL_TRACES_EXPORTER`                             | Accept `otlp` or `none`. Selecting `otlp` alone does not enable a default localhost endpoint.                      |
| `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT`                                    | Full metrics URL. Enables metrics unless explicitly disabled.                                                      |
| `OTEL_METRICS_EXPORTER`                                                  | Use `otlp` with a shared endpoint or `none` to disable metrics. An endpoint is required.                           |
| `OTEL_METRIC_EXPORT_INTERVAL`                                            | Time between metric exports in milliseconds. Default `60000`.                                                      |
| `OTEL_EXPORTER_OTLP_PROTOCOL`                                            | Only `http/protobuf` is supported, including signal-specific overrides.                                            |
| `OTEL_SERVICE_NAME`                                                      | Overrides the resource's `service.name`, which defaults to `renamarr`.                                             |
| `OTEL_RESOURCE_ATTRIBUTES`                                               | Comma-separated resource key/value pairs shared by all signals.                                                    |
| `OTEL_EXPORTER_OTLP_HEADERS`                                             | Request headers supplied at runtime. Use the SDK's URL-encoded header format.                                      |
| `OTEL_EXPORTER_OTLP_TIMEOUT`, `OTEL_EXPORTER_OTLP_COMPRESSION`           | Export timeout in seconds and compression, such as `gzip`. SDK defaults apply when omitted.                        |
| `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG`                         | SDK sampling strategy and optional argument. All new root traces are sampled by default.                           |
| `RENAMARR_TRACE_DETAIL`                                                  | Use `compact` (default) or `full` for [detailed troubleshooting](trace-detail.md).                                 |
| `RENAMARR_TRACE_EXCLUDE`                                                 | Comma-separated [trace field categories](trace-exclusions.md#field-categories) to omit. Empty by default.          |
| `OTEL_PYTHON_DISABLED_INSTRUMENTATIONS`                                  | Comma-separated [instrumentation identifiers](instrumentation.md#supported-identifiers) to disable in either mode. |
| `LOG_LEVEL`                                                              | Minimum severity for both local and exported logs. Default `INFO`.                                                 |

Use `OTEL_EXPORTER_OTLP_LOGS_*`, `OTEL_EXPORTER_OTLP_TRACES_*` or `OTEL_EXPORTER_OTLP_METRICS_*` for signal-specific transport settings. See the [OTLP exporter specification](https://opentelemetry.io/docs/specs/otel/protocol/exporter/) and [SDK environment variables](https://opentelemetry.io/docs/specs/otel/configuration/sdk-environment-variables/).

### Resources and sampling

This example identifies a deployment and samples about one in ten root traces.

```yaml
environment:
  OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
  OTEL_SERVICE_NAME: renamarr
  OTEL_RESOURCE_ATTRIBUTES: service.namespace=media,deployment.environment.name=production
  OTEL_TRACES_SAMPLER: parentbased_traceidratio
  OTEL_TRACES_SAMPLER_ARG: "0.1"
```

All signals share the same SDK resource and service instance identity. Set `service.version` or `service.instance.id` in `OTEL_RESOURCE_ATTRIBUTES` if you supply these at deployment time. `OTEL_SERVICE_NAME` takes precedence over a resource attribute of the same meaning. Individual Sonarr and Radarr jobs carry `renamarr.service` and `renamarr.instance` on their logs, root spans and metrics by default.

### Authentication and TLS

Use HTTPS for remote collectors. Inject headers from your deployment's secret manager. Keep credentials out of URLs and committed Compose files. This example passes through a variable already supplied to Compose and mounts a private CA certificate.

```yaml
services:
  renamarr:
    container_name: renamarr
    environment:
      OTEL_EXPORTER_OTLP_ENDPOINT: https://collector.example.org
      OTEL_EXPORTER_OTLP_HEADERS: ${OTEL_EXPORTER_OTLP_HEADERS:?Supply OTLP headers}
      OTEL_EXPORTER_OTLP_CERTIFICATE: /certs/ca.pem
    volumes:
      - ./certs/ca.pem:/certs/ca.pem:ro
```

Omit the CA mount and certificate setting for a publicly trusted certificate. For mutual TLS, mount the client certificate and key read-only and point `OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE` and `OTEL_EXPORTER_OTLP_CLIENT_KEY` at their container paths. The container user needs read access.

## Traces and logs

Each immediate or scheduled instance run starts a separate `renamarr.scan` trace. The root span covers adapter creation, the scan, and adapter cleanup. Inspect `renamarr.outcome` and the phase counters to find failed or skipped work. Partial failures mark the phase and scan as errors. Phases never reached after an early exit are absent.

Local logs include the hexadecimal `trace_id` and `span_id` of the innermost active span. OTLP logs carry the corresponding native IDs. Item logs in compact mode link to the phase. The final summary links to the root span. Logs outside a scan have no scan IDs. Unsampled traces can still produce correlated logs even though no trace is stored.

### Controlling trace volume

Compare [compact and full traces](trace-detail.md) to see which requests appear in each mode. You can [disable individual features](instrumentation.md) in either mode or use [sampling](#resources-and-sampling) to keep a fraction of scans.

### Excluding trace data

Use [trace exclusions](trace-exclusions.md) to hide fields across all retained spans. Even a compact trace can include titles and paths on slow or failed requests.

### Exported data

Review [which fields Renamarr exports](trace-exclusions.md#exported-data) before sharing traces. Trace exclusions leave logs, metrics and resource attributes unchanged.

## Grafana Alloy example

On a private network, configure [Alloy's OTLP receiver](https://grafana.com/docs/alloy/latest/reference/components/otelcol/otelcol.receiver.otlp/) to forward logs to Loki, traces to Tempo and metrics to [Mimir's OTLP endpoint](https://grafana.com/docs/mimir/latest/configure/configure-otel-collector/). This example assumes single-tenant Mimir. Replace the example service names with your own. Enable [native OTLP ingestion in Loki](https://grafana.com/docs/loki/latest/send-data/otel/) and Tempo's OTLP HTTP receiver.

```alloy
otelcol.receiver.otlp "renamarr" {
	http {
		endpoint = "0.0.0.0:4318"
	}

	output {
		logs    = [otelcol.exporter.otlphttp.loki.input]
		traces  = [otelcol.exporter.otlphttp.tempo.input]
		metrics = [otelcol.exporter.otlphttp.mimir.input]
	}
}

otelcol.exporter.otlphttp "loki" {
	client {
		endpoint = "http://loki:3100/otlp"
	}
}

otelcol.exporter.otlphttp "tempo" {
	client {
		endpoint = "http://tempo:4318"
	}
}

otelcol.exporter.otlphttp "mimir" {
	client {
		endpoint = "http://mimir:8080/otlp"
	}
}
```

Keep this unauthenticated receiver on a private network. In Grafana, configure a Loki derived field with the Label matcher `^trace_id$` and an internal link to Tempo. For the return link, select Loki in Tempo's **Trace to logs** settings and map `service.name` to `service_name`. Match the trace ID using Loki structured metadata when it is absent from the log body. See [Grafana's correlation guide](https://grafana.com/docs/grafana/latest/datasources/tempo/configure-tempo-data-source/configure-trace-to-logs/).

## Troubleshooting

- Check the container's stderr for SDK warnings. Verify the receiver accepts HTTP/protobuf, typically on port 4318. Inside Docker, `localhost` refers to the Renamarr container.
- Check signal-specific URLs, exporter opt-outs, and `OTEL_SDK_DISABLED`. Invalid endpoints, exporter names, or protocols can prevent startup.
- If metrics are missing, [verify delivery](#verify-delivery) after the first scan. Check that the receiver forwards metrics and that the query matches your backend's metric names.
- If logs arrive without matching traces, check sampling and whether the event occurred during a scan.
- Scans continue during collector outages. Logs and traces can be lost when SDK queues fill. On exit, Renamarr allows up to three seconds per active provider to flush and shut down. Unsent telemetry can be lost.
