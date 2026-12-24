# Docker secrets

Use `api_key_file` to read a key from a file. [File-backed Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/) keep the key out of the container environment and work with `read_only: true`.

## Create the key file

Choose an existing directory outside version control and replace `/path/to/secret` below. Run this command in Bash or Zsh, paste the Sonarr key and press Enter. The terminal hides your input and the command refuses to overwrite an existing file.

```bash
(umask 077; set -C; IFS= read -rs key && printf '%s\n' "${key:?}" > "/path/to/secret/sonarr_api_key")
```

Only the file owner can read the new file. Set the Compose service's `user` to the owner's UID and GID, or grant the [container user](../../operations/docker.md#read-only-root-filesystem) read access.

## Mount the secret

In the [recurring](../../getting-started/installation.md#docker-compose) or [external scheduler](../../getting-started/external-scheduler.md#docker-compose) Compose file, uncomment both `secrets` sections and the entries for the keys you use. The top-level section points to the file on the host. The service section gives Renamarr access to it.

```yaml
services:
  renamarr:
    container_name: renamarr
    secrets:
      - sonarr_api_key

secrets:
  sonarr_api_key:
    file: ${SONARR_API_KEY_FILE:-/path/to/secret/sonarr_api_key}
```

Replace the host path or set `SONARR_API_KEY_FILE` to the path on the host. For Radarr, use `radarr_api_key` and `RADARR_API_KEY_FILE`. Give each additional key a distinct secret name and host path, as shown for `radarr_4k_api_key` in the recurring example.

## Point Renamarr to the mounted file

In `config.yml`, replace the instance's `api_key` with `api_key_file`. Use the path **inside the container**.

```yaml
sonarr:
  - name: tv
    url: https://sonarr.example.org
    api_key_file: /run/secrets/sonarr_api_key
    renamarr:
      enabled: true
```

Renamarr reads one UTF-8 key per file and trims surrounding whitespace. You can also use a regular file outside Docker. Relative paths resolve from the directory containing `config.yml`. [Restart Renamarr after rotating a key](index.md#startup-checks-and-key-rotation).
