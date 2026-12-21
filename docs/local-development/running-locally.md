# Running locally

After [installing the development tools](index.md#requirements), run Renamarr from the repository root so it can load the included `.env.local` file.

## Configure an instance

1. Use `example/config.yml.example` as a starting point for `config/config.yml`. Keep only the [instances](../configuration/instances.md) you want to run.
2. Set each service URL and [API key](../configuration/api-keys/index.md). Use a local key file or a variable in your shell. The repository tracks `.env.local`, so keep credentials out of it.
3. For a single run, [disable scheduling](../configuration/scheduling.md#run-once) on every enabled instance.

> **Enabled jobs run immediately.** Check the service's naming rules and the target library before starting Renamarr. A single run can rename files and folders.

```shell
uv run python src/main.py
```

Check the [scan summary](../configuration/logging/index.md#read-a-scan-summary) in the terminal. Restart the process after editing `config/config.yml`.

## python-dotenv

Renamarr loads `.env.local` at startup when present. The tracked file supplies these defaults.

| Variable           | Value    | Purpose                                                                                     |
| ------------------ | -------- | ------------------------------------------------------------------------------------------- |
| `CONFIG_DIR`       | `./`     | Look for `config/config.yml` relative to the repository root.                               |
| `LOG_LEVEL`        | `DEBUG`  | Enables verbose local logging.                                                              |
| `LOG_DIR`          | `./logs` | Writes local log files to the repo-local `logs/` directory.                                 |
| `LOG_BACKUP_COUNT` | `7`      | Keeps seven rotated files per instance. Rotation follows midnight in `TZ` (UTC by default). |

## Build a container image

The repository's `docker-compose.yaml` builds the local checkout. Run the following command to build the image without starting a scan.

```shell
mise run docker-build
```

Compose tags the image as `renamarr:local` when `BRANCH_NAME` is unset or empty.

### direnv

To tag the image with your Git branch, review the repository's `.envrc` and enable it in a shell with direnv integration before building.

```shell
direnv allow
```

The file sets `BRANCH_NAME` to the current branch name in lowercase with slashes replaced by hyphens. For example, `feature/Logs` produces `renamarr:feature-logs`.
