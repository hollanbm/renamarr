# Trace detail

Use `RENAMARR_TRACE_DETAIL` to choose how much of each scan you see. Start with `compact` for routine monitoring. Switch to `full` to investigate a specific item or follow every request to Sonarr or Radarr.

| Span or summary                    | `compact` (default)                                         | `full`                    |
| ---------------------------------- | ----------------------------------------------------------- | ------------------------- |
| Scan, phase and command wait spans | Included                                                    | Included                  |
| Individual item spans              | Omitted                                                     | Included                  |
| HTTP spans                         | Writes, failed requests and requests taking at least 500 ms | All instrumented requests |
| HTTP summaries on phase spans      | All instrumented requests                                   | All instrumented requests |

[Disabled instrumentation](instrumentation.md) takes precedence over either mode. Use [trace exclusions](trace-exclusions.md) to limit which fields appear on the spans you keep.

## Compact mode

This example shows the file rename phase of a scan. The preview took 600 ms. Both command status checks and the final verification were fast, successful reads, so only the preview, submission and overall wait appear under the phase.

```text
renamarr.file_renames
├── GET /api/v3/rename
├── POST /api/v3/command
└── renamarr.command.wait
```

## Full mode

```yaml
environment:
  OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
  RENAMARR_TRACE_DETAIL: full
```

The same phase now shows the preview and verification as separate item spans. Each poll appears under the command wait.

```text
renamarr.file_renames
├── renamarr.item
│   └── GET /api/v3/rename
├── POST /api/v3/command
├── renamarr.command.wait
│   ├── GET /api/v3/command/{id}
│   └── GET /api/v3/command/{id}
└── renamarr.item
    └── GET /api/v3/rename
```

Each `renamarr.item` span measures a `file_preview`, `file_verification` or `folder_preview` operation. A successful preview means Renamarr found work to do. Shared batch submissions and waits belong to the phase.

Full mode can generate thousands of spans per scan. Remove `RENAMARR_TRACE_DETAIL` to return to compact mode, or use [sampling](index.md#resources-and-sampling) to retain full detail for a fraction of scans.

## Reading a trace

- **HTTP timing** includes the full response body download when measuring against the 500 ms threshold. JSON parsing happens after the HTTP span ends.
- **HTTP summaries** include all instrumented requests in a phase, including polls and fast reads. Both examples above count five requests. Inspect `renamarr.http.requests`, `renamarr.http.failed`, and `renamarr.http.slow` for counts. The fields `renamarr.http.total_ms` and `renamarr.http.max_ms` show cumulative request time and the longest request.
- **HTTP spans** identify each call by `renamarr.service`, `renamarr.instance`, `renamarr.operation` and `url.template`. For example, `GET /api/v3/command/{id}` has the operation `command_status`.
- **HTTP failures** set `error.type` to the HTTP error status code or `transport_error`. A body download can fail after the server sends `200 OK` headers. That request counts as a failure and appears in compact mode with `error.type=transport_error`.
- **Command waits** include the initial lookup, subsequent polls, and sleep intervals. Each `renamarr.command.wait` records `renamarr.command` and `renamarr.poll_attempts`, including failed lookups. Check `renamarr.failure_reason` for `timeout`, `unsuccessful`, or `lookup_failed`.
