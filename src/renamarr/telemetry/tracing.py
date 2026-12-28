from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from time import perf_counter
from typing import Literal

from opentelemetry.trace import Span, StatusCode, Tracer

from renamarr.models.command import CommandName, CommandWait
from renamarr.models.media import FileRenameBatch, FolderRenameBatch, MediaItem
from renamarr.models.scan import ScanPhase, ScanResult, WorkSummary
from renamarr.telemetry.fields import TraceValues, operation_attributes, redact
from renamarr.telemetry.http import server_attributes, summarize_http
from renamarr.telemetry.logging import operational_attributes
from renamarr.telemetry.metrics import NOOP_METRICS, ScanMetrics


def set_outcome(span: Span, outcome: str) -> None:
    """Set the outcome and mark handled failures as errors."""
    span.set_attribute("renamarr.outcome", outcome)
    if outcome == "failed":
        span.set_status(StatusCode.ERROR)


def mark_exception(span: Span, error: Exception) -> None:
    """Record an error summary without serializing response bodies or headers."""
    span.set_attribute("error.type", type(error).__name__)
    if error.__cause__ is not None:
        message = getattr(error.__cause__, "reason", None)
    else:
        message = next(iter(error.args), None)
    if isinstance(message, str):
        span.set_attribute("exception.message", redact(message))
    set_outcome(span, "failed")


@dataclass(slots=True)
class Phase:
    """Share one phase result between tracing and metrics."""

    name: ScanPhase
    span: Span
    metrics: ScanMetrics
    outcome: str = "failed"

    def finish(self, outcome: str) -> None:
        """Share a known outcome with the span even when metrics are disabled."""
        self.outcome = outcome
        set_outcome(self.span, outcome)

    def record_discovery(self, count: int) -> None:
        """Record an empty library on the span without adding a counter point."""
        self.span.set_attribute("renamarr.items_found", count)
        if count:
            self.metrics.record_discovery(count)
            self.finish("success")

    def record_work(self, summary: WorkSummary) -> None:
        """Record rename totals, including partial failures and skipped work."""
        self.span.set_attributes(operational_attributes(summary.counters(self.name)))
        self.metrics.record_renames(self.name, summary)
        self.finish(summary.outcome)


@contextmanager
def phase_span(
    tracer: Tracer, phase: ScanPhase, metrics: ScanMetrics = NOOP_METRICS
) -> Generator[Phase]:
    """Measure one scan phase without recording raw exceptions."""
    with (
        operation_span(
            tracer, f"renamarr.{phase.value}", {"renamarr.phase": phase.value}
        ) as span,
        summarize_http(span),
    ):
        result = Phase(phase, span, metrics)
        started_at = perf_counter()
        try:
            yield result
        finally:
            metrics.record_phase(phase, perf_counter() - started_at, result.outcome)


@contextmanager
def item_span(
    tracer: Tracer,
    operation: Literal["file_preview", "file_verification", "folder_preview"],
    item: MediaItem,
) -> Generator[Span]:
    """Scope media details to this operation and its HTTP requests."""
    media: TraceValues = {
        "renamarr.media.id": item.id,
        "renamarr.media.title": redact(item.title),
        "renamarr.media.path": redact(item.path),
    }
    with (
        operation_attributes.set(media),
        operation_span(
            tracer,
            "renamarr.item",
            {"renamarr.operation": operation, **media, **server_attributes()},
        ) as span,
    ):
        yield span


@contextmanager
def batch_context(batch: FileRenameBatch | FolderRenameBatch) -> Generator[None]:
    """Share a batch's attributes with its submission, waits and status requests."""
    fields: TraceValues = {
        "renamarr.batch.item_count": len(batch.item_ids),
        "renamarr.batch.item_ids": batch.item_ids,
    }
    if isinstance(batch, FileRenameBatch):
        fields["renamarr.batch.file_ids"] = batch.file_ids
        fields["renamarr.batch.file_count"] = len(batch.file_ids)
        description = batch.description
    else:
        fields["renamarr.batch.root"] = redact(batch.root_folder_path)
        description = ", ".join(batch.titles)
    fields["renamarr.batch.description"] = redact(description)
    with operation_attributes.set(fields):
        yield


@contextmanager
def command_span(
    tracer: Tracer, command: CommandName, command_id: int, metrics: ScanMetrics
) -> Generator[CommandWait]:
    """Identify a command and its batch on both the wait and its HTTP polls."""
    fields: TraceValues = {
        **(operation_attributes.get() or {}),
        "renamarr.command": command,
        "renamarr.command_id": command_id,
    }
    with (
        operation_attributes.set(fields),
        operation_span(tracer, "renamarr.command.wait", fields) as span,
    ):
        wait = CommandWait(command)
        started_at = perf_counter()
        completed = False
        try:
            yield wait
            completed = True
            set_outcome(span, "success")
        finally:
            if completed or wait.failure_reason:
                metrics.record_wait(wait, perf_counter() - started_at)
            if wait.failure_reason:
                span.set_attribute("renamarr.failure_reason", wait.failure_reason)
            span.set_attribute("renamarr.poll_attempts", wait.attempts)


@contextmanager
def operation_span(
    tracer: Tracer, name: str, attributes: TraceValues
) -> Generator[Span]:
    """Capture failures without automatic exception events or stack traces."""
    with tracer.start_as_current_span(
        name,
        attributes=attributes,
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            yield span
        except Exception as error:
            mark_exception(span, error)
            raise


def record_scan(span: Span, result: ScanResult) -> None:
    """Attach the same totals to the root span and the final log event."""
    if span.is_recording():
        span.set_attributes(operational_attributes(result.counters()))
        set_outcome(span, "success" if result.successful else "failed")
