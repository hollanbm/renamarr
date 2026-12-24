# Use an external scheduler

Choose this mode to have cron or another scheduler start each run. Every enabled job runs once when the container starts.

> **Upgrade before relying on dry runs.** Version 5.1.0 ignores `RENAMARR_DRY_RUN` and can rename files immediately. While 5.2.0 is pending, use only a build that includes [dry-run support](installation.md#how-dry-runs-work).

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

Run this command from the directory containing both files to preview once and exit.

```shell
docker compose run --rm renamarr
```

Review the proposed names and failure count in the [logs](../configuration/logging/index.md). Keep `RENAMARR_DRY_RUN: "true"` to repeat previews. When ready, set it to `"false"` and have your scheduler run the same command to apply changes. Short runs can finish before the first [Docker health check](../operations/health-checks.md).
