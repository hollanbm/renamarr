# Scheduling

Every enabled job runs at startup. The process stays alive as long as any job has a recurring schedule. To exit after the initial run, disable scheduling on every enabled job.

Renamarr rejects configurations that contain `renamarr.hourly_job`. Move its value to `renamarr.schedule.enabled`. If both settings are present, keep `schedule.enabled` and remove `hourly_job`.

## Set an interval

This example runs a job every 90 minutes. Place the `renamarr` mapping inside a Sonarr or Radarr instance.

```yaml
renamarr:
  enabled: true
  schedule:
    enabled: true
    interval:
      hours: 1
      minutes: 30
```

| Field under `renamarr.schedule` | Type                 | Default |
| ------------------------------- | -------------------- | ------- |
| `enabled`                       | Boolean              | `true`  |
| `interval.days`                 | Non-negative integer | `0`     |
| `interval.hours`                | Non-negative integer | `0`     |
| `interval.minutes`              | Non-negative integer | `0`     |

An omitted or empty `interval` defaults to **one hour**. When you supply an interval, omitted components count as zero. The combined interval cannot exceed 30 days. Zero is valid only when scheduling is disabled.

## Run once

```yaml
renamarr:
  enabled: true
  schedule:
    enabled: false
```

See [external scheduling](../getting-started/external-scheduler.md) for the matching Compose settings.
