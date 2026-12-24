# Environment variables

Use `api_key` with a variable reference to keep the key out of `config.yml`. Renamarr accepts `$NAME` or `${NAME}` as the entire value. When running outside Docker, set the variable in Renamarr's process environment and skip to [Configure the instance](#configure-the-instance).

## Set the value for Compose

Set `RADARR_API_KEY` in your shell or in a local [Docker Compose `.env` file](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/#env-file) next to your Compose file.

```dotenv
RADARR_API_KEY=replace-with-your-radarr-api-key
```

> **The `.env` file contains plaintext keys.** Restrict access and keep it out of version control. This repository tracks `.env.local`, so keep keys out of that file too. Use [Docker secrets](docker-secrets.md) to keep keys out of the container environment.

## Pass the variable to Renamarr

The Compose file needs to pass the variable into the container. This example stops Compose with a message if `RADARR_API_KEY` is empty or missing.

```yaml
services:
  renamarr:
    container_name: renamarr
    environment:
      RADARR_API_KEY: ${RADARR_API_KEY:?Set RADARR_API_KEY}
```

## Configure the instance

Reference the same variable in `config.yml`. For additional instances, use a distinct variable for each key and pass each variable through Compose.

```yaml
radarr:
  - name: movies
    url: https://radarr.example.org
    api_key: ${RADARR_API_KEY}
    renamarr:
      enabled: true
```

Renamarr reads the variable [at startup](index.md#startup-checks-and-key-rotation). After changing the key, recreate the container or start a new one-off run.
