# Schedule runs with cron

Use this setup when cron or another scheduler controls when Renamarr starts. Each enabled instance runs once, then the container exits.

## config.yml

Replace the URLs and API key placeholders. Remove any unused service. Set `schedule.enabled` to `false` for every job. One recurring job keeps the process running.

```yaml
--8<-- "external-scheduler/config.yml.example"
```

## docker-compose.yml

Keep automatic restarts disabled so Docker leaves the job stopped after it finishes.

```yaml
--8<-- "external-scheduler/docker-compose.yml"
```

## Try one run

Use an image with [dry-run support](../getting-started/installation.md#how-dry-runs-work). **5.1.0 ignores the flag.** Run this command in the directory containing both files.

```shell
docker compose run --rm renamarr
```

Check for `Dry run complete` for each library.

## Schedule a nightly preview

This crontab entry runs at 02:00 each day. Replace `/opt/renamarr` with the directory containing both files. The account running cron needs access to Docker.

```text
0 2 * * * cd /opt/renamarr && docker compose run --rm renamarr
```

Keep the dry-run flag enabled until you have reviewed the results. See the [external scheduler guide](../getting-started/external-scheduler.md#run-once) to enable live changes.
