# Logging

Renamarr writes to stdout by default. Follow a running container with `docker compose logs -f renamarr`. Set `LOG_LEVEL=DEBUG` to see analysis results and source locations.

| Goal                                            | Guide                                             |
| ----------------------------------------------- | ------------------------------------------------- |
| Choose a format or parse scan totals            | [Output formats](output-formats.md)               |
| Keep separate logs for each instance            | [File logging](file-logging.md)                   |
| Update older settings and log parsers           | [Migrating from Loguru](migrating-from-loguru.md) |
| Send operational logs and traces to a collector | [OpenTelemetry](../opentelemetry/index.md)        |

## Read a scan summary

A [dry run](../../getting-started/installation.md#how-dry-runs-work) ends with `Dry run complete` at `INFO` on success or `ERROR` on failure. Check `file_renames_planned` and `folder_renames_planned` for proposed changes.

A completed scan logs `Finished Renamarr successfully` at `INFO` or `Finished Renamarr with failures` at `ERROR`. Check `items_found` and `failure_count`, then look at the [phase totals](output-formats.md#scan-totals) to see where work failed or was skipped. A scan that finds no items also reports a failure.

For individual failures, look for `Arr operation failed` and read the local `phase` and `error` fields. [Update any alerts](output-formats.md#update-failure-alerts) that match the reason in the message.

## Output formats

Use `LOG_FORMAT` to choose the format for stdout and files. Set `LOG_FILE_FORMAT` to override it for files only.

| Format                                                               | When to use it                                 |
| -------------------------------------------------------------------- | ---------------------------------------------- |
| <span id="plaintext">[Plaintext](output-formats.md#plaintext)</span> | Read logs in a terminal. This is the default.  |
| <span id="json">[JSON](output-formats.md#json)</span>                | Send one JSON object per line to a parser.     |
| <span id="logfmt">[Logfmt](output-formats.md#logfmt)</span>          | Read or parse space-separated key-value pairs. |

### Structured fields

See the [field reference](output-formats.md#structured-fields) for timestamps, context and exceptions. With tracing enabled, local logs inside a span include `trace_id` and `span_id` in every format.

## File logging

Enable [per-instance log files](file-logging.md) with `renamarr.log_to_file` for each instance whose logs you want to keep. Stdout stays enabled.

### Rotation

Files rotate on the first write after midnight. See [rotation and retention](file-logging.md#rotation) to change the time zone or number of backups.

## Environment variables

| Environment Variable | Description                                                                                               | Default               |
| -------------------- | --------------------------------------------------------------------------------------------------------- | --------------------- |
| `LOG_LEVEL`          | Minimum severity for local and exported logs. Accepts `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`. | `INFO`                |
| `LOG_FORMAT`         | Output format for stdout and the default for files. Accepts `plaintext`, `json`, or `logfmt`.             | `plaintext`           |
| `LOG_FILE_FORMAT`    | Optional format override for all enabled log files. Accepts the same values as `LOG_FORMAT`.              | Inherits `LOG_FORMAT` |
| `LOG_DIR`            | Directory containing per-instance log files.                                                              | `/logs`               |
| `TZ`                 | Time zone for timestamps and midnight rotation, such as `America/New_York`.                               | `UTC`                 |
| `LOG_BACKUP_COUNT`   | Positive integer specifying how many rotated files to keep per instance.                                  | `7`                   |

## Migrating from Loguru

Most users can upgrade without changes. If you customized log levels, rotation or parsing, follow the [Loguru migration guide](migrating-from-loguru.md).
