# Logging

Renamarr writes logs to stdout and can also keep a separate file for each instance. Each scan ends with an `INFO` summary on success or an `ERROR` summary on failure. Set `LOG_LEVEL=DEBUG` to see analysis results and source locations.

Upgrading an existing installation? Review the [logging migration guide](#migrating-from-loguru) before updating log parsers and rotation settings.

## Output formats

Set `LOG_FORMAT` to `plaintext` (the default), `json`, or `logfmt`. Per-instance files inherit this setting unless you set `LOG_FILE_FORMAT`. Both settings ignore case and surrounding whitespace. An empty or unknown format stops startup with an error.

For example, this Docker Compose configuration sends JSON to stdout and keeps enabled log files in plaintext.

```yaml
services:
  renamarr:
    environment:
      LOG_FORMAT: json
      LOG_FILE_FORMAT: plaintext
```

Restart Renamarr after changing the environment. With Docker Compose, recreate the container with `docker compose up -d`. Changing formats leaves existing log files in place, so a file can contain both formats until it rotates.

### Plaintext

Plaintext stdout uses ANSI colors even when redirected. File logging disables colors for all formats.

```text
2026-12-19T04:50:34.554856Z [info     ] Starting Renamarr              instance=shows service=sonarr
```

### JSON

```json
{"service": "sonarr", "instance": "shows", "level": "info", "timestamp": "2026-12-19T04:50:34.555127Z", "message": "Starting Renamarr"}
```

### Logfmt

```text
service=sonarr instance=shows level=info timestamp=2026-12-19T04:50:34.555191Z message="Starting Renamarr"
```

### Structured fields

JSON and logfmt emit one record per line, including when a message or traceback contains line breaks. Both formats omit unavailable context and disable terminal colors.

| Fields                          | When included                                                                  |
| ------------------------------- | ------------------------------------------------------------------------------ |
| `timestamp`, `level`, `message` | Every record. Timestamps use ISO 8601 with a UTC offset. Levels are lowercase. |
| `service`, `instance`, `item`   | When the service, instance name, or individual item title is available.        |
| `module`, `func_name`, `lineno` | Every record when `LOG_LEVEL=DEBUG`.                                           |
| `exception`                     | Records with an attached exception. Tracebacks omit local variable values.     |

The final `info` or `error` summary includes these numeric fields in every format. The `debug` analysis event also includes `items_found` and the three analysis counts.

- `items_found` and `failure_count`
- `analysis_success`, `analysis_failed`, `analysis_skipped`
- `file_renames_success`, `file_renames_failed`, `file_renames_skipped`
- `folder_renames_success`, `folder_renames_failed`, `folder_renames_skipped`

## File logging

Set `sonarr[].renamarr.log_to_file` or `radarr[].renamarr.log_to_file` to `true` to enable per-instance log files. If the target log path is not writable, renamarr logs a warning to stdout and continues running without logging to file.

When enabled, logs for that instance are written under `LOG_DIR` (`/logs` by default) using one of these paths:

- `sonarr/<name>.log`
- `radarr/<name>.log`

Mount a writable directory at `/logs` to persist files. Check the [container user and volume permissions](../operations/docker.md#read-only-root-filesystem) when choosing the host directory.

### Rotation

Set `TZ` to use the same time zone for all log timestamps and file rotation. For example, `TZ=America/New_York` uses `-05:00` in winter and `-04:00` in summer. If `TZ` is unset, timestamps use UTC (`Z`) and files rotate at midnight UTC.

Each instance rotates its active log on the first write after midnight in the configured time zone. Idle days produce no empty archives. By default, Renamarr keeps seven rotated files per instance in addition to the active file. For example, `shows.log` might rotate to `shows.log.2026-12-18`. Cleanup runs during rollover.

## Environment variables

| Environment Variable | Description                                                                                         | Default               |
| -------------------- | --------------------------------------------------------------------------------------------------- | --------------------- |
| `LOG_LEVEL`          | Minimum severity for both destinations. Accepts `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`. | `INFO`                |
| `LOG_FORMAT`         | Output format for stdout and the default for files. Accepts `plaintext`, `json`, or `logfmt`.       | `plaintext`           |
| `LOG_FILE_FORMAT`    | Optional format override for all enabled log files. Accepts the same values as `LOG_FORMAT`.        | Inherits `LOG_FORMAT` |
| `LOG_DIR`            | Directory containing per-instance log files.                                                        | `/logs`               |
| `TZ`                 | Time zone for timestamps and midnight rotation, such as `America/New_York`.                         | `UTC`                 |
| `LOG_BACKUP_COUNT`   | Positive integer specifying how many rotated files to keep per instance.                            | `7`                   |

## Migrating from Loguru

This release changes the log layout and file retention policy. Existing `log_to_file` settings, log directories, and active filenames still work.

1. Remove `LOG_ROTATION` and `LOG_RETENTION`. Renamarr ignores both and logs a startup warning if either is present. Rotation follows midnight in `TZ` (UTC by default). For the former `7 days` setting, start with `LOG_BACKUP_COUNT=7`. Seven backups may span more than seven days when scans run infrequently.
2. Remove `LOGURU_*` settings. Replace `TRACE` with `DEBUG` and `SUCCESS` with `INFO` if you used those levels. An unsupported level or invalid backup count stops startup.
3. Update parsers and alerts for structlog's plaintext layout and lowercase severity names. For structured logs, read `message` for the log text, `func_name` and `lineno` for the call site, and `exception` for the formatted traceback. Use the numeric summary fields instead of parsing a sentence. Field order and padding can vary.
4. Review old Loguru archives separately. The new rotation policy may leave files with the previous naming convention in place.
