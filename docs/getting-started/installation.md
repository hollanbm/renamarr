# Install with Docker Compose

Use a recurring job to run immediately and then every hour by default. You need a running Sonarr or Radarr instance that the container can reach. Check its naming rules first. **The first run can rename files immediately.**

## Configure your libraries

1. Save the example below as `config.yml` next to `docker-compose.yml`.
2. Remove unused instances. Set each remaining `url` and [API key](../configuration/api-keys/index.md). Inside a container, `localhost` refers to that container.
3. Review the [instance settings](../configuration/instances.md). The example enables file analysis and logging for some libraries. If you keep file logging enabled, configure the writable volume below.

```yaml
--8<-- "config.yml.example"
```

## Docker Compose

Save this as `docker-compose.yml`. For file logging, create `logs/`, uncomment the log mount and make the directory writable by the [container user](../operations/docker.md).

```yaml
--8<-- "docker-compose.yml"
```

## Start and check the first run

```shell
docker compose up -d
docker compose logs -f renamarr
```

Check the [rename totals](../configuration/logging/output-formats.md#scan-totals) for failures. Adjust the [schedule](../configuration/scheduling.md) to change how often the job runs. To reload a changed configuration, run `docker compose up -d --force-recreate`.
