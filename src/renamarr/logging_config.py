import json
import os
import re
import traceback
from datetime import UTC
from enum import StrEnum
from sys import stdout
from typing import TYPE_CHECKING

from loguru import logger

from renamarr.models.scan import ScanResult

if TYPE_CHECKING:
    from loguru import FormatFunction, Record


class LogFormat(StrEnum):
    """Supported output formats for a logging sink."""

    PLAINTEXT = "plaintext"
    JSON = "json"
    LOGFMT = "logfmt"


def _read_format(variable: str, default: LogFormat) -> LogFormat:
    """Read a case-insensitive log format, using the default if unset.

    Raises:
        SystemExit: If the environment variable is empty or unsupported.
    """
    try:
        return LogFormat(os.getenv(variable, default).strip().lower())
    except ValueError:
        raise SystemExit(f"{variable} must be one of {', '.join(LogFormat)}") from None


def _logfmt_value(value: str | int) -> str:
    """Encode a logfmt value, quoting and escaping strings when needed."""
    if isinstance(value, int) or re.fullmatch(r'[^\s="\\\x00-\x1f\x7f]+', value):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def _structured_fields(record: Record, *, debug: bool) -> dict[str, str | int]:
    """Build the fields shared by JSON and logfmt records.

    Include source location in debug mode and scan totals on summary records.
    """
    timestamp = record["time"].astimezone(UTC).isoformat(timespec="milliseconds")
    fields: dict[str, str | int] = {
        "timestamp": timestamp.replace("+00:00", "Z"),
        "level": record["level"].name,
    }
    extra = record["extra"]
    for key in ("service", "instance", "item"):
        if value := extra.get(key):
            fields[key] = value
    if debug:
        fields.update(
            module=record["module"], function=record["function"], line=record["line"]
        )
    fields["message"] = record["message"]
    if error := record["exception"]:
        fields.update(
            exception_type=type(error.value).__name__,
            exception=str(error.value),
            traceback="".join(traceback.format_tb(error.traceback)),
        )
    result = extra.get("scan_result")
    if isinstance(result, ScanResult):
        fields.update(
            items_found=result.items_found, failure_count=len(result.failures)
        )
        for phase, summary in (
            ("analysis", result.analysis),
            ("file_renames", result.file_renames),
            ("folder_renames", result.folder_renames),
        ):
            fields[f"{phase}_success"] = summary.success
            fields[f"{phase}_failed"] = summary.failed
            fields[f"{phase}_skipped"] = summary.skipped
    return fields


class LoggingConfigurator:
    """Configure Renamarr's Loguru sinks."""

    _LOG_FORMAT = (
        "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
        "<level>{level}</level> | "
        "{extra[instance]} | "
        "{extra[item_context]}"
        "<level>{message}</level>"
    )
    _DEBUG_LOG_FORMAT = (
        "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
        "<level>{level}</level> | "
        "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | "
        "{extra[instance]} | "
        "{extra[item_context]}"
        "<level>{message}</level>"
    )

    def __init__(self) -> None:
        """Read the log level and sink formats from the environment.

        File logging inherits the stdout format unless LOG_FILE_FORMAT is set.
        """
        self._log_level = os.getenv("LOG_LEVEL", "INFO").upper()
        self._stdout_format = _read_format("LOG_FORMAT", LogFormat.PLAINTEXT)
        self._file_format = _read_format("LOG_FILE_FORMAT", self._stdout_format)

    def _formatter(self, output: LogFormat) -> str | FormatFunction:
        """Return a plaintext template or a structured formatter for the sink."""
        debug = self._log_level == "DEBUG"
        if output == LogFormat.PLAINTEXT:
            return self._DEBUG_LOG_FORMAT if debug else self._LOG_FORMAT

        def format_record(record: Record) -> str:
            """Store the payload separately so Loguru treats its braces literally."""
            fields = _structured_fields(record, debug=debug)
            if output == LogFormat.JSON:
                payload = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
            else:
                payload = " ".join(
                    f"{key}={_logfmt_value(value)}" for key, value in fields.items()
                )
            record["extra"]["payload"] = payload
            return "{extra[payload]}\n"

        return format_record

    def configure_stdout(self) -> None:
        """Replace all existing Loguru sinks with the configured stdout sink."""
        self._configure_records()
        logger.remove()
        logger.add(
            stdout,
            format=self._formatter(self._stdout_format),
            level=self._log_level,
            colorize=self._stdout_format == LogFormat.PLAINTEXT,
        )

    def configure_instance_file(self, service: str, instance_name: str) -> bool:
        """Configure a file sink for one service instance.

        Args:
            service: Service that owns the instance.
            instance_name: Instance whose records should be written to the sink.

        Returns:
            Whether the file sink was configured successfully.
        """
        self._configure_records()
        log_dir = os.getenv("LOG_DIR", "/logs")
        log_path = os.path.join(log_dir, service, f"{instance_name}.log")

        def matches_instance(record: Record) -> bool:
            """Accept only records from this service and instance."""
            return (
                record["extra"].get("service") == service
                and record["extra"].get("instance") == instance_name
            )

        try:
            logger.add(
                log_path,
                format=self._formatter(self._file_format),
                level=self._log_level,
                colorize=False,
                rotation=os.getenv("LOG_ROTATION", "00:00"),
                retention=os.getenv("LOG_RETENTION", "7 days"),
                filter=matches_instance,
            )
        except OSError as exc:
            with logger.contextualize(service=service, instance=instance_name):
                logger.warning(
                    f"Unable to write logs to {log_path!r}; continuing with stdout logging only."
                )
                logger.warning(exc)
            return False
        return True

    def _configure_records(self) -> None:
        """Set default context fields and register the plaintext item formatter."""
        logger.configure(
            extra={"instance": "", "item": ""},
            patcher=self._set_item_context,
        )

    @staticmethod
    def _set_item_context(record: Record) -> None:
        """Add the plaintext item column and separator only when an item is set."""
        item = record["extra"].get("item")
        record["extra"]["item_context"] = f"{item} | " if item else ""
