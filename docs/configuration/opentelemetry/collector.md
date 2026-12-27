# Collector setup

A collector receives data from Renamarr and forwards it to your monitoring tools. If you already have one, ask for its **OTLP over HTTP** address. Renamarr supports `http/protobuf`, usually on port `4318`.

## Choose the right URL

Use the [shared address](index.md#quick-start) to send logs and traces together. Renamarr adds the path for each one. To send only one type of data, use its full URL on its own.

| Send                                       | Compose setting                       | Example URL                    |
| ------------------------------------------ | ------------------------------------- | ------------------------------ |
| Logs and traces                            | `OTEL_EXPORTER_OTLP_ENDPOINT`         | `http://alloy:4318`            |
| Logs only                                  | `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT`    | `http://alloy:4318/v1/logs`    |
| [Traces only](traces.md#turn-on-traces)    | `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`  | `http://alloy:4318/v1/traces`  |
| [Metrics only](metrics.md#turn-on-metrics) | `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` | `http://alloy:4318/v1/metrics` |

To send all three to the shared address, add `OTEL_METRICS_EXPORTER: otlp`. A full URL overrides the shared address for that type of data. Setting its exporter to `none` turns it off even if you supplied a URL.

## Grafana Alloy example

This example assumes Grafana Alloy and Renamarr share a private Docker network. Keep the receiver private because it accepts data without authentication. Replace the service names with yours.

Add this [receiver](https://grafana.com/docs/alloy/latest/reference/components/otelcol/otelcol.receiver.otlp/) to your Alloy configuration. It sends logs to [Loki](https://grafana.com/docs/loki/latest/send-data/otel/), traces to Tempo and metrics to [Mimir](https://grafana.com/docs/mimir/latest/configure/configure-otel-collector/). Enable native OTLP ingestion in Loki and the OTLP HTTP receiver in Tempo. The example uses single-tenant Mimir.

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

Reload Alloy, then [connect Renamarr](index.md#quick-start). After a scan, [find its trace](traces.md#find-a-scan) or [check the scan count](metrics.md#check-your-first-scan) in Grafana.

To [link logs and traces in Grafana](https://grafana.com/docs/grafana/latest/datasources/tempo/configure-tempo-data-source/configure-trace-to-logs/), add a derived field in Loki with the **Label** matcher `^trace_id$` and an internal link to Tempo. In Tempo’s **Trace to logs** settings, select Loki and map `service.name` to `service_name`. If the trace ID is missing from the log body, match it using Loki’s structured metadata.

## Authentication and TLS

Use HTTPS for remote collectors. Supply [URL-encoded headers](https://opentelemetry.io/docs/specs/otel/protocol/exporter/) through your secret manager at runtime. Keep credentials out of URLs and committed files.

This example uses a private certificate authority (CA). For a publicly trusted certificate, omit the certificate setting and the volume mount.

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

For mutual TLS, mount the client certificate and key read-only. Set `OTEL_EXPORTER_OTLP_CLIENT_CERTIFICATE` and `OTEL_EXPORTER_OTLP_CLIENT_KEY` to their paths inside the container. Make sure the container user can read them.

## Identify your deployment

If several deployments share a collector, add labels so you can filter by environment. These labels apply to logs, traces and metrics. Choose non-sensitive values.

```yaml
environment:
  OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
  OTEL_SERVICE_NAME: renamarr
  OTEL_RESOURCE_ATTRIBUTES: service.namespace=media,deployment.environment.name=production
```

`OTEL_SERVICE_NAME` overrides `service.name` in `OTEL_RESOURCE_ATTRIBUTES`. You can also supply `service.version` and `service.instance.id` there. To tell individual libraries apart, look for `renamarr.service` and `renamarr.instance`.

## Troubleshooting

1. **Nothing arrives.** Run `docker compose logs -f renamarr` and look for warnings. Check the hostname and port. In Docker, `localhost` points to the Renamarr container. Make sure `OTEL_SDK_DISABLED` is unset or `false`.
2. **Renamarr won’t start.** Check for an invalid URL, exporter name or protocol. Compare your [environment settings](../specification.md#opentelemetry) with the examples above.
3. **Metrics are missing.** Check that you [enabled metrics](metrics.md#turn-on-metrics) and that the collector forwards them. Wait for a scan to finish and allow up to a minute for the default export interval.
4. **A log has no matching trace.** Check whether it came from a scan and whether [sampling](traces.md#save-fewer-traces) kept that scan. A log can carry an ID even when the trace was skipped.

Scans continue if the collector goes offline. Logs and traces can be lost when queues fill. On shutdown, Renamarr waits up to three seconds each for enabled logs, traces and metrics to finish sending. Unsent data can be lost.
