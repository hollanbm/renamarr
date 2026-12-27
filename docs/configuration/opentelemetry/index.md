# OpenTelemetry

OpenTelemetry lets Renamarr send information about your scans to monitoring tools. **It’s off by default.** If you just want to see what Renamarr did on the last run, [read the local logs](../logging/index.md#read-a-scan-summary).

| What do you want to know?                       | Where to look                                                                                                         |
| ----------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Are scans getting slower or failing more often? | <span id="workflow-metrics">[Metrics](metrics.md)</span> show counts and timings across many scans.                   |
| Why did one scan take so long?                  | <span id="choosing-trace-settings">[Traces](traces.md)</span> show the steps in a single scan and how long each took. |
| Why did a rename fail?                          | [Local logs](../logging/index.md) show individual messages and error details.                                         |

For example, a chart might show that a scan took 30 seconds when it usually takes five. Open [that scan’s trace](traces.md#read-a-slow-scan) to see how much time Renamarr spent waiting for Sonarr. If the command failed, check the log for the reason.

## Quick start

You need a **collector**, a service that forwards data from Renamarr to your monitoring tools. See [collector setup](collector.md) for help choosing the right URL or follow the <span id="grafana-alloy-example">[Grafana Alloy example](collector.md#grafana-alloy-example)</span>.

To send **logs and traces** together, add the collector URL to the Renamarr service in your Compose file. Replace `alloy` with your collector’s hostname. Keep your existing settings, including `RENAMARR_DRY_RUN` if you’re previewing changes.

```yaml
environment:
  OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
```

> **Before you start**, review <span id="exported-data">[what Renamarr sends](trace-exclusions.md#exported-data)</span>. Traces can include media titles, paths, IDs and server names. You can <span id="excluding-trace-data">[hide those details](trace-exclusions.md#hide-media-and-server-details)</span>.

Apply the change and follow the first scan.

```shell
docker compose up -d
docker compose logs -f renamarr
```

Look for the scan summary, then <span id="traces-and-logs">[find the same scan in your trace viewer](traces.md#find-a-scan)</span>. Metrics stay off until you [turn them on](metrics.md#turn-on-metrics). Once enabled, <span id="verify-delivery">[check the scan count](metrics.md#check-your-first-scan)</span>.

## Configuration

- **Logs only.** Use `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT: http://alloy:4318/v1/logs` on its own. Renamarr still writes local logs.
- **Already collecting container logs?** Follow the [traces-only setup](traces.md#turn-on-traces) to avoid sending duplicate logs.
- **Too many traces?** <span id="controlling-trace-volume">[Choose how much detail to keep](traces.md#choose-trace-detail)</span> or <span id="resources-and-sampling">[save a sample of scans](traces.md#save-fewer-traces)</span>.
- **Using a remote collector?** See <span id="authentication-and-tls">[collector setup and authentication](collector.md#authentication-and-tls)</span>.

See [all environment settings](../specification.md#opentelemetry) for defaults and the [telemetry reference](reference.md) for the exact names of measurements and fields.

## Troubleshooting

If nothing arrives, [check the collector connection](collector.md#troubleshooting). Set `OTEL_SDK_DISABLED: "true"` to turn off all exports and trace IDs in local logs. Scans and local logging continue.
