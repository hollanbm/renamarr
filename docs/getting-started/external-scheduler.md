# Use an external scheduler

Choose this mode to have cron or another scheduler start each run. Every enabled job runs once when the container starts.

> **Upgrade before relying on dry runs.** Version 5.1.0 ignores `RENAMARR_DRY_RUN` and can rename files immediately. While 5.2.0 is pending, use only a build that includes [dry-run support](installation.md#how-dry-runs-work).

## Configuration

Save the example as `config.yml`. Remove unused instances and supply each service's URL and [API key](../configuration/api-keys/index.md). Set `renamarr.schedule.enabled` to `false` on **every enabled instance**. A single recurring job keeps the process running.

```yaml
--8<-- "external-scheduler/config.yml.example"
```

## Docker Compose

Save this as `docker-compose.yml` in the same directory. Leave automatic restarts disabled so a completed job stays stopped.

```yaml
--8<-- "external-scheduler/docker-compose.yml"
```

## Run once

Run this command from the directory containing both files to preview once and exit.

```shell
docker compose run --pull always --rm renamarr
```

Review the proposed names and failure count in the [logs](../configuration/logging/index.md). Keep `RENAMARR_DRY_RUN: "true"` to repeat previews. When ready, set it to `"false"` and have your scheduler run the same command to apply changes. Short runs can finish before the first [Docker health check](../operations/health-checks.md).
