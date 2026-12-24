# Examples

Choose one setup and save its `config.yml` and `docker-compose.yml` in the same directory. Each example includes one Sonarr instance and one Radarr instance. If you use just one service, remove the other service's block from `config.yml`.

| What you want to do                                        | Example                                                  |
| ---------------------------------------------------------- | -------------------------------------------------------- |
| Preview changes every hour and see results in the terminal | [Basic installation](../getting-started/installation.md) |
| Start each run from cron or another scheduler              | [Run once](external-scheduler.md)                        |
| Keep a separate log file for each library on the host      | [Save logs to disk](file-logging.md)                     |
| Read API keys from mounted files                           | [Use Docker secrets](docker-secrets.md)                  |

Every example starts with [dry runs](../getting-started/installation.md#how-dry-runs-work) enabled. Pull the image shown in the example before starting the container. Older images can ignore `RENAMARR_DRY_RUN` and rename files immediately.

See the [full configuration specification](../configuration/specification.md) for every option, its default and the JSON Schema for editors.
