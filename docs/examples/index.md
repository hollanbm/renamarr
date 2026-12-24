# Examples

Choose one setup and save its `config.yml` and `docker-compose.yml` in the same directory. Each example includes one Sonarr instance and one Radarr instance. If you use just one service, remove the other service's block from `config.yml`.

| What you want to do                                        | Example                                                  |
| ---------------------------------------------------------- | -------------------------------------------------------- |
| Preview changes every hour and see results in the terminal | [Basic installation](../getting-started/installation.md) |
| Start each run from cron or another scheduler              | [Run once](external-scheduler.md)                        |
| Keep a separate log file for each library on the host      | [Save logs to disk](file-logging.md)                     |
| Read API keys from mounted files                           | [Use Docker secrets](docker-secrets.md)                  |

Every example starts with [dry runs](../getting-started/installation.md#how-dry-runs-work) enabled. **Version 5.1.0 ignores this setting.** Use a build that supports dry runs before starting the container.

See the [full configuration specification](../configuration/specification.md) for every option, its default and the JSON Schema for editors.

## Combine examples

Keep one `renamarr` service in Compose. To add file logging to the Docker secrets example, set `log_to_file: true` under each instance's `renamarr` section and add `./logs:/logs:rw` to the existing `volumes` list. Make sure the container user can read the secrets and write to the log directory.
