# Logging

Logs are always written to stdout.

Each successful run ends with file and folder rename totals in the following format:

```text
Finished Renamarr successfully | file renames: [ success=0, failed=0, skipped=373 ] | folder renames: [ success=0, failed=0, skipped=373 ]
```

Failed runs report the same totals at `ERROR` level after their individual errors. At `DEBUG` level, each run also reports its item count and analysis outcomes.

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
2026-12-18 14:30:00.123 | INFO | shows | Starting Renamarr
```

### JSON

```json
{"timestamp":"2026-12-18T14:30:00.123Z","level":"INFO","service":"sonarr","instance":"shows","message":"Starting Renamarr"}
```

### Logfmt

```text
timestamp=2026-12-18T14:30:00.123Z level=INFO service=sonarr instance=shows message="Starting Renamarr"
```

### Structured fields

JSON and logfmt emit one record per line, including when a message or traceback contains line breaks. Both formats omit unavailable context and disable terminal colors.

| Fields                                     | When included                                                              |
| ------------------------------------------ | -------------------------------------------------------------------------- |
| `timestamp`, `level`, `message`            | Every record. Timestamps use UTC with millisecond precision.               |
| `service`, `instance`, `item`              | When the service, instance name, or individual item title is available.    |
| `module`, `function`, `line`               | Every record when `LOG_LEVEL=DEBUG`.                                       |
| `exception_type`, `exception`, `traceback` | Records with an attached exception. Tracebacks omit local variable values. |

The final `INFO` or `ERROR` summary includes these numeric fields even when debug logging is off.

- `items_found` and `failure_count`
- `analysis_success`, `analysis_failed`, `analysis_skipped`
- `file_renames_success`, `file_renames_failed`, `file_renames_skipped`
- `folder_renames_success`, `folder_renames_failed`, `folder_renames_skipped`

## File logging

Set `sonarr[].renamarr.log_to_file` or `radarr[].renamarr.log_to_file` to `true` to enable per-instance log files. If the target log path is not writable, renamarr logs a warning to stdout and continues running without logging to file.

When enabled, logs for that instance are written under `LOG_DIR` (`/logs` by default) using one of these paths:

- `sonarr/<name>.log`
- `radarr/<name>.log`

_Don't forget to mount /logs outside the container to persist log files_

_To avoid permission issues when creating log files, set the user option in docker-compose to match the desired runtime UID/GID._

## Environment variables

| Environment Variable | Description                                                                                           | Default               |
| -------------------- | ----------------------------------------------------------------------------------------------------- | --------------------- |
| `LOG_LEVEL`          | Log level passed to Loguru for stdout and file sinks. `DEBUG` also adds source location to log lines. | `INFO`                |
| `LOG_FORMAT`         | Output format for stdout and the default for files. Accepts `plaintext`, `json`, or `logfmt`.         | `plaintext`           |
| `LOG_FILE_FORMAT`    | Optional format override for all enabled log files. Accepts the same values as `LOG_FORMAT`.          | Inherits `LOG_FORMAT` |
| `LOG_DIR`            | Directory containing per-instance log files.                                                          | `/logs`               |
| `LOG_ROTATION`       | Rotation schedule passed to Loguru for file log rotation.                                             | `00:00`               |
| `LOG_RETENTION`      | Retention period passed to Loguru for rotated log files.                                              | `7 days`              |

_For more details on `LOG_RETENTION` or `LOG_ROTATION` values, see the [official documentation](https://loguru.readthedocs.io/en/stable/overview.html#easier-file-logging-with-rotation-retention-compression)_
