from opentelemetry.metrics import Meter, NoOpMeter

from renamarr.models.command import CommandWait
from renamarr.models.scan import ScanPhase, WorkSummary
from renamarr.telemetry.fields import redact


class WorkflowMetrics:
    """Instruments shared across all jobs in the application lifetime."""

    def __init__(self, meter: Meter) -> None:
        self.scans = meter.create_counter("renamarr.scan.count", unit="{scan}")
        self.scan_duration = meter.create_histogram("renamarr.scan.duration", unit="s")
        self.phase_duration = meter.create_histogram(
            "renamarr.phase.duration", unit="s"
        )
        self.discovered = meter.create_counter(
            "renamarr.media.discovered", unit="{item}"
        )
        self.renamed_items = meter.create_counter(
            "renamarr.rename.items", unit="{item}"
        )
        self.planned_files = meter.create_counter(
            "renamarr.rename.files.planned", unit="{file}"
        )
        self.planned_folders = meter.create_counter(
            "renamarr.rename.folders.planned", unit="{folder}"
        )
        self.verified_files = meter.create_counter(
            "renamarr.rename.files.verified", unit="{file}"
        )
        self.wait_duration = meter.create_histogram(
            "renamarr.command.wait.duration", unit="s"
        )
        self.polls = meter.create_counter("renamarr.command.polls", unit="{poll}")


class ScanMetrics:
    """Record work with only the dimensions approved for each instrument."""

    def __init__(
        self, instruments: WorkflowMetrics, service: str, instance: str, dry_run: bool
    ) -> None:
        self._instruments = instruments
        self._identity = {
            "renamarr.service": service,
            "renamarr.instance": redact(instance),
        }
        self.attributes: dict[str, str | bool] = {
            **self._identity,
            "renamarr.dry_run": dry_run,
        }

    def record_scan(self, seconds: float, successful: bool) -> None:
        """Count a job once, including setup, cleanup and any failure."""
        attributes = {
            **self.attributes,
            "renamarr.outcome": "success" if successful else "failed",
        }
        self._instruments.scans.add(1, attributes)
        self._instruments.scan_duration.record(seconds, attributes)

    def record_phase(self, phase: ScanPhase, seconds: float, outcome: str) -> None:
        """Measure an entered phase even if it failed or skipped work."""
        self._instruments.phase_duration.record(
            seconds,
            {
                **self.attributes,
                "renamarr.phase": phase.value,
                "renamarr.outcome": outcome,
            },
        )

    def record_discovery(self, count: int) -> None:
        """Count observations before any subsequent rename failures."""
        self._instruments.discovered.add(count, self.attributes)

    def record_renames(self, phase: ScanPhase, summary: WorkSummary) -> None:
        """Keep item outcomes separate from file and folder proposals."""
        for outcome, count in (
            ("success", summary.success),
            ("failed", summary.failed),
            ("skipped", summary.skipped),
        ):
            if count:
                self._instruments.renamed_items.add(
                    count,
                    {
                        **self.attributes,
                        "renamarr.phase": phase.value,
                        "renamarr.outcome": outcome,
                    },
                )
        if summary.planned:
            counter = (
                self._instruments.planned_files
                if phase is ScanPhase.FILE_RENAMES
                else self._instruments.planned_folders
            )
            counter.add(summary.planned, self._identity)

    def record_verified_files(self, file_ids: tuple[int, ...]) -> None:
        """Count distinct original candidates after successful verification."""
        self._instruments.verified_files.add(len(set(file_ids)), self._identity)

    def record_wait(self, wait: CommandWait, seconds: float) -> None:
        """Record elapsed time and all attempted polls under the same outcome."""
        attributes = {
            **self._identity,
            "renamarr.command": wait.command,
            "renamarr.outcome": "failed" if wait.failure_reason else "success",
        }
        if wait.failure_reason:
            attributes["renamarr.failure_reason"] = wait.failure_reason
        self._instruments.wait_duration.record(seconds, attributes)
        self._instruments.polls.add(wait.attempts, attributes)


NOOP_METRICS = ScanMetrics(WorkflowMetrics(NoOpMeter("renamarr")), "", "", False)
