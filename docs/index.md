# Renamarr

Renamarr asks Sonarr and Radarr to rename existing media using the naming rules you already configured. It can refresh media information after transcoding and move folders whose names no longer match. Your naming settings stay unchanged.

## Choose how to run

| I want to…                               | Start here                                                         |
| ---------------------------------------- | ------------------------------------------------------------------ |
| Keep my library up to date automatically | [Run a recurring Docker job](getting-started/installation.md)      |
| Run once from cron or another scheduler  | [Use an external scheduler](getting-started/external-scheduler.md) |
| Manage several libraries                 | [Configure instances](configuration/instances.md)                  |
| Save logs or mount API keys as files     | [Browse examples](examples/index.md)                               |

## What happens on each run?

1. Optionally [refresh media information](features/file-analysis.md).
2. [Preview, rename and verify files](features/file-renaming.md) using each service's API.
3. Optionally [rename folders and rescan](features/folder-renaming.md) after file renames succeed.

Use the [configuration reference](configuration/index.md) to adjust jobs. If the same files keep appearing, start with the [troubleshooting guide](operations/troubleshooting.md).
