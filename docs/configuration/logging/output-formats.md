# Output formats

Set `LOG_FORMAT` to `plaintext` (the default), `json`, or `logfmt`. Per-instance files inherit this setting unless you set `LOG_FILE_FORMAT`. Both settings ignore case and surrounding whitespace. An empty or unknown format stops startup with an error.

This Docker Compose example sends JSON to stdout and keeps [per-instance files](file-logging.md) in plaintext.

```yaml
services:
  renamarr:
    container_name: renamarr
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

| Fields                          | When included                                                                                    |
| ------------------------------- | ------------------------------------------------------------------------------------------------ |
| `timestamp`, `level`, `message` | Every record. Timestamps use ISO 8601 with a UTC offset. Levels are lowercase.                   |
| `service`, `instance`, `item`   | When the service, instance name, or individual item title is available.                          |
| `phase`                         | Arr operation failures. Values are `analysis`, `discovery`, `file_renames` and `folder_renames`. |
| `error`                         | The reason an Arr operation failed. Some startup and file access errors also use this field.     |
| `module`, `func_name`, `lineno` | Every record when `LOG_LEVEL=DEBUG`.                                                             |
| `exception`                     | Records with an attached exception. Tracebacks omit local variable values.                       |

With tracing enabled, use `trace_id` to [find the scan](../opentelemetry/traces.md#find-a-scan) and `span_id` to find the step that produced the message. Changing the local format leaves exported logs unchanged.

## Update failure alerts

Arr operation failures now use the fixed message `Arr operation failed` in every local format, **even with OpenTelemetry off**. If a parser or alert matches a specific reason in `message`, move that match to `error`. Use `phase` to narrow it to a scan step.

**Before** (selected JSON fields for an empty library)

```json
{"phase": "discovery", "message": "Media library is empty"}
```

**After** (same failure)

```json
{"phase": "discovery", "error": "Media library is empty", "message": "Arr operation failed"}
```

[OTLP logs](../opentelemetry/trace-exclusions.md#logs-and-resources) carry the fixed message and `renamarr.phase`. Check stdout or the instance file for the detailed reason.

## Scan totals

Plaintext dry runs show items checked, files and folders to rename, and failures. JSON and logfmt include the boolean `dry_run` and these numeric fields in the final `info` or `error` summary. The `debug` analysis event also includes `items_found` and the analysis counts.

- `items_found` and `failure_count`
- `analysis_success`, `analysis_failed`, `analysis_skipped`, `analysis_planned`
- `file_renames_success`, `file_renames_failed`, `file_renames_skipped`, `file_renames_planned`
- `folder_renames_success`, `folder_renames_failed`, `folder_renames_skipped`, `folder_renames_planned`

Planned counts measure individual files and folders. A series with eight pending files adds eight to `file_renames_planned`. Live success counts measure series or movies. Dry runs skip analysis and never count proposals as completed work.

At `INFO`, previews show **From** and **To** (`from_name` and `to_name` in structured output). If a service omits a path, use the item title and `file_id` to identify the file. Only `DEBUG` includes full preview paths.
