# API keys

Renamarr 5.0.0 requires a nonempty `api_key` string directly in each Sonarr and Radarr instance, including disabled instances. Replace the placeholder with the key from that service's settings. This release supports inline keys only.

```yaml
sonarr:
  - name: tv
    url: https://sonarr.example.org
    api_key: not-a-real-api-key
    renamarr:
      enabled: true
```

Keep `config.yml` out of source control and restrict read access to the container user. The [Compose example](../getting-started/installation.md#docker-compose) mounts this file read-only.
