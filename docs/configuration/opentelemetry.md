# OpenTelemetry

Renamarr can send logs and traces to an OTLP HTTP/protobuf collector. **Export is off by default.** No collector or configuration changes are required for [local logging](logging.md).

## Quick start

Add the collector's base URL to the Renamarr service in Docker Compose. This example assumes the collector is reachable as `alloy` on the same private Docker network.

```yaml
services:
  renamarr:
    environment:
      OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
```

Recreate the container with `docker compose up -d`. The next instance run sends logs to `/v1/logs` and traces to `/v1/traces`. Renamarr still writes to stdout and any enabled instance files. Neither local log format affects OTLP.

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

## Configuration

A shared endpoint enables both signals. A signal-specific endpoint overrides the shared URL for that signal and must include the full path. Without a shared endpoint, only signals with their own endpoint are eligible. Setting an exporter to `none` takes precedence over either URL.

| Variable                                                                 | Behavior                                                                                            |
| ------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------- |
| `OTEL_SDK_DISABLED`                                                      | Set to `true` to disable both signals and local correlation.                                        |
| `OTEL_EXPORTER_OTLP_ENDPOINT`                                            | Base HTTP or HTTPS URL. The SDK appends each signal's path.                                         |
| `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT`, `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | Complete URLs for the respective signals.                                                           |
| `OTEL_LOGS_EXPORTER`, `OTEL_TRACES_EXPORTER`                             | Accept `otlp` or `none`. Selecting `otlp` alone does not enable a default localhost endpoint.       |
| `OTEL_EXPORTER_OTLP_PROTOCOL`                                            | Only `http/protobuf` is supported, including signal-specific overrides.                             |
| `OTEL_SERVICE_NAME`                                                      | Overrides the resource's `service.name`, which defaults to `renamarr`.                              |
| `OTEL_RESOURCE_ATTRIBUTES`                                               | Comma-separated resource key/value pairs shared by logs and traces.                                 |
| `OTEL_EXPORTER_OTLP_HEADERS`                                             | Request headers supplied at runtime. Use the SDK's URL-encoded header format.                       |
| `OTEL_EXPORTER_OTLP_TIMEOUT`, `OTEL_EXPORTER_OTLP_COMPRESSION`           | Export timeout in seconds and compression, such as `gzip`. SDK defaults apply when omitted.         |
| `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG`                         | SDK sampling strategy and optional argument. All new root traces are sampled by default.            |
| `RENAMARR_TRACE_DETAIL`                                                  | Use `compact` (default) or `full` for [detailed troubleshooting](#controlling-trace-volume).        |
| `OTEL_PYTHON_DISABLED_INSTRUMENTATIONS`                                  | Comma-separated [instrumentation identifiers](#controlling-trace-volume) to disable in either mode. |
| `LOG_LEVEL`                                                              | Minimum severity for both local and exported logs. Default `INFO`.                                  |

Use `OTEL_EXPORTER_OTLP_LOGS_*` or `OTEL_EXPORTER_OTLP_TRACES_*` for signal-specific transport settings. See the [OTLP exporter specification](https://opentelemetry.io/docs/specs/otel/protocol/exporter/) and [SDK environment variables](https://opentelemetry.io/docs/specs/otel/configuration/sdk-environment-variables/).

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

Both signals share the same SDK resource and service instance identity. Set `service.version` or `service.instance.id` in `OTEL_RESOURCE_ATTRIBUTES` if you supply these at deployment time. `OTEL_SERVICE_NAME` takes precedence over a resource attribute of the same meaning. Individual Sonarr and Radarr jobs carry `renamarr.service` and `renamarr.instance` on their logs and root spans.

### Authentication and TLS

Use HTTPS for remote collectors. Inject headers from your deployment's secret manager. Keep credentials out of URLs and committed Compose files. This example passes through a variable already supplied to Compose and mounts a private CA certificate.

```yaml
services:
  renamarr:
    environment:
      OTEL_EXPORTER_OTLP_ENDPOINT: https://collector.example.org
      OTEL_EXPORTER_OTLP_HEADERS: ${OTEL_EXPORTER_OTLP_HEADERS:?Supply OTLP headers}
      OTEL_EXPORTER_OTLP_CERTIFICATE: /certs/ca.pem
    volumes:
      - ./certs/ca.pem:/certs/ca.pem:ro
```

Omit the CA mount and certificate setting for a publicly trusted certificate. For mutual TLS, mount the client certificate and key read-only and point `OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE` and `OTEL_EXPORTER_OTLP_CLIENT_KEY` at their container paths. The container user needs read access.

## Traces and logs

Each immediate or scheduled instance run starts a separate `renamarr.scan` trace. The root span covers adapter creation, the scan, and adapter cleanup. By default, Renamarr exports a **compact trace**. This example shows a slow preview followed by a file rename and a command wait.

```text
renamarr.scan
├── renamarr.analysis
├── renamarr.discovery
├── renamarr.file_renames
│   ├── GET /api/v3/rename
│   ├── POST /api/v3/command
│   └── renamarr.command.wait
└── renamarr.folder_renames
```

Inspect `renamarr.outcome` and the phase counters to find failed or skipped work. Partial failures mark the phase and scan as errors. Phases never reached after an early exit are absent.

- **HTTP summaries** include all instrumented requests in a phase, including polls and fast reads. Inspect `renamarr.http.requests`, `renamarr.http.failed`, and `renamarr.http.slow` for counts. The fields `renamarr.http.total_ms` and `renamarr.http.max_ms` show cumulative request time and the longest request.
- **HTTP spans** in compact mode show writes, failed requests, and calls taking at least 500 ms. Use `renamarr.service`, `renamarr.instance`, `renamarr.operation`, and `url.template` to identify a call. For example, `GET /api/v3/command/{id}` has the operation `command_status`. Errors include the HTTP status code or `transport_error` when no response was received.
- **Command waits** include the initial lookup, subsequent polls, and sleep intervals. Each `renamarr.command.wait` records `renamarr.command` and `renamarr.poll_attempts`, including failed lookups. Check `renamarr.failure_reason` for `timeout`, `unsuccessful`, or `lookup_failed`.

Local logs include the hexadecimal `trace_id` and `span_id` of the innermost active span. OTLP logs carry the corresponding native IDs. Item logs in compact mode link to the phase. The final summary links to the root span. Logs outside a scan have no scan IDs. Unsampled traces can still produce correlated logs even though no trace is stored.

### Controlling trace volume

For troubleshooting, set `RENAMARR_TRACE_DETAIL` to `full` to include every instrumented Arr request and individual item spans. This can generate thousands of spans per scan. Return to `compact` by removing the setting or use [sampling](#resources-and-sampling) to keep a fraction of scans.

```yaml
environment:
  OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
  RENAMARR_TRACE_DETAIL: full
