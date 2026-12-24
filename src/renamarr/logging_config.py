import json
import logging
import os
import re
import time
from enum import StrEnum
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from sys import stdout

import structlog
from structlog import processors, stdlib
from structlog.dev import ConsoleRenderer
from structlog.typing import EventDict, Processor, WrappedLogger

from renamarr.telemetry.logging import add_trace_context

logger = stdlib.get_logger("renamarr")
_logfmt = processors.LogfmtRenderer()


class LogFormat(StrEnum):
    """Supported output formats for a logging handler."""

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


def _render_logfmt(log: WrappedLogger, method: str, event: EventDict) -> str:
    """Escape non-space whitespace left by structlog after quoting values."""
    line = _logfmt(log, method, event)
    return re.sub(r"[^\S ]", lambda match: json.dumps(match[0])[1:-1], line)


def _formatter(output: LogFormat, *, colors: bool) -> stdlib.ProcessorFormatter:
    """Render each handler's copy of the event independently."""
    renderer: Processor
    if output == LogFormat.JSON:
        renderer = processors.JSONRenderer(ensure_ascii=False)
    elif output == LogFormat.LOGFMT:
        renderer = _render_logfmt
    else:
        console = ConsoleRenderer(
            colors=colors,
            event_key="message",
            pad_level=False,
            pad_event_to=0,
            exception_formatter=structlog.dev.plain_traceback,
        )

        def render_plaintext(log: WrappedLogger, method: str, event: EventDict) -> str:
            details = ""
            if "from_name" in event:
                details = f"\n  From  {event.pop('from_name')}\n  To    {event.pop('to_name')}"
            elif event.get("dry_run") and "file_renames_planned" in event:
                details = (
                    f"\n  Items checked      {event.pop('items_found')}"
                    f"\n  Files to rename    {event['file_renames_planned']}"
                    f"\n  Folders to rename  {event['folder_renames_planned']}"
                    f"\n  Failures           {event.pop('failure_count')}"
                )
                event = {
                    key: value
                    for key, value in event.items()
                    if not key.startswith(
                        ("analysis_", "file_renames_", "folder_renames_")
                    )
                }
            return console(log, method, event) + details

        renderer = render_plaintext

    return stdlib.ProcessorFormatter(
        processors=[
            stdlib.ProcessorFormatter.remove_processors_meta,
            processors.format_exc_info,
            processors.EventRenamer("message"),
            renderer,
        ]
    )


class LoggingConfigurator:
    """Configure Renamarr's stdout and per-instance file handlers."""

    def __init__(self) -> None:
        """Validate logging settings before starting any jobs."""
        self._logger = logging.getLogger("renamarr")
        self._utc = not os.getenv("TZ")
        if not self._utc:
            time.tzset()
        self._level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
        levels = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
        if self._level not in levels:
            raise SystemExit(f"LOG_LEVEL must be one of {', '.join(levels)}")
        self._stdout_format = _read_format("LOG_FORMAT", LogFormat.PLAINTEXT)
        self._file_format = _read_format("LOG_FILE_FORMAT", self._stdout_format)
        try:
            self._backup_count = int(os.getenv("LOG_BACKUP_COUNT", "7"))
            if self._backup_count < 1:
                raise ValueError
        except ValueError:
            raise SystemExit("LOG_BACKUP_COUNT must be a positive integer") from None

    def configure_stdout(self, *, correlate: bool = False) -> None:
        """Reset Renamarr handlers and configure the shared event processors."""
        shared: list[Processor] = [
            stdlib.filter_by_level,
            structlog.contextvars.merge_contextvars,
            stdlib.add_log_level,
            processors.TimeStamper(
                fmt="iso" if self._utc else "%Y-%m-%dT%H:%M:%S.%f%:z", utc=self._utc
            ),
        ]
        if correlate:
            shared.append(add_trace_context)
        if self._level == "DEBUG":
            shared.append(
                processors.CallsiteParameterAdder(
                    {
                        processors.CallsiteParameter.MODULE,
                        processors.CallsiteParameter.FUNC_NAME,
                        processors.CallsiteParameter.LINENO,
                    }
                )
            )
        structlog.configure(
            processors=[*shared, stdlib.ProcessorFormatter.wrap_for_formatter],
            logger_factory=stdlib.LoggerFactory(),
            wrapper_class=stdlib.BoundLogger,
        )
        for handler in self._logger.handlers[:]:
            self._logger.removeHandler(handler)
            handler.close()
        self._logger.setLevel(self._level)
        self._logger.propagate = False
        stream = logging.StreamHandler(stdout)
        stream.setFormatter(_formatter(self._stdout_format, colors=True))
        self._logger.addHandler(stream)

        if "LOG_ROTATION" in os.environ or "LOG_RETENTION" in os.environ:
            logger.warning(
                "LOG_ROTATION and LOG_RETENTION are ignored. Logs rotate at midnight "
                "in the configured time zone (UTC by default). "
                "Set LOG_BACKUP_COUNT to control the number of backups."
            )

    def configure_instance_file(self, service: str, instance_name: str) -> bool:
        """Add a rotating file handler for one service instance.

        Returns:
            False if the log directory or file could not be opened.
        """
        path = Path(os.getenv("LOG_DIR", "/logs")) / service / f"{instance_name}.log"

        def matches_instance(record: logging.LogRecord) -> bool:
            """Match the event dictionary before the handler renders it."""
            return (
                isinstance(record.msg, dict)
                and record.msg.get("service") == service
                and record.msg.get("instance") == instance_name
            )

        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handler = TimedRotatingFileHandler(
                path,
                when="midnight",
                backupCount=self._backup_count,
                encoding="utf-8",
                utc=self._utc,
            )
        except OSError as exc:
            logger.warning(
                "Unable to write logs, continuing with stdout logging only",
                service=service,
                instance=instance_name,
                path=str(path),
                error=str(exc),
            )
            return False

        handler.addFilter(matches_instance)
        handler.setFormatter(_formatter(self._file_format, colors=False))
        self._logger.addHandler(handler)
        return True
