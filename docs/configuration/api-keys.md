# API keys

Choose **one API key source per instance** in `config.yml`, including disabled instances. You can run Sonarr alone, Radarr alone, or both. Each instance can use a different source, even when you run multiple instances of the same service.

| Source                                  | Example entry in `config.yml`               |
| --------------------------------------- | ------------------------------------------- |
| Inline key                              | `api_key: not-a-real-api-key`               |
| Environment variable                    | `api_key: ${RADARR_API_KEY}`                |
| File, including a mounted Docker secret | `api_key_file: /run/secrets/sonarr_api_key` |

Only instances using `api_key_file` need a key file. Set either `api_key` or `api_key_file` on each instance. Keep inline keys out of shared configuration files.

In this example, Sonarr reads a Docker secret and Radarr reads an environment variable. The only key file you need is `sonarr_api_key`.

```yaml
sonarr:
  - name: tv
    url: https://sonarr.tld:8989
    api_key_file: /run/secrets/sonarr_api_key
    renamarr:
      enabled: true
radarr:
  - name: movies
    url: https://radarr.tld:7878
    api_key: ${RADARR_API_KEY}
    renamarr:
      enabled: true
```

Renamarr checks all keys before running any jobs. It exits with status 1 if a variable is missing, a file cannot be read, or a key is blank or spans multiple lines. Keys are loaded once at startup. After rotating a key, recreate the container with `docker compose up -d --force-recreate` or start a fresh external scheduler run.

## Docker secrets

### Create the key file

Replace `/path/to/secret` with an existing directory outside version control. For Radarr, use `radarr_api_key` as the filename. Run this in Bash or Zsh, then paste your key and press Enter. Your input stays hidden.

```bash
(umask 077; set -C; read -rs key && echo "${key:?}" > "/path/to/secret/sonarr_api_key")
```

Only the file owner can read the new file. Set the Compose service's `user` to the owner's UID and GID, or grant the container user (default `65532:65532`) read access.

### Mount the secret

2. In the [recurring](../getting-started/installation.md#docker-compose) or [external scheduler](../getting-started/external-scheduler.md#docker-compose) Compose file, uncomment the `secrets` heading under `services.renamarr` and the top-level `secrets` heading. Uncomment only the matching secret in each section. For the example above, enable `sonarr_api_key` and leave the Radarr secrets commented out.

3. Replace the matching host path (`/path/to/secret/sonarr_api_key` or `/path/to/secret/radarr_api_key`) with the path to your file. You can also set the corresponding Compose variable, `SONARR_API_KEY_FILE` or `RADARR_API_KEY_FILE`, to override the host path.

4. In `config.yml`, replace that instance's `api_key` with `api_key_file` and the mounted path inside the container, such as `/run/secrets/sonarr_api_key`.

For additional file-based keys, give each secret a distinct name and host path, as shown for `radarr_4k_api_key` in the recurring example.

[File-backed Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/) work with `read_only: true` and keep key values out of the container environment. Renamarr trims surrounding whitespace from the file contents. Relative `api_key_file` paths resolve from the directory containing `config.yml`.

## Environment variables

To keep API keys out of source control, store them in a local [Docker Compose `.env` file](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/#env-file) next to your Compose file.

For the example above, only Radarr needs an environment variable. Replace the placeholder in `.env` with your Radarr API key.

```dotenv
RADARR_API_KEY=replace-with-your-radarr-api-key
```

Pass the variable to Renamarr through the service's `environment` section in your Compose file.

```yaml
services:
  renamarr:
    environment:
      RADARR_API_KEY: ${RADARR_API_KEY:?Set RADARR_API_KEY}
```

In `config.yml`, use `api_key: ${RADARR_API_KEY}`. Both `$NAME` and `${NAME}` work as the entire value. When running outside Docker, set the variables in Renamarr's process environment.

The `.env` file contains plaintext keys. Restrict access to it and keep keys out of the tracked `.env.local` file. To keep keys out of the container environment too, use [Docker secrets](#docker-secrets).