```

In full mode, each `renamarr.item` span measures a `file_preview`, `file_verification`, or `folder_preview` operation. A successful preview means Renamarr found work to do. Shared batch submissions and waits belong to the phase.

Use `OTEL_PYTHON_DISABLED_INSTRUMENTATIONS` to disable individual features. These opt-outs take precedence over the selected detail level.

| Identifier         | What it disables                                                   |
| ------------------ | ------------------------------------------------------------------ |
| `renamarr_items`   | Individual item spans in full mode                                 |
| `renamarr_polling` | Command wait spans                                                 |
| `urllib3`          | HTTP spans, HTTP summaries, and trace header injection by Renamarr |

For example, set `OTEL_PYTHON_DISABLED_INSTRUMENTATIONS=renamarr_polling,urllib3` in compact mode to keep only scan and phase spans. If you previously disabled polling to reduce volume, remove `renamarr_polling` to restore one span per command wait.

Renamarr automatically instruments urllib3 calls to the active Sonarr or Radarr instance. Requests carry trace context even when compact mode omits the client span. Use full mode to follow every request across downstream services.

### Exported data

**Traces can include media titles and paths.** During file previews, file verification, and folder previews, Renamarr attaches `renamarr.media.title` and `renamarr.media.path` to item spans and their HTTP requests. The path is the current movie or series folder reported by Radarr or Sonarr. You can search these attributes without matching a span name.

Compact traces include these fields on slow or failed requests for a single item. In full mode, disabling `renamarr_items` still leaves the fields on the corresponding HTTP spans. To omit media details from traces, disable both `renamarr_items` and `urllib3`. Scan summaries, phase summaries, and shared commands omit media details in either mode.

OTLP logs omit media titles and paths. They include operational messages, the configured instance name, service, phase, and numeric counters such as `renamarr.items_found`, `renamarr.failure_count`, and `renamarr.file_renames.success`. Root spans carry the same run totals. Renamarr excludes item IDs, batch descriptions, raw exception details, and tracebacks from both signals. Local logs can contain those troubleshooting details.

Item and HTTP spans include the configured Sonarr or Radarr host in `server.address`. For example, `https://arr.example.org:8989/sonarr` produces `arr.example.org`. If you configure an IP address, that address appears in the field. Renamarr keeps the host out of OTLP logs and span names.

Renamarr excludes raw HTTP URLs, ports, credentials, headers, bodies, and exception messages from exported client spans. It leaves any existing external urllib3 instrumentation in place. If you run a separate instrumentation agent, review that agent's capture and export settings independently.

Choose non-sensitive instance names and resource attributes. The SDK sends configured resource attributes to the collector. OTLP headers authenticate requests and are not log attributes.

## Grafana Alloy example

On a private network, configure [Alloy's OTLP receiver](https://grafana.com/docs/alloy/latest/reference/components/otelcol/otelcol.receiver.otlp/) to forward logs to Loki and traces to Tempo. Replace the example service names with your own. Enable [native OTLP ingestion in Loki](https://grafana.com/docs/loki/latest/send-data/otel/) and Tempo's OTLP HTTP receiver.

```alloy
otelcol.receiver.otlp "renamarr" {
  http {
    endpoint = "0.0.0.0:4318"
  }

  output {
    logs   = [otelcol.exporter.otlphttp.loki.input]
    traces = [otelcol.exporter.otlphttp.tempo.input]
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
```

Keep this unauthenticated receiver on a private network. In Grafana, configure a Loki derived field with the Label matcher `^trace_id$` and an internal link to Tempo. For the return link, select Loki in Tempo's **Trace to logs** settings and map `service.name` to `service_name`. Match the trace ID using Loki structured metadata when it is absent from the log body. See [Grafana's correlation guide](https://grafana.com/docs/grafana/latest/datasources/tempo/configure-tempo-data-source/configure-trace-to-logs/).

## Troubleshooting

- Check the container's stderr for SDK warnings. Verify the receiver accepts HTTP/protobuf, typically on port 4318. Inside Docker, `localhost` refers to the Renamarr container.
- Check signal-specific URLs, exporter opt-outs, and `OTEL_SDK_DISABLED`. Invalid endpoints, exporter names, or protocols can prevent startup.
- If logs arrive without matching traces, check sampling and whether the event occurred during a scan.
- Export uses bounded, asynchronous SDK queues. Scans continue during collector outages. Records can be lost when queues fill or the process terminates. On exit, Renamarr allows up to three seconds per active provider to flush and shut down.
