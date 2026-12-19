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

| Variable                                                                 | Behavior                                                                                                                      |
| ------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------- |
| `OTEL_SDK_DISABLED`                                                      | Set to `true` to disable both signals and local correlation.                                                                  |
| `OTEL_EXPORTER_OTLP_ENDPOINT`                                            | Base HTTP or HTTPS URL. The SDK appends each signal's path.                                                                   |
| `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT`, `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | Complete URLs for the respective signals.                                                                                     |
| `OTEL_LOGS_EXPORTER`, `OTEL_TRACES_EXPORTER`                             | Accept `otlp` or `none`. Selecting `otlp` alone does not enable a default localhost endpoint.                                 |
| `OTEL_EXPORTER_OTLP_PROTOCOL`                                            | Only `http/protobuf` is supported, including signal-specific overrides.                                                       |
| `OTEL_SERVICE_NAME`                                                      | Overrides the resource's `service.name`, which defaults to `renamarr`.                                                        |
| `OTEL_RESOURCE_ATTRIBUTES`                                               | Comma-separated resource key/value pairs shared by logs and traces.                                                           |
| `OTEL_EXPORTER_OTLP_HEADERS`                                             | Request headers supplied at runtime. Use the SDK's URL-encoded header format.                                                 |
| `OTEL_EXPORTER_OTLP_TIMEOUT`, `OTEL_EXPORTER_OTLP_COMPRESSION`           | Export timeout in seconds and compression, such as `gzip`. SDK defaults apply when omitted.                                   |
| `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG`                         | SDK sampling strategy and optional argument. All new root traces are sampled by default.                                      |
| `OTEL_PYTHON_DISABLED_INSTRUMENTATIONS`                                  | Comma-separated [trace details](#controlling-trace-volume) to disable. All details are enabled by default when tracing is on. |
| `LOG_LEVEL`                                                              | Minimum severity for both local and exported logs. Default `INFO`.                                                            |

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

Each immediate or scheduled instance run starts a separate `renamarr.scan` trace. The root span covers adapter creation, the scan, and adapter cleanup. This example shows a scan that renames files and polls for completion twice.

```text
renamarr.scan
├── renamarr.analysis
├── renamarr.discovery
│   └── GET
├── renamarr.file_renames
│   ├── renamarr.item (file_preview)
│   │   └── GET
│   ├── POST
│   ├── renamarr.command.wait
│   │   ├── GET
│   │   └── GET
│   └── renamarr.item (file_verification)
│       └── GET
└── renamarr.folder_renames
```

Inspect `renamarr.outcome` for `success`, `failed`, or `skipped`. A partial failure marks the affected phase and scan as errors. Phases never reached after an early exit are absent.

- Each `renamarr.item` span measures one operation on a single media item. The `renamarr.operation` field identifies `file_preview`, `file_verification`, or `folder_preview`. A successful preview means Renamarr found work to do. Shared batch submissions and waits belong to the phase.
- Each `renamarr.command.wait` span covers the entire wait, including sleep intervals. The `renamarr.command` field identifies `analysis`, `file_rename`, `folder_move`, or `folder_rescan`. The `renamarr.poll_attempts` count includes the initial lookup and any failed lookup. On failure, check `renamarr.failure_reason` for `timeout`, `unsuccessful`, or `lookup_failed`.
- Renamarr automatically instruments urllib3 calls to the active Sonarr or Radarr instance. Client spans show the method, duration, response status when available, and error classification. These requests carry trace context so downstream services can join the trace.

Local logs include the hexadecimal `trace_id` and `span_id` of the innermost active span. OTLP logs carry the corresponding native IDs. The final summary links to the root span. Logs outside a scan have no scan IDs. Unsampled traces can still produce correlated logs even though no trace is stored.

### Controlling trace volume

Large libraries can generate thousands of spans per scan. Use `OTEL_PYTHON_DISABLED_INSTRUMENTATIONS` to omit details from every scan, or use [sampling](#resources-and-sampling) to keep detailed traces for a fraction of scans.

| Identifier         | What it disables                                                   |
| ------------------ | ------------------------------------------------------------------ |
| `renamarr_items`   | Individual item spans                                              |
| `renamarr_polling` | Command wait spans                                                 |
| `urllib3`          | Automatic HTTP client spans and trace header injection by Renamarr |

For example, keep scan, phase, and command wait spans while turning off item and HTTP spans.

```yaml
environment:
  OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
  OTEL_PYTHON_DISABLED_INSTRUMENTATIONS: renamarr_items,urllib3
```

Each setting works independently. If you disable polling spans alone, status requests still appear under the phase. To keep only scan and phase spans, list all three identifiers. These settings do not change scan behavior or log export.

### Exported data

OTLP log bodies contain operational messages. Attributes include the configured instance name, service, phase, and numeric counters such as `renamarr.items_found`, `renamarr.failure_count`, and `renamarr.file_renames.success`. Root spans carry the same run totals. Renamarr does not export media titles, paths, item IDs, batch descriptions, raw exception details, or tracebacks. Local logs can contain those troubleshooting details.

Renamarr excludes HTTP URLs, addresses, headers, bodies, and exception messages from exported client spans. It leaves any existing external urllib3 instrumentation in place. If you run a separate instrumentation agent, review that agent's capture and export settings independently.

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
