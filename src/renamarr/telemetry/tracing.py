from collections.abc import Generator
from contextlib import contextmanager

from opentelemetry.trace import Span, StatusCode, Tracer

from renamarr.models.scan import ScanPhase, ScanResult, WorkSummary
from renamarr.telemetry.logging import operational_attributes


def set_outcome(span: Span, outcome: str) -> None:
    """Mark handled failures without attaching exception text to the span."""
    span.set_attribute("renamarr.outcome", outcome)
    if outcome == "failed":
        span.set_status(StatusCode.ERROR)


def mark_exception(span: Span, error: Exception) -> None:
    """Report only the exception type to avoid exposing request or media details."""
    span.set_attribute("error.type", type(error).__name__)
    set_outcome(span, "failed")


@contextmanager
def phase_span(tracer: Tracer, phase: ScanPhase) -> Generator[Span]:
    """Measure one scan phase without recording raw exceptions."""
    with tracer.start_as_current_span(
        f"renamarr.{phase.value}",
        attributes={"renamarr.phase": phase.value},
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            yield span
        except Exception as error:
            mark_exception(span, error)
            raise


def record_work(span: Span, phase: ScanPhase, summary: WorkSummary) -> None:
    """Record per-phase counts, including partial failures and skipped work."""
    span.set_attributes(operational_attributes(summary.counters(phase)))
    set_outcome(
        span,
        "failed" if summary.failed else "success" if summary.success else "skipped",
    )


def record_scan(span: Span, result: ScanResult) -> None:
    """Attach the same totals to the root span and the final log event."""
    if span.is_recording():
        span.set_attributes(operational_attributes(result.counters()))
        set_outcome(span, "success" if result.successful else "failed")
