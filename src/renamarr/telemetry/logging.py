import logging
from collections.abc import Mapping

from opentelemetry.logs import Logger, SeverityNumber
from opentelemetry.trace import format_span_id, format_trace_id, get_current_span
from structlog.typing import EventDict, WrappedLogger

from renamarr.telemetry.fields import redact

_SEVERITY = {
    logging.DEBUG: SeverityNumber.DEBUG,
    logging.INFO: SeverityNumber.INFO,
    logging.WARNING: SeverityNumber.WARN,
    logging.ERROR: SeverityNumber.ERROR,
    logging.CRITICAL: SeverityNumber.FATAL,
}
_FIELDS = {
    key: f"renamarr.{key}"
    for key in (
        "service",
        "instance",
        "phase",
        "dry_run",
        "items_found",
        "failure_count",
        "file_count",
    )
}
_FIELDS.update(
    {
        f"{phase}_{outcome}": f"renamarr.{phase}.{outcome}"
        for phase in ("analysis", "file_renames", "folder_renames")
        for outcome in ("success", "failed", "skipped", "planned")
    }
)


def operational_attributes(fields: Mapping[str, object]) -> dict[str, str | int]:
    """Select only operational context and counters for OTLP logs and spans."""
    return {
        _FIELDS[key]: redact(value) if isinstance(value, str) else value
        for key, value in fields.items()
        if key in _FIELDS and isinstance(value, (str, int))
    }


def add_trace_context(_: WrappedLogger, __: str, event: EventDict) -> EventDict:
    """Include active span identifiers in local output, even for unsampled traces."""
    context = get_current_span().get_span_context()
    if context.is_valid:
        event.update(
            trace_id=format_trace_id(context.trace_id),
            span_id=format_span_id(context.span_id),
        )
    return event


class TelemetryHandler(logging.Handler):
    """Bridge Renamarr's unrendered structlog events to the OpenTelemetry SDK."""

    def __init__(self, logger: Logger) -> None:
        """Use the application-owned logger without changing global providers."""
        super().__init__()
        self._logger = logger

    def emit(self, record: logging.LogRecord) -> None:
        """Send the static event description and safe attributes without local diagnostics."""
        event = record.msg
        if not isinstance(event, dict) or not isinstance(event.get("event"), str):
            return
        try:
            self._logger.emit(
                timestamp=int(record.created * 1_000_000_000),
                severity_number=_SEVERITY[record.levelno],
                severity_text=record.levelname,
                body=event["event"],
                attributes=operational_attributes(event),
            )
        except Exception:  # noqa: BLE001 - An SDK failure must not interrupt a scan.
            logging.getLogger("opentelemetry").warning(
                "Unable to enqueue an OTLP log record"
            )
