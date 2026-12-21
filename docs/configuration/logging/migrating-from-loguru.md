# Migrating from Loguru

**Most users don’t need to do anything.** Renamarr now uses structlog. Plaintext is still the default, and your existing `log_to_file` settings, log directories, and active filenames stay the same.

- **If you set `LOG_LEVEL` to `TRACE` or `SUCCESS`**, switch to `DEBUG` or `INFO`, respectively, before upgrading. Renamarr won’t start with an unsupported level. You can remove any `LOGURU_*` variables.
- **If you set `LOG_ROTATION` or `LOG_RETENTION`**, remove them to clear the startup warning. Renamarr ignores both settings. Files now [rotate at midnight](file-logging.md#rotation) and Renamarr keeps seven backups per instance by default. Set `LOG_BACKUP_COUNT` only if you want a different number. Older Loguru archives may need manual cleanup.
- **If you parse logs or use log-based alerts**, check for assumptions about the old plaintext layout or uppercase level names. Use the [scan totals](output-formats.md#scan-totals) to track outcomes directly.

After changing environment variables, recreate the container with `docker compose up -d --force-recreate`. Check `docker compose logs renamarr` for startup warnings and verify that your parser reads the next [scan summary](index.md#read-a-scan-summary).
