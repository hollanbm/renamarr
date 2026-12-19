from collections.abc import Generator
from contextlib import contextmanager
from typing import Literal

from opentelemetry.trace import Span, StatusCode, Tracer

from renamarr.models.media import MediaItem
from renamarr.models.scan import ScanPhase, ScanResult, WorkSummary
from renamarr.telemetry.fields import redact
from renamarr.telemetry.http import media_attributes, server_attributes, summarize_http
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
    with (
        operation_span(
            tracer, f"renamarr.{phase.value}", {"renamarr.phase": phase.value}
        ) as span,
        summarize_http(span),
    ):
        yield span


@contextmanager
def item_span(
    tracer: Tracer,
    operation: Literal["file_preview", "file_verification", "folder_preview"],
    item: MediaItem,
) -> Generator[Span]:
    """Scope media details to this operation and its HTTP requests."""
    media = {
        "renamarr.media.title": redact(item.title),
        "renamarr.media.path": redact(item.path),
    }
    with (
        media_attributes.set(media),
        operation_span(
            tracer,
            "renamarr.item",
            {"renamarr.operation": operation, **media, **server_attributes()},
        ) as span,
    ):
        yield span


@contextmanager
def operation_span(
    tracer: Tracer, name: str, attributes: dict[str, str]
) -> Generator[Span]:
    """Record failures without including exception messages or stack traces."""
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
