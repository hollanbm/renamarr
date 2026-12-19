import json
import logging
import os
from io import StringIO

import pytest
from opentelemetry.logs import SeverityNumber
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import (
    InMemoryLogRecordExporter,
    SimpleLogRecordProcessor,
)
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import ALWAYS_OFF, ALWAYS_ON
from opentelemetry.trace import format_span_id, format_trace_id
from pytest_mock import MockerFixture
from structlog.stdlib import get_logger

from renamarr.logging_config import LogFormat, LoggingConfigurator
from renamarr.telemetry.logging import TelemetryHandler


@pytest.mark.parametrize("output", list(LogFormat))
@pytest.mark.parametrize("sampled", [True, False])
def test_log_correlation_and_privacy(
    output: LogFormat,
    sampled: bool,
    restore_default_logger: None,
    mocker: MockerFixture,
) -> None:
    stream = StringIO()
    mocker.patch("renamarr.logging_config.stdout", stream)
    mocker.patch.dict(os.environ, {"LOG_FORMAT": output}, clear=True)
    LoggingConfigurator().configure_stdout(correlate=True)
    logs = LoggerProvider(shutdown_on_exit=False)
    spans = TracerProvider(
        sampler=ALWAYS_ON if sampled else ALWAYS_OFF, shutdown_on_exit=False
    )
    sink = InMemoryLogRecordExporter()
    logs.add_log_record_processor(SimpleLogRecordProcessor(sink))
    std = logging.getLogger("renamarr")
    std.addHandler(TelemetryHandler(logs.get_logger("renamarr")))
    logger = get_logger("renamarr.scan")
    with spans.get_tracer("renamarr").start_as_current_span("phase") as span:
        logger.warning(
            "Arr operation failed",
            service="sonarr",
            instance="shows",
            phase="analysis",
            item="private title",
            path="/private",
            error="private error",
            file_count=3,
            analysis_failed=2,
            description="private description",
            titles=("private",),
        )
    logger.info("Done")
    std.info("private unstructured message")
    first, second, _ = stream.getvalue().splitlines()
    context = span.get_span_context()
    assert format_trace_id(context.trace_id) in first
    assert format_span_id(context.span_id) in first
    assert "private title" in first
    assert "trace_id" not in second and "span_id" not in second
    if output == LogFormat.JSON:
        assert json.loads(first)["trace_id"] == format_trace_id(context.trace_id)
    event, done = [entry.log_record for entry in sink.get_finished_logs()]
    assert event.trace_id == context.trace_id and event.span_id == context.span_id
    assert not done.trace_id and not done.span_id
    assert event.timestamp
    assert event.severity_number == SeverityNumber.WARN
    assert event.severity_text == "WARNING"
    assert event.body == "Arr operation failed"
    assert event.attributes == {
        "renamarr.service": "sonarr",
        "renamarr.instance": "shows",
        "renamarr.phase": "analysis",
        "renamarr.file_count": 3,
        "renamarr.analysis.failed": 2,
    }
    logs.shutdown()
    spans.shutdown()


def test_log_export_error_does_not_interrupt_local_output(
    restore_default_logger: None,
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stream = StringIO()
    mocker.patch("renamarr.logging_config.stdout", stream)
    mocker.patch.dict(os.environ, {}, clear=True)
    LoggingConfigurator().configure_stdout()
    exporter = mocker.Mock()
    exporter.emit.side_effect = ValueError("private")
    logging.getLogger("renamarr").addHandler(TelemetryHandler(exporter))
    get_logger("renamarr").info("Still running")
    assert "Still running" in stream.getvalue()
    assert "Unable to enqueue" in caplog.text
    assert "private" not in caplog.text
