# Renamarr

[![codecov](https://codecov.io/gh/hollanbm/renamarr/graph/badge.svg)](https://codecov.io/gh/hollanbm/renamarr)

Renamarr keeps existing series and movies in sync with your Sonarr and Radarr naming rules. It can refresh media information after transcoding, rename files and folders, and verify the results across multiple instances.

You can also [browse the guides in this repository](docs/index.md).

**[Release documentation](https://hollanbm.github.io/renamarr/docs/)** · [Preview for main](https://hollanbm.github.io/renamarr/docs/main/) · [Archive](https://hollanbm.github.io/renamarr/docs/archive/) · [Configuration](https://hollanbm.github.io/renamarr/docs/configuration/) · [Troubleshooting](https://hollanbm.github.io/renamarr/docs/operations/troubleshooting/)

## Quick start with Docker

1. Follow the [starter guide](docs/getting-started/installation.md) and save the [configuration](example/config.yml.example) and [Compose file](example/docker-compose.yml) as `config.yml` and `docker-compose.yml` in the same directory.
2. Remove unused instances, supply your service URLs and [API keys](docs/configuration/api-keys/index.md), and keep `RENAMARR_DRY_RUN: "true"`.
3. Start Renamarr with `docker compose up -d`. Review the proposed renames with `docker compose logs -f renamarr`.
4. Set the flag to `"false"` and recreate the container only when ready to apply changes.

Jobs repeat hourly by default. You can [change the interval](https://hollanbm.github.io/renamarr/docs/configuration/scheduling/) or use a complete example for [external scheduling](example/external-scheduler/), [file logging](example/file-logging/) or [Docker secrets](example/docker-secrets/).

## Contributing

See [local development](docs/local-development/index.md) for setup and testing. Edit the [documentation](docs/local-development/writing-documentation.md) alongside your changes. Run `mise run docs` to preview them and `mise run docs-test` to check both channels in Playwright.
