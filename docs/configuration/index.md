# Configuration

Renamarr reads `config/config.yml` relative to `CONFIG_DIR` at startup. The supplied Compose files mount it read-only at `/config/config.yml`. For [local development](../local-development/running-locally.md#python-dotenv), the repository root is the base directory.

Start with one instance and add only the options you need. Replace the example URL and key before starting the container.

```yaml
sonarr:
  - name: tv
    url: https://sonarr.example.org
    api_key: not-a-real-api-key
    renamarr:
      enabled: true
```

| Section                                 | What you can configure                                         |
| --------------------------------------- | -------------------------------------------------------------- |
| [Full specification](specification.md)  | Annotated YAML, editor schema and environment variables        |
| [Instances](instances.md)               | Sonarr and Radarr connections, enabled jobs and rename options |
| [API keys](api-keys/index.md)           | Authentication for each instance                               |
| [Scheduling](scheduling.md)             | Recurring intervals and one-off jobs                           |
| [Command polling](command-polling.md)   | How long to wait for each service command                      |
| [Logging](logging/index.md)             | Log levels, file locations, rotation and retention             |
| [OpenTelemetry](opentelemetry/index.md) | Optional OTLP log export, tracing and correlation              |

See [Examples](../examples/index.md) for complete configuration and Compose files for recurring jobs, external scheduling, file logging and Docker secrets.
