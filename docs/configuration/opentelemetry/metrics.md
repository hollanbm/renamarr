# Metrics

Metrics are numbers you can track over time. Use them to see whether scans are getting slower, how often they fail or how many files Renamarr verified. If one scan looks unusual, a [trace](traces.md) can show where it spent its time.

## What the numbers mean

Suppose Sonarr finds eight episode files to rename in one series. The numbers below show what each possible result adds to the totals.

| Scan result                         | Files proposed | Files verified | Series rename result |
| ----------------------------------- | -------------: | -------------: | -------------------- |
| A dry run previews the changes      |              8 |              0 | Preview only         |
| A live run verifies all eight files |              0 |              8 | 1 successful         |
| A live run leaves one file pending  |              0 |              0 | 1 failed             |

Why does one pending file mean **zero verified files**? Renamarr checks the whole series again after the command finishes. It counts the files only when the series passes [verification](../../features/file-renaming.md#how-success-is-measured). A failed series also stops folder renames for that scan.

## Turn on metrics

You need a [collector](collector.md) that can receive and forward metrics. Choose one example and add its settings to the Renamarr service in your Compose file. Replace `alloy` with your collector’s hostname. Keep any existing dry-run setting.

**Metrics only** — use the full metrics URL on its own.

```yaml
environment:
  OTEL_EXPORTER_OTLP_METRICS_ENDPOINT: http://alloy:4318/v1/metrics
```

**Add metrics to logs and traces** — keep the shared URL and enable metrics explicitly.

```yaml
environment:
  OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
  OTEL_METRICS_EXPORTER: otlp
```

> **Choose a non-sensitive instance name.** Each metric includes the service (Sonarr or Radarr) and the name you configured (`renamarr.instance`). Metric labels omit media details, IDs, URLs and error messages unless you put them in that name. Renamarr redacts only the active Arr API key and URL credentials from it.

## Check your first scan

Apply the Compose changes and follow the logs.

```shell
docker compose up -d
docker compose logs -f renamarr
```

Wait for a scan to finish. A [dry run](../../getting-started/installation.md#how-dry-runs-work) works too. Look for `renamarr.scan.count` at the collector. Renamarr sends metrics every 60 seconds by default and once more when it exits.

If you use Grafana with Mimir, open **Explore**, select Mimir and run this query. It finds the scan count with or without the [optional `_total` suffix](https://grafana.com/docs/mimir/latest/configure/configuration-parameters/).

```promql
{__name__=~"renamarr_scan_count(_total)?"}
```

Each completed scan adds one to the matching total. Use **labels** to filter the results. Find your library under `renamarr_instance`, then look at `renamarr_service` for Sonarr or Radarr, `renamarr_dry_run` for previews and `renamarr_outcome` for success or failure.

## Read a chart

- **Counters** keep a running total until Renamarr restarts. If the same 100 movies appear in two scans, `renamarr.media.discovered` increases by 200. A counter with no activity may be absent.
- **Histograms** group timings so you can compare typical and slow runs. Start with `renamarr.scan.duration` for the whole scan. Use `renamarr.phase.duration` to compare steps and `renamarr.command.wait.duration` to check how long Sonarr or Radarr took to finish a command. Timings are in seconds.

If you stop Renamarr while it waits for a command, the scan and its current step count as failed. Renamarr leaves that unfinished wait out of the command timings and status check counts.

See the [metric reference](reference.md#workflow-metrics) for all ten measurements. Trace settings leave metrics unchanged. To stop sending metrics, set `OTEL_METRICS_EXPORTER: none` and recreate the container.
