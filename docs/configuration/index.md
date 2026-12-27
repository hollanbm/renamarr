# Configuration

For your first run, follow the [installation guide](../getting-started/installation.md) to preview changes. The [examples](../examples/index.md) include complete setups for external scheduling, file logging and Docker secrets.

Renamarr reads `config/config.yml` relative to `CONFIG_DIR` at startup. The supplied Compose files mount it read-only at `/config/config.yml`. For [local development](../local-development/running-locally.md#python-dotenv), the repository root is the base directory.

## Connections

- [Instances](instances.md) — Add a Sonarr or Radarr library and give it a name and URL.
- [API keys](api-keys/index.md) — Choose one key source for each instance, including [Docker secrets](api-keys/docker-secrets.md) or [environment variables](api-keys/environment-variables.md).

## Jobs

Enable each job and choose what to rename in its [job options](instances.md#job-options).

- [Scheduling](scheduling.md) — Run once or repeat on an interval. Enabled jobs run at startup and repeat hourly by default.
- [Command polling](command-polling.md) — Set how often Renamarr checks a command and how long it waits for completion.

## Observability

- [Logging](logging/index.md) — Read scan results, choose an output format or save a log file for each instance.
- [OpenTelemetry](opentelemetry/index.md) — Connect Renamarr to your monitoring tools.
- [Metrics](opentelemetry/metrics.md) — Track scan times, failures and verified renames over time.
- [Traces](opentelemetry/traces.md) — See where one scan spent its time or which step failed.

## Full specification

Use the [full configuration specification](specification.md) to look up defaults, review environment variables or set up editor validation with the JSON Schema.
