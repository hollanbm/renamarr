# Local development

## Requirements

- [mise 2026.12.7 or newer](https://mise.jdx.dev/)
- A Docker-compatible runtime for building the container image (optional)
- Dependency locking is configured for macOS and Linux environments only

You will need to create `config.yml` in the `config/` folder in the root of the repo.

```shell
mise install

mise run sync

mise run check

mise run audit

mise run docker-build

uv run python src/main.py
```

## python-dotenv

Renamarr loads `.env.local` at startup when present.

The following variables are set in the included `.env.local`.

| Variable        | Value    | Purpose                                                       |
| --------------- | -------- | ------------------------------------------------------------- |
| `CONFIG_DIR`    | `./`     | Look for `config/config.yml` relative to the repository root. |
| `LOG_LEVEL`     | `DEBUG`  | Enables verbose local logging.                                |
| `LOG_DIR`       | `./logs` | Writes local log files to the repo-local `logs/` directory.   |
| `LOG_ROTATION`  | `00:00`  | Rotates log files daily at midnight.                          |
| `LOG_RETENTION` | `7 days` | Retains rotated log files for seven days.                     |

## direnv

```shell
direnv allow
```

The included `.envrc` sets the following variable.

| Variable      | Value                   | Purpose                                                     |
| ------------- | ----------------------- | ----------------------------------------------------------- |
| `BRANCH_NAME` | current git branch name | used for image tag when building with `docker-compose.yaml` |

## Documentation

Edit the Markdown under `docs/`. Use relative links to other Markdown files. The installation guides include the tracked files under `example/` at build time. Edit those files to change the examples.

| Task                    | Result                                                                                   |
| ----------------------- | ---------------------------------------------------------------------------------------- |
| `mise run docs`         | Serve the current checkout locally with live reload.                                     |
| `mise run docs-build`   | Check links and build release pages under `site/release/`.                               |
| `mise run docs-preview` | Build preview pages under `site/preview/` with the warning banner and indexing disabled. |
| `mise run docs-test`    | Build both channels and run the Playwright tests in headless Chromium.                   |

These tasks run Zensical in an isolated uv environment. Both local builds use your working tree. GitHub Actions builds release documentation from the latest stable release and preview documentation from `main`. Pull requests and prereleases run validation only.

The first browser test run downloads Chromium. The suite serves the site on a temporary loopback port and checks navigation, search, channel switching, indexing, theme persistence and copying examples. CI tests the assembled Pages site before upload. The application test suite runs separately and requires no browser.
