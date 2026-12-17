# Command polling

Renamarr checks each command immediately, then polls until it finishes, a status check fails or the timeout expires. These settings apply separately to analysis, file renames, folder moves and post-move rescans. They do not limit the duration of an HTTP request or an entire library scan.

```yaml
renamarr:
  enabled: true
  command_polling:
    timeout_seconds: 300
    check_interval_seconds: 5
```

| Field under `renamarr.command_polling` | Type             | Default | Meaning                                   |
| -------------------------------------- | ---------------- | ------- | ----------------------------------------- |
| `timeout_seconds`                      | Positive integer | `120`   | Maximum wait per command in seconds.      |
| `check_interval_seconds`               | Positive integer | `3`     | Seconds between subsequent status checks. |

The check interval cannot exceed the timeout. Omitting `command_polling` or the entire `renamarr` mapping uses both defaults.

A completed command with a failure result, or a failed, aborted, cancelled or orphaned command, ends polling unsuccessfully. See [folder renaming](../features/folder-renaming.md) for how failures affect later work.
