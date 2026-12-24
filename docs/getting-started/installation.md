# Install with Docker Compose

Preview file and folder names before applying changes. You need a running Sonarr or Radarr instance that the container can reach. Jobs start immediately and repeat hourly by default.

> **Upgrade before relying on dry runs.** Renamarr 5.1.0 ignores `RENAMARR_DRY_RUN` and can change your library immediately. Dry-run support targets 5.2.0. While that release is pending, use a [local build](../local-development/running-locally.md#build-a-container-image) containing this change or a preview image known to include it. Never substitute an older image if the pull fails.

## Configure your libraries

1. Save this example as `config.yml` in a private directory outside version control.
2. Keep the `sonarr` block for TV, the `radarr` block for movies, or both.
3. Replace each `url` and `api_key` with the service's address and [API key](../configuration/api-keys/index.md). Inside a container, `localhost` refers to that container.

```yaml
--8<-- "config.yml.example"
```

## Docker Compose

Save this as `docker-compose.yml` beside `config.yml`. Keep `RENAMARR_DRY_RUN` set to `"true"`. The [default settings](../configuration/instances.md#job-options) check files hourly and send logs to the terminal. File analysis and folder renaming are off.

```yaml
--8<-- "docker-compose.yml"
```

For other setups, see the [complete examples](../examples/index.md) for [external scheduling](../examples/external-scheduler.md), [file logging](../examples/file-logging.md) and [Docker secrets](../examples/docker-secrets.md).

## Start and check the first run

```shell
docker compose up -d
docker compose logs -f renamarr
```

Look for the dry-run notice, then review the proposed names and [rename totals](../configuration/logging/output-formats.md#scan-totals). This example shows one of eight proposed file renames.

```text
Dry run enabled. No files or folders will be changed.
Would rename file
  From  Example.Show.S01E01.mkv
  To    Example Show - S01E01 - Pilot.mkv

Dry run complete
  Items checked      120
  Files to rename    8
  Folders to rename  0
  Failures           0
```

## How dry runs work

`RENAMARR_DRY_RUN` applies to **every enabled Sonarr and Radarr instance**. Only `true` and `false` are valid, in any letter case. Empty or invalid values stop startup. Omitting the variable defaults to `false` and enables live changes.

Renamarr discovers your media and requests file previews. It also checks folders when `rename_folders` is enabled, unless a file preview fails. It skips analysis, writes, rescans and command polling. Previews use current media information. Analysis or later library changes can produce different names on a live run.

Recurring jobs keep previewing on their [configured schedules](../configuration/scheduling.md). [One-off jobs](external-scheduler.md) preview once and exit.

## Apply changes

After reviewing the proposals and resolving any failures, set `RENAMARR_DRY_RUN: "false"` and run `docker compose up -d --force-recreate`. This starts a fresh live scan immediately. To return to previews, set the variable back to `"true"` and recreate the container again.
