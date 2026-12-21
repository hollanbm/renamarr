# Instances

Use `sonarr` for series and `radarr` for movies. Each is an optional list that defaults to empty. If you include a list, supply at least one instance. You can run either service alone or use both, with multiple instances per service.

## Connection settings

Each list entry uses the same fields.

| Field                        | Type    | Required | Purpose                                                       |
| ---------------------------- | ------- | -------- | ------------------------------------------------------------- |
| `name`                       | String  | Yes      | Nonempty name used in log messages and filenames.             |
| `url`                        | String  | Yes      | Service URL reachable from Renamarr.                          |
| [API key](api-keys/index.md) | String  | Yes      | Authenticate with this service, even for a disabled instance. |
| `renamarr`                   | Mapping | No       | Job options. Omitting this section disables the job.          |

## Job options

Set these under each instance's `renamarr` key.

| Option            | Type    | Default                               | Purpose                                                                            |
| ----------------- | ------- | ------------------------------------- | ---------------------------------------------------------------------------------- |
| `enabled`         | Boolean | `false`                               | Run this job at startup.                                                           |
| `analyze_files`   | Boolean | `false`                               | [Refresh media information](../features/file-analysis.md) before renaming.         |
| `rename_folders`  | Boolean | `false`                               | [Move series or movie folders](../features/folder-renaming.md) after file renames. |
| `log_to_file`     | Boolean | `false`                               | Write [per-instance log files](logging/file-logging.md) in addition to stdout.     |
| `schedule`        | Mapping | Hourly                                | [Repeat the job](scheduling.md) or run once.                                       |
| `command_polling` | Mapping | Every 3 seconds for up to 120 seconds | [Wait for commands](command-polling.md) to finish.                                 |
| `hourly_job`      | Boolean | Unset                                 | Deprecated alias for `schedule.enabled`. An explicit `schedule.enabled` wins.      |
