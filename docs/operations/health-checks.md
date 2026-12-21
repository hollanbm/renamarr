# Health checks

Run `docker compose ps` to see the container's health. Renamarr updates a heartbeat under `/tmp` while the scheduler is idle and from a background thread during each job.

The image checks the heartbeat every 30 seconds with a five-second timeout, a 30-second startup period and three retries.

- A healthy heartbeat means the application is updating it. A stuck job can still have a healthy heartbeat. Check the [logs](../configuration/logging/index.md) for completed runs.
- An unhealthy status alone does not cause Docker Compose's restart policy to restart a running container. Check that `/tmp` is writable.
- An [externally scheduled run](../getting-started/external-scheduler.md) may finish before Docker checks its health. Use the process status and logs for these runs.
