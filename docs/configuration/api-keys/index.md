# API keys

Choose **one API key source per instance** in `config.yml`, including disabled instances. Set either `api_key` or `api_key_file`. Each Sonarr or Radarr instance can use its own source.

| Source                                            | Entry in `config.yml`                       | Where the key lives              |
| ------------------------------------------------- | ------------------------------------------- | -------------------------------- |
| [Docker secrets](docker-secrets.md)               | `api_key_file: /run/secrets/sonarr_api_key` | A file that Renamarr can read    |
| [Environment variables](environment-variables.md) | `api_key: ${RADARR_API_KEY}`                | The Renamarr process environment |
| Inline key                                        | `api_key: not-a-real-api-key`               | The configuration file itself    |

Keep inline keys out of shared or version-controlled files. Only instances using `api_key_file` need a key file.

## Mix key sources

This example uses a Docker secret for Sonarr and an environment variable for Radarr. Remove any instances you don't use.

```yaml
sonarr:
  - name: tv
    url: https://sonarr.example.org
    api_key_file: /run/secrets/sonarr_api_key
    renamarr:
      enabled: true
radarr:
  - name: movies
    url: https://radarr.example.org
    api_key: ${RADARR_API_KEY}
    renamarr:
      enabled: true
```

## Docker secrets

1. <span id="create-the-key-file">[Create the key file](docker-secrets.md#create-the-key-file)</span> on the host with one key per file.
2. <span id="mount-the-secret">[Mount the secret](docker-secrets.md#mount-the-secret)</span> and use its path inside the container for `api_key_file`.

## Environment variables

[Pass the variable to Renamarr](environment-variables.md) through the Compose service's `environment` section. Use the variable name in `config.yml` as shown above.

## Startup checks and key rotation

Renamarr loads all keys before running any jobs. It exits with status 1 if a variable is missing, a file cannot be read, or a key is blank or spans multiple lines. A problem with a disabled instance also stops startup.

After rotating a key, recreate the container with `docker compose up -d --force-recreate` or start a fresh [external scheduler run](../../getting-started/external-scheduler.md#run-once).
