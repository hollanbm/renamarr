# Output formats

Set `LOG_FORMAT` to `plaintext` (the default), `json`, or `logfmt`. Per-instance files inherit this setting unless you set `LOG_FILE_FORMAT`. Both settings ignore case and surrounding whitespace. An empty or unknown format stops startup with an error.

This Docker Compose example sends JSON to stdout and keeps [per-instance files](file-logging.md) in plaintext.

```yaml
services:
  renamarr:
    environment:
      LOG_FORMAT: json
      LOG_FILE_FORMAT: plaintext
```

Restart Renamarr after changing the environment. With Docker Compose, recreate the container with `docker compose up -d`. Changing formats leaves existing log files in place, so a file can contain both formats until it rotates.

## Plaintext

Plaintext stdout uses ANSI colors even when redirected. File logging disables colors for all formats.

```text
2026-12-19T04:50:34.554856Z [info] Starting Renamarr instance=shows service=sonarr
```

## JSON

Use JSON for a collector that expects one object per line.

```json
{"service": "sonarr", "instance": "shows", "level": "info", "timestamp": "2026-12-19T04:50:34.555127Z", "message": "Starting Renamarr"}
```

## Logfmt

Use logfmt for space-separated key-value pairs. Values containing spaces appear in quotes.

```text
service=sonarr instance=shows level=info timestamp=2026-12-19T04:50:34.555191Z message="Starting Renamarr"
```

## Structured fields

JSON and logfmt emit one record per line, including when a message or traceback contains line breaks. Logfmt escapes carriage returns, tabs, and other non-space whitespace so they stay within a field. Both formats omit unavailable context and disable terminal colors.

| Fields                          | When included                                                                  |
| ------------------------------- | ------------------------------------------------------------------------------ |
| `timestamp`, `level`, `message` | Every record. Timestamps use ISO 8601 with a UTC offset. Levels are lowercase. |
| `service`, `instance`, `item`   | When the service, instance name, or individual item title is available.        |
| `module`, `func_name`, `lineno` | Every record when `LOG_LEVEL=DEBUG`.                                           |
| `exception`                     | Records with an attached exception. Tracebacks omit local variable values.     |

With [OpenTelemetry tracing](../opentelemetry/index.md#traces-and-logs) enabled, local records inside a span also carry `trace_id` and `span_id`. Local format settings do not change the OTLP export.

## Scan totals

The final `info` or `error` summary includes these numeric fields in every format. The `debug` analysis event also includes `items_found` and the three analysis counts.

- `items_found` and `failure_count`
- `analysis_success`, `analysis_failed`, `analysis_skipped`
- `file_renames_success`, `file_renames_failed`, `file_renames_skipped`
- `folder_renames_success`, `folder_renames_failed`, `folder_renames_skipped`
