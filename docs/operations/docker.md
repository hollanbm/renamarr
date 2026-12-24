# Docker

## Choose an image

| Image tag     | Use                                                                |
| ------------- | ------------------------------------------------------------------ |
| `latest`      | Most recent stable release. Check dry-run support before using it. |
| A release tag | Pin a specific release, including a prerelease.                    |
| `main`        | Follow changes on the main branch using the preview documentation. |

Tags ending in `-dev` are for troubleshooting. Publishing a prerelease leaves `latest` and `latest-dev` unchanged.

The release guides pin the matching release image. The repository and preview examples use `main`. Before starting a [dry run](../getting-started/installation.md#how-dry-runs-work), pull the image shown in your Compose file. Older images can ignore `RENAMARR_DRY_RUN` and rename files immediately.

## Read-only root filesystem

Both the [recurring](../getting-started/installation.md#docker-compose) and [external scheduler](../getting-started/external-scheduler.md#docker-compose) examples use `read_only: true`. Keep the writable `tmpfs` on `/tmp` for the [heartbeat](health-checks.md).

The container runs as `65532:65532` by default. Allow this user to read the mounted configuration. If you enable [file logging](../configuration/logging/file-logging.md), create a writable host directory, mount it at `/logs` and set the Compose `user` to match the intended host UID and GID if needed.
