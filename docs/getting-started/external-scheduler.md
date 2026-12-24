# Use an external scheduler

Choose this mode to have cron or another scheduler start each run. Every enabled job runs once when the container starts.

> **Check [dry-run support](installation.md#how-dry-runs-work) before the first run.** Older images can ignore `RENAMARR_DRY_RUN` and rename files immediately.

## Configuration

For a new setup, copy both files from the [external scheduler example](../examples/external-scheduler.md). If you already run Renamarr, stop the recurring container with `docker compose stop renamarr` before switching to an external scheduler.

Set `renamarr.schedule.enabled` to `false` on **every enabled instance** in `config.yml`. A single recurring job keeps the process running.

```yaml
renamarr:
  enabled: true
  schedule:
    enabled: false
```

## Docker Compose

Set `restart: 'no'` under `services.renamarr` in `docker-compose.yml` so a completed job stays stopped. Keep `RENAMARR_DRY_RUN` set to `"true"` for the first run.

## Run once

From the directory containing both files, pull the image and preview once.

```shell
docker compose run --rm --pull always renamarr
```

Review the proposed names and failure count in the [logs](../configuration/logging/index.md). Have your scheduler run `docker compose run --rm renamarr` to reuse the image you tested. Keep `RENAMARR_DRY_RUN: "true"` to repeat previews. When ready, set it to `"false"` to apply changes. Short runs can finish before the first [Docker health check](../operations/health-checks.md).
