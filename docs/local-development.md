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

| Variable           | Value    | Purpose                                                                                     |
| ------------------ | -------- | ------------------------------------------------------------------------------------------- |
| `CONFIG_DIR`       | `./`     | Look for `config/config.yml` relative to the repository root.                               |
| `LOG_LEVEL`        | `DEBUG`  | Enables verbose local logging.                                                              |
| `LOG_DIR`          | `./logs` | Writes local log files to the repo-local `logs/` directory.                                 |
| `LOG_BACKUP_COUNT` | `7`      | Keeps seven rotated files per instance. Rotation follows midnight in `TZ` (UTC by default). |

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
| `mise run docs-test`    | Build both channels and run Playwright in Chromium, Firefox and WebKit.                  |

These tasks run Zensical in an isolated uv environment. Both local builds use your working tree. Pull requests and prereleases run validation only.

GitHub Pages publication starts with the first stable release that includes `scripts/build-docs.sh`. Until then, pushes to `main` build and test both channels from the same checkout without publishing. After launch, pushes to `main` and stable releases publish both channels together. Release documentation comes from the latest stable tag and preview documentation comes from `main`.

### Testing the site

Pre-commit runs `mise run docs-test` when you stage changes under `docs/`, `example/`, `overrides/` or `tests/docs/`, or edit `zensical.toml` or `scripts/build-docs.sh`.

The first test run downloads the three browsers. Each of three pytest workers serves a copy of the site on a temporary loopback port. Browser tests use fresh contexts and block external requests. No running Renamarr instance or credentials are needed. The application tests run separately.

The suite checks links, anchors, navigation, search indexes, channel switches and metadata across both builds. It exercises keyboard and pointer interactions and checks overflow at desktop, tablet and phone widths in all three engines. Chromium also checks clipboard contents, runs automated accessibility checks in both themes and compares screenshots of the preview home and Instances pages.

After building both channels, you can rerun a single flow with the test name and browser of your choice.

```shell
uv run --locked --isolated --only-group docs-test pytest tests/docs -k keyboard --browser firefox
```

CI tests the assembled site before uploading it to Pages. It sends the Playwright JUnit report to Codecov Test Analytics even when tests fail. These results do not affect Python code coverage.

Find the report at `output/playwright/junit.xml` or download the `docs-tests` artifact from the workflow run within seven days. Failed browser tests retain traces, videos and screenshots. To inspect a trace, run `uv run --locked --isolated --only-group docs-test playwright show-trace` and open the corresponding `trace.zip`.

### Reviewing visual changes

Keep `tests/docs/snapshots/` in Git. Its four PNGs define the expected Chromium layouts for the desktop home page and mobile Instances page in light and dark modes. Local tests and CI compare against the same files. Generated reports, screenshots and traces belong in `output/playwright/`, which Git ignores.

On failure, compare `expected.png`, `actual.png` and `difference.png` under `output/playwright/results/` before updating anything. A new navigation link can shift the home page sidebar even when the page text stays the same. If the change is unexpected, investigate the layout first. If only CI fails, compare its artifacts and try reproducing with the same operating system and browser version as CI.

Snapshots use bundled Roboto, hide the platform scrollbar and replace the changing preview revision. The check compares average colors in 8 × 8 pixel tiles. It flags a change when more than 0.25% of tiles differ by more than 24 in any RGB channel.

For an intentional change, rebuild the preview and regenerate only the affected baselines. This example updates both home page themes. Replace `home` with `instances` for the mobile page.

```shell
mise run docs-preview
UPDATE_DOCS_SNAPSHOTS=1 uv run --locked --isolated --only-group docs-test pytest tests/docs/test_docs_visual.py -k home --browser chromium
```

Review each changed PNG, then run `mise run docs-test` with `UPDATE_DOCS_SNAPSHOTS` unset. The update command overwrites the selected baselines before comparing them, so a passing update alone cannot validate the change. Commit the reviewed PNGs alongside the change that caused them. CI never updates the references.
