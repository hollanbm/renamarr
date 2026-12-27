# Troubleshooting

## The logs show proposed changes but nothing was renamed

`Dry run complete` means the job only previewed changes. Every scheduled run repeats the preview until you [enable live changes](../getting-started/installation.md#apply-changes). Check the failure count before switching modes.

## The same movie needs renaming on every run

Check Radarr's logs for filename collisions or file access errors. Radarr can report a completed command even if some files did not move. Renamarr [checks each item again](../features/file-renaming.md#how-success-is-measured) and leaves unresolved files intact for the next run.

In [local logs](../configuration/logging/output-formats.md#update-failure-alerts), look for `Arr operation failed` with `phase=file_renames`. The `error` field can include `file ID [10200] still needs renaming` or `file IDs [10200, 10201] still need renaming`. These identify Radarr movie files or Sonarr episode files. Give multiple files for a movie distinct target names. If a target exists, resolve the duplicate or adjust the service's naming rules.

## Folder renames were skipped

Check for file rename failures first. A failed file rename skips all folder work for that run. If only one root folder failed, check its [move and rescan results](../features/folder-renaming.md#partial-results) and [command timeout](../configuration/command-polling.md).

## The container exits immediately or stays up unexpectedly

Check that the configuration is mounted at `/config/config.yml`, that each instance has an [API key](../configuration/api-keys/index.md), and that you enabled the intended jobs. The process exits after startup jobs finish unless at least one job has a [recurring schedule](../configuration/scheduling.md).

## Log rotation settings are ignored

Remove `LOG_ROTATION` and `LOG_RETENTION` from the environment and recreate the container to clear the warning. Renamarr keeps seven backups per instance by default. Set `LOG_BACKUP_COUNT` only if you want a different number. See [file rotation](../configuration/logging/file-logging.md#rotation) for details.

## No log files appear

Check `docker compose logs renamarr` for warnings. Confirm that `log_to_file` is enabled and that the container user can write to the [log mount](docker.md#read-only-root-filesystem). For more detail set `LOG_LEVEL` to `DEBUG`.

## No logs, traces or metrics appear in the collector

[Check the collector connection](../configuration/opentelemetry/collector.md#troubleshooting) if logs, metrics or traces are missing. Renamarr continues scanning and writing local logs when the collector is unavailable.
