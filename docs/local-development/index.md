# Local development

Run the commands below from the repository root. You can run the tests and work on the documentation without configuring Sonarr or Radarr.

| Goal                                                        | Guide                                             |
| ----------------------------------------------------------- | ------------------------------------------------- |
| Configure a development instance or build a container image | [Running locally](running-locally.md)             |
| Check changes to spans, logs and metrics                    | [Reviewing telemetry](reviewing-telemetry.md)     |
| Edit pages, navigation and examples                         | [Writing documentation](writing-documentation.md) |
| Run browser tests or review screenshot changes              | [Testing the site](testing-the-site.md)           |

## Requirements

Use macOS or Linux, the two platforms covered by the dependency lock. Install [mise](https://mise.jdx.dev/) at or above the `min_version` in `mise.toml`. You only need a Docker-compatible runtime to build or run the container.

Install the project's tools, then use uv through the `sync` task to install development and test dependencies.

```shell
mise install
mise run sync
```

## Run checks

| Command          | What it checks                                                                            |
| ---------------- | ----------------------------------------------------------------------------------------- |
| `mise run test`  | Application tests with line and branch coverage                                           |
| `mise run check` | All pre-commit hooks across the repository, including application and documentation tests |
| `mise run audit` | Locked Python dependencies for known vulnerabilities                                      |

The application test suite requires 100% coverage with branch tracking enabled. It writes reports to `coverage.xml` and `htmlcov/`.

## Local environment

- <span id="python-dotenv">[python-dotenv](running-locally.md#python-dotenv)</span> loads the local configuration path and logging defaults from `.env.local`.
- <span id="direnv">[direnv](running-locally.md#direnv)</span> sets a branch-specific image tag for local Docker builds.

## Documentation

Use `mise run docs` for [live preview](writing-documentation.md#preview-and-build) while editing.

- <span id="testing-the-site">[Testing the site](testing-the-site.md)</span> covers both release and preview builds, browser checks and failure reports.
- <span id="reviewing-visual-changes">[Reviewing visual changes](testing-the-site.md#reviewing-visual-changes)</span> explains how to inspect screenshot differences and update the affected baselines.
