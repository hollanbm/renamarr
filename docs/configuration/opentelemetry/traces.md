# Traces

A trace shows what happened during a single scan, step by step. Each Sonarr or Radarr library gets its own timeline. A timed step is called a **span**. Expand it in your trace viewer to see what happened inside it.

## Read a slow scan

Suppose a Sonarr scan took 30 seconds. Your trace viewer might show this simplified timeline.

```text
renamarr.scan                      30 s
├── renamarr.analysis              skipped
├── renamarr.discovery              2 s
├── renamarr.file_renames          28 s
│   └── renamarr.command.wait      24 s
└── renamarr.folder_renames        skipped
```

Renamarr spent **24 of the 30 seconds waiting for Sonarr**. Those 24 seconds are already included in the 28 seconds for file renames. Open `renamarr.command.wait` to see the command and how many times Renamarr [checked its status](../command-polling.md).

Check `renamarr.outcome` to see how each phase ended. A dry run can show `planned` for file renames and `success` for the whole scan. A skipped phase still appears. If the library is empty, the scan fails during discovery and the later phases never appear.

## Turn on traces

If you already use the [shared collector URL](index.md#quick-start), tracing is on unless you disabled it.

For traces alone, use the full trace URL in place of the shared URL. Add these settings to the Renamarr service in your Compose file. Replace `alloy` with your [collector’s hostname](collector.md) and keep your existing dry-run setting.

```yaml
environment:
  OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: http://alloy:4318/v1/traces
  RENAMARR_TRACE_EXCLUDE: titles,paths,ids,host,instance,errors
```

**By default, traces can include titles, paths, IDs and hostnames**, even on a dry run. The `RENAMARR_TRACE_EXCLUDE` setting above [hides those fields](trace-exclusions.md#field-categories) and keeps the timings. It affects only traces.

## Find a scan

Apply the Compose changes and follow the logs.

```shell
docker compose up -d
docker compose logs -f renamarr
```

1. Find the scan summary. At the default log level (`INFO`), look for `Dry run complete`, `Finished Renamarr successfully` or `Finished Renamarr with failures`.
2. Copy its `trace_id` and search for that ID in your trace viewer. You can also search for the service `renamarr` and the operation `renamarr.scan`.
3. Open the slowest or failed step. Use the [local logs](../logging/index.md#read-a-scan-summary) for the detailed error.

Each message during a scan carries the same `trace_id`. Its `span_id` points to the step that produced it. The summary points to the whole scan. Messages outside a scan have no scan ID.

## Choose trace detail

Start with **compact** mode, the default. It shows the main steps, command waits, writes, failed requests and requests that take at least half a second. Fast reads still count in each step’s summary.

For a closer look at one movie or series, set `RENAMARR_TRACE_DETAIL: full`. Large libraries can produce thousands of spans. Remove the setting when you’re done. [Compare both modes](trace-detail.md) or [turn off individual tracing features](instrumentation.md).

## Save fewer traces

Renamarr normally sends a trace for every scan. To send about one in ten, add these settings alongside your collector URL.

```yaml
environment:
  OTEL_TRACES_SAMPLER: parentbased_traceidratio
  OTEL_TRACES_SAMPLER_ARG: "0.1"
```

This is called **sampling**. Renamarr chooses at the start of each scan, so it can skip a trace even when the scan later fails. The logs can still contain its ID. If you’ve enabled [metrics](metrics.md), they continue to count every scan.

Set `OTEL_TRACES_EXPORTER: none` to turn off tracing and trace IDs in local logs.
