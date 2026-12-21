# Use an external scheduler

Choose this mode to have cron or another scheduler start each run. Every enabled job runs once when the container starts.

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

Have the scheduler execute this command from the directory containing both files.

```shell
docker compose run --rm renamarr
```

Check the process status and [logs](../configuration/logging/index.md) after each invocation. Short runs can finish before the first [Docker health check](../operations/health-checks.md).
