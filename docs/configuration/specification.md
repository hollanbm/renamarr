# Full specification

Use this page to look up defaults or [validate your configuration in an editor](#editor-validation). For a working setup with jobs enabled, start with the [installation guide](../getting-started/installation.md).

## Annotated config.yml

Sonarr and Radarr share the same [instance settings](instances.md). The Sonarr block spells out every current job setting. The Radarr block gets the same defaults by omitting `renamarr`. **Both jobs are disabled.**

Use one [API key source](api-keys/index.md) per instance. This file expects a `SONARR_API_KEY` environment variable and a mounted Radarr key file. Renamarr reads both at startup, even for disabled jobs. Remove any unused instances.

```yaml
--8<-- "config.full.yml.example"
```

To [preview a library](../getting-started/installation.md#how-dry-runs-work), set `renamarr.enabled: true` on its instance and set `RENAMARR_DRY_RUN: "true"` in the Compose service's environment.

## Editor validation

The examples include this comment on the first line. Add it to an existing `config.yml` to enable completion and validation in editors that use the YAML language server.

```yaml
# yaml-language-server: $schema=https://raw.githubusercontent.com/hollanbm/renamarr/main/docs/config.schema.json
```

The URL follows `main` and may include unreleased settings. For offline use or to match a release, save [config.schema.json](../config.schema.json) from the matching documentation beside `config.yml` and replace the URL with `./config.schema.json`. Only your editor needs the schema.

The schema flags misspelled keys, wrong types and conflicting key sources. It expects strings for names, URLs and keys, and flags unknown options even where Renamarr would ignore them. Renamarr also checks the following at startup.

- A [schedule](scheduling.md) can span at most 30 days across all units. Recurring jobs need a positive total.
- The [polling interval](command-polling.md) cannot exceed the timeout.
- Referenced variables must exist and key files must be readable. Each resolved key must contain one nonblank line.

## Environment variables

Set these in the process environment or under `services.renamarr.environment` in Compose. They apply to all instances. Names used for [API key references](api-keys/environment-variables.md) are yours to choose.

| Variable           | Default               | Meaning                                                                                                  |
| ------------------ | --------------------- | -------------------------------------------------------------------------------------------------------- |
| `CONFIG_DIR`       | `/`                   | Base directory containing `config/config.yml`.                                                           |
| `RENAMARR_DRY_RUN` | `false`               | Preview changes with `true`. Accepts only `true` or `false`, ignoring case. Empty values stop startup.   |
| `LOG_LEVEL`        | `INFO`                | Minimum severity for local and exported logs. Choose `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`.  |
| `LOG_FORMAT`       | `plaintext`           | [Output format](logging/output-formats.md) for stdout and files. Choose `plaintext`, `json` or `logfmt`. |
| `LOG_FILE_FORMAT`  | Inherits `LOG_FORMAT` | Override the format for enabled log files.                                                               |
| `LOG_DIR`          | `/logs`               | Root directory for [per-instance logs](logging/file-logging.md).                                         |
| `LOG_BACKUP_COUNT` | `7`                   | Positive number of rotated files to keep per instance.                                                   |
| `TZ`               | `UTC`                 | Time zone for timestamps and midnight rotation.                                                          |

### OpenTelemetry

Renamarr sends nothing to a collector by default. A [shared URL](opentelemetry/index.md#quick-start) enables logs and [traces](opentelemetry/traces.md). [Turn on metrics](opentelemetry/metrics.md#turn-on-metrics) separately. Review [what Renamarr sends](opentelemetry/trace-exclusions.md#exported-data) before connecting a collector.

| Variable                                                                 | Default                        | Meaning                                                                                                           |
| ------------------------------------------------------------------------ | ------------------------------ | ----------------------------------------------------------------------------------------------------------------- |
| `OTEL_SDK_DISABLED`                                                      | `false`                        | Set to `true` to disable all signals and local correlation.                                                       |
| `OTEL_EXPORTER_OTLP_ENDPOINT`                                            | Unset                          | Shared collector base URL.                                                                                        |
| `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT`, `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | Derived from shared URL if set | Full URL for one signal, including its path.                                                                      |
| `OTEL_LOGS_EXPORTER`, `OTEL_TRACES_EXPORTER`                             | `otlp`                         | Set either to `none` to disable that signal.                                                                      |
| `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT`                                    | Unset                          | Full metrics URL. Enables metrics unless explicitly disabled.                                                     |
| `OTEL_METRICS_EXPORTER`                                                  | Off unless metrics URL is set  | Set to `otlp` to use the shared URL or `none` to disable metrics even with a metrics URL.                         |
| `OTEL_METRIC_EXPORT_INTERVAL`                                            | `60000`                        | Time between metric exports in milliseconds.                                                                      |
| `OTEL_EXPORTER_OTLP_PROTOCOL`                                            | `http/protobuf`                | Only supported protocol.                                                                                          |
| `OTEL_EXPORTER_OTLP_LOGS_PROTOCOL`, `OTEL_EXPORTER_OTLP_TRACES_PROTOCOL` | Inherit shared protocol        | Override the protocol for one signal. Only `http/protobuf` is supported.                                          |
| `OTEL_EXPORTER_OTLP_METRICS_PROTOCOL`                                    | Inherits shared protocol       | Override the metrics protocol. Only `http/protobuf` is supported.                                                 |
| `OTEL_SERVICE_NAME`                                                      | `renamarr`                     | Override the service name supplied by resource attributes.                                                        |
| `OTEL_RESOURCE_ATTRIBUTES`                                               | Unset                          | Comma-separated resource attributes shared by all signals.                                                        |
| `OTEL_EXPORTER_OTLP_HEADERS`                                             | Unset                          | URL-encoded request headers. Supply sensitive values at runtime.                                                  |
| `OTEL_EXPORTER_OTLP_TIMEOUT`, `OTEL_EXPORTER_OTLP_COMPRESSION`           | 10 seconds, no compression     | Export timeout in seconds and compression method.                                                                 |
| `OTEL_EXPORTER_OTLP_CERTIFICATE`                                         | Unset                          | Path to the collector's CA certificate.                                                                           |
| `OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE`, `OTEL_EXPORTER_OTLP_CLIENT_KEY` | Unset                          | Paths to the client certificate and key for mutual TLS.                                                           |
| `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG`                         | Sample all root traces         | Sampling strategy and its optional argument.                                                                      |
| `RENAMARR_TRACE_DETAIL`                                                  | `compact`                      | Choose `compact` or `full` [trace detail](opentelemetry/trace-detail.md).                                         |
| `RENAMARR_TRACE_EXCLUDE`                                                 | Empty                          | Comma-separated [field categories](opentelemetry/trace-exclusions.md#field-categories) to omit from traces.       |
| `OTEL_PYTHON_DISABLED_INSTRUMENTATIONS`                                  | Empty                          | Comma-separated [instrumentation identifiers](opentelemetry/instrumentation.md#supported-identifiers) to disable. |

Use `OTEL_EXPORTER_OTLP_LOGS_*`, `OTEL_EXPORTER_OTLP_TRACES_*` or `OTEL_EXPORTER_OTLP_METRICS_*` to override a shared setting for logs, traces or metrics. See [collector setup](opentelemetry/collector.md) for authentication and service names. To keep only a fraction of scans, [configure trace sampling](opentelemetry/traces.md#save-fewer-traces).
