# Docker

## Choose an image

| Image tag     | Use                                                                |
| ------------- | ------------------------------------------------------------------ |
| `latest`      | Most recent stable release.                                        |
| A release tag | Pin a specific release, including a prerelease.                    |
| `main`        | Follow changes on the main branch using the preview documentation. |

Tags ending in `-dev` are for troubleshooting. Publishing a prerelease leaves `latest` and `latest-dev` unchanged.

The release guides pin the matching release image. The repository and preview examples use `main`.

Use the version picker at the top of a guide to select a stable release tag. For prerelease images, choose **main · Preview**. Prerelease tags have no separate entry.

Choose **Browse all releases** to find older, unsupported versions. If the guide is missing in the selected version, the picker opens that version's homepage.

## Read-only root filesystem

Both the [recurring](../getting-started/installation.md#docker-compose) and [external scheduler](../getting-started/external-scheduler.md#docker-compose) examples use `read_only: true`. Keep the writable `tmpfs` on `/tmp` for the [heartbeat](health-checks.md).

The container runs as `65532:65532` by default. Allow this user to read the mounted configuration. If you enable [file logging](../configuration/logging/file-logging.md), create a writable host directory, mount it at `/logs` and set the Compose `user` to match the intended host UID and GID if needed.
