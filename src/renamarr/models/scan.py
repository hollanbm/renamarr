from dataclasses import dataclass
from enum import StrEnum
from typing import Literal


class ScanPhase(StrEnum):
    """A phase of the Renamarr workflow."""

    ANALYSIS = "analysis"
    DISCOVERY = "discovery"
    FILE_RENAMES = "file_renames"
    FOLDER_RENAMES = "folder_renames"


@dataclass(frozen=True, slots=True)
class WorkSummary:
    """Per-work-unit outcome counts for a workflow phase."""

    success: int = 0
    failed: int = 0
    skipped: int = 0
    planned: int = 0

    @property
    def outcome(self) -> Literal["failed", "planned", "success", "skipped"]:
        """Summarize a phase, giving partial failures priority over completed work."""
        if self.failed:
            return "failed"
        if self.planned:
            return "planned"
        if self.success:
            return "success"
        return "skipped"

    def counters(self, phase: ScanPhase) -> dict[str, int]:
        """Return the phase counters used by logs and traces."""
        return {
            f"{phase.value}_success": self.success,
            f"{phase.value}_failed": self.failed,
            f"{phase.value}_skipped": self.skipped,
            f"{phase.value}_planned": self.planned,
        }


@dataclass(frozen=True, slots=True)
class ScanFailure:
    """An expected failure encountered during a scan."""

    phase: ScanPhase
    item_ids: tuple[int, ...]
    message: str


@dataclass(frozen=True, slots=True)
class ScanResult:
    """The structured result of a Renamarr scan."""

    items_found: int
    analysis: WorkSummary
    file_renames: WorkSummary
    folder_renames: WorkSummary
    failures: tuple[ScanFailure, ...]
    dry_run: bool = False

    def counters(self) -> dict[str, int]:
        """Return operational totals without individual failure details."""
        return {
            "dry_run": self.dry_run,
            "items_found": self.items_found,
            "failure_count": len(self.failures),
            **self.analysis.counters(ScanPhase.ANALYSIS),
            **self.file_renames.counters(ScanPhase.FILE_RENAMES),
            **self.folder_renames.counters(ScanPhase.FOLDER_RENAMES),
        }

    @property
    def successful(self) -> bool:
        """Return whether the scan completed without failed work."""
        return (
            self.items_found > 0
            and not self.failures
            and self.analysis.failed == 0
            and self.file_renames.failed == 0
            and self.folder_renames.failed == 0
        )
