# Save logs to disk

Keep a separate log for each library, even when you replace the container. Renamarr also writes to the terminal.

## config.yml

Replace the URLs and API key placeholders. Remove any unused service. Set `log_to_file: true` only on the instances whose logs you want to keep.

```yaml
--8<-- "file-logging/config.yml.example"
```

## docker-compose.yml

Create a `logs` directory beside the Compose file. On Linux, run `id -u` and `id -g` as the directory owner and replace `1000:1000` with those numbers in that order. The [container user](../operations/docker.md#read-only-root-filesystem) needs permission to read `config.yml` and write to `logs/`.

```yaml
--8<-- "file-logging/docker-compose.yml"
```

## Check the files

Use an image with [dry-run support](../getting-started/installation.md#how-dry-runs-work). **5.1.0 ignores the flag.** Start Renamarr from the directory containing both files.

```shell
docker compose up -d
docker compose logs -f renamarr
```

Look for `logs/sonarr/tv.log` and `logs/radarr/movies.log` on the host. The filenames come from each instance's `name`. If a file is missing, check the terminal for a permission warning. See [file logging](../configuration/logging/file-logging.md) for rotation and retention settings.
