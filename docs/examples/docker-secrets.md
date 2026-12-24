# Mount API keys as secrets

Store each API key in a separate file on the host. Compose mounts those files under `/run/secrets/` inside the container.

## config.yml

Replace the service URLs. Each `api_key_file` points to the **container path**. Use only one key source per instance.

```yaml
--8<-- "docker-secrets/config.yml.example"
```

## docker-compose.yml

Create a private `secrets` directory beside the Compose file, outside version control. Follow [Create the key file](../configuration/api-keys/docker-secrets.md#create-the-key-file) to save one key per file as `secrets/sonarr_api_key` and `secrets/radarr_api_key`.

On Linux, run `id -u` and `id -g` as the file owner. Replace `1000:1000` with those numbers in that order so Renamarr can read the files.

```yaml
--8<-- "docker-secrets/docker-compose.yml"
```

If you use only one service, remove the unused instance from `config.yml` and its key from **both** `secrets` sections in Compose.

## Check the connection

Start Renamarr and follow the logs.

```shell
docker compose up -d
docker compose logs -f renamarr
```

Look for `Dry run complete` with zero failures for each library.

If startup fails, check the host filenames, permissions and secret names. See [startup checks and key rotation](../configuration/api-keys/index.md#startup-checks-and-key-rotation).
