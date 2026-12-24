# Install with Docker Compose

Preview file and folder names before applying changes. You need a running Sonarr or Radarr instance that the container can reach. Jobs start immediately and repeat hourly by default.

> **Upgrade before relying on dry runs.** Renamarr 5.1.0 ignores `RENAMARR_DRY_RUN` and can change your library immediately. Dry-run support targets 5.2.0. While that release is pending, use a [local build](../local-development/running-locally.md#build-a-container-image) containing this change or a preview image known to include it. Never substitute an older image if the pull fails.

## Configure your libraries

1. Save the example below as `config.yml` next to `docker-compose.yml`.
2. Remove unused instances. Set each remaining `url` and [API key](../configuration/api-keys/index.md). Inside a container, `localhost` refers to that container.
3. Review the [instance settings](../configuration/instances.md). The example enables file analysis and logging for some libraries. If you keep file logging enabled, configure the writable volume below.

```yaml
--8<-- "config.yml.example"
```

## Docker Compose

Save this as `docker-compose.yml`. Keep `RENAMARR_DRY_RUN` set to `"true"`. For file logging, create `logs/`, uncomment the log mount and make the directory writable by the [container user](../operations/docker.md).

```yaml
--8<-- "docker-compose.yml"
```

## Start and check the first run

```shell
docker compose up -d --pull always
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
  Folders to rename  2
  Failures           0
```

## How dry runs work

`RENAMARR_DRY_RUN` applies to **every enabled Sonarr and Radarr instance**. Only `true` and `false` are valid, in any letter case. Empty or invalid values stop startup. Omitting the variable defaults to `false` and enables live changes.

Renamarr discovers your media and requests file previews. It also checks folders when `rename_folders` is enabled, unless a file preview fails. It skips analysis, writes, rescans and command polling. Previews use current media information. Analysis or later library changes can produce different names on a live run.

Recurring jobs keep previewing on their [configured schedules](../configuration/scheduling.md). [One-off jobs](external-scheduler.md) preview once and exit.

## Apply changes

After reviewing the proposals and resolving any failures, set `RENAMARR_DRY_RUN: "false"` and run `docker compose up -d --force-recreate`. This starts a fresh live scan immediately. To return to previews, set the variable back to `"true"` and recreate the container again.
