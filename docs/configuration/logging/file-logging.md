# File logging

Enable `log_to_file` under the `renamarr` section of each [instance](../instances.md#job-options) that needs its own log. This option defaults to `false`. Renamarr continues writing to stdout.

## Enable a log file

This example in `config.yml` writes Sonarr events for the `shows` instance to `/logs/sonarr/shows.log`.

```yaml
sonarr:
  - name: shows
    url: https://sonarr.example.org
    api_key_file: /run/secrets/sonarr_api_key
    renamarr:
      enabled: true
      log_to_file: true
```

Keep your existing [API key source](../api-keys/index.md). Renamarr writes files under `LOG_DIR` (default `/logs`) using `sonarr/<name>.log` or `radarr/<name>.log`. Files inherit [the stdout format](output-formats.md) unless you set `LOG_FILE_FORMAT`.

## Persist files with Docker Compose

Create a writable `logs` directory beside your Compose file. Uncomment the log mount in the [installation example](../../getting-started/installation.md#docker-compose) or add it alongside the existing configuration mount.

```yaml
services:
  renamarr:
    container_name: renamarr
    volumes:
      - ./config.yml:/config/config.yml:ro
      - ./logs:/logs:rw
```

If Renamarr cannot open an instance's log file, it warns on stdout and continues without that file. Check the [container user's permissions](../../operations/docker.md#read-only-root-filesystem) and make sure the mount matches `LOG_DIR`.

## Rotation

Set `TZ` to use the same time zone for all log timestamps and file rotation. For example, `TZ=America/New_York` uses `-05:00` in winter and `-04:00` in summer. If `TZ` is unset, timestamps use UTC (`Z`) and files rotate at midnight UTC.

Each instance rotates its active log on the first write after midnight in the configured time zone. Idle days produce no empty archives. By default, Renamarr keeps seven rotated files per instance in addition to the active file. For example, `shows.log` might rotate to `shows.log.2026-12-18`. Cleanup runs during rollover.

Set `LOG_BACKUP_COUNT` to a positive integer to change the number of archives. For example, this Compose configuration keeps 14 backups per instance plus the active file.

```yaml
services:
  renamarr:
    container_name: renamarr
    environment:
      TZ: America/New_York
      LOG_BACKUP_COUNT: "14"
```
