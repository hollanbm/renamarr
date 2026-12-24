# Renamarr

[![codecov](https://codecov.io/gh/hollanbm/renamarr/graph/badge.svg)](https://codecov.io/gh/hollanbm/renamarr)

Renamarr keeps existing series and movies in sync with your Sonarr and Radarr naming rules. It can refresh media information after transcoding, rename files and folders, and verify the results across multiple instances.

You can also [browse the guides in this repository](docs/index.md).

**[Release documentation](https://hollanbm.github.io/renamarr/)** · [Preview for main](https://hollanbm.github.io/renamarr/preview/) · [Configuration](https://hollanbm.github.io/renamarr/configuration/) · [Troubleshooting](https://hollanbm.github.io/renamarr/operations/troubleshooting/)

## Quick start with Docker

> **5.1.0 ignores `RENAMARR_DRY_RUN` and can rename files immediately.** Dry-run support targets 5.2.0. While that release is pending, use a build that includes this feature.

1. Follow the [starter guide](docs/getting-started/installation.md) and save the [configuration](example/config.yml.example) and [Compose file](example/docker-compose.yml) as `config.yml` and `docker-compose.yml` in the same directory.
2. Remove unused instances, supply your service URLs and [API keys](docs/configuration/api-keys/index.md), and keep `RENAMARR_DRY_RUN: "true"`.
3. Run `docker compose up -d` and review `docker compose logs -f renamarr`. Set the flag to `"false"` and recreate the container only when ready to apply changes.

Jobs repeat hourly by default. You can [change the interval](https://hollanbm.github.io/renamarr/configuration/scheduling/) or use a complete example for [external scheduling](example/external-scheduler/), [file logging](example/file-logging/) or [Docker secrets](example/docker-secrets/).

## Contributing

See [local development](docs/local-development/index.md) for setup and testing. Edit the [documentation](docs/local-development/writing-documentation.md) alongside your changes. Run `mise run docs` to preview them and `mise run docs-test` to check both channels in Playwright.
