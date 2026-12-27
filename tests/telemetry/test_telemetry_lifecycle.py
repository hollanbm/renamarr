import logging
import os
import signal
from threading import Event

import pytest
from opentelemetry.metrics import NoOpMeter
from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import NoOpTracer
from pytest_mock import MockerFixture
from structlog.stdlib import get_logger

from main import Main, run
from renamarr.logging_config import LoggingConfigurator
from renamarr.telemetry import configuration
from renamarr.telemetry.configuration import TelemetrySettings, telemetry


@pytest.mark.parametrize(
    "settings",
    [
        TelemetrySettings(),
        TelemetrySettings(logs=True),
        TelemetrySettings(traces=True),
        TelemetrySettings(True, True),
        TelemetrySettings(metrics=True),
        TelemetrySettings(True, True, metrics=True),
    ],
)
def test_lifetime_and_signal_isolation(
    settings: TelemetrySettings, restore_default_logger: None, mocker: MockerFixture
) -> None:
    logs = InMemoryLogRecordExporter()
    traces = InMemorySpanExporter()
    log_exporter = mocker.patch.object(
        configuration, "OTLPLogExporter", return_value=logs
    )
    span_exporter = mocker.patch.object(
        configuration, "OTLPSpanExporter", return_value=traces
    )
    resource = mocker.spy(configuration, "create_resource")
    metrics = configuration.OTLPMetricExporter()
    metric_exporter = mocker.patch.object(
        configuration, "OTLPMetricExporter", return_value=metrics
    )
    export = mocker.patch.object(metrics, "export")
    mocker.patch.dict(os.environ, {}, clear=True)
    LoggingConfigurator().configure_stdout(correlate=settings.traces)
    namespace = logging.getLogger("renamarr")
    original = namespace.handlers.copy()
    with telemetry(settings) as signals:
        assert isinstance(signals.tracer, NoOpTracer) is not settings.traces
        assert isinstance(signals.meter, NoOpMeter) is not settings.metrics
        signals.meter.create_counter("test").add(1)
        with signals.tracer.start_as_current_span("test"):
            get_logger("renamarr.main").info("Scheduled run")
    assert namespace.handlers == original
    assert resource.call_count == int(
        settings.traces or settings.logs or settings.metrics
    )
    assert metric_exporter.called == settings.metrics
    assert export.call_count == int(settings.metrics)
    if settings.metrics:
        [batch] = export.call_args.args[0].resource_metrics
        assert batch.resource is resource.spy_return
    assert log_exporter.called == settings.logs
    assert span_exporter.called == settings.traces
    assert len(logs.get_finished_logs()) == int(settings.logs)
    assert len(traces.get_finished_spans()) == int(settings.traces)
    if settings.logs and settings.traces:
        [event] = logs.get_finished_logs()
        [span] = traces.get_finished_spans()
        assert event.resource.attributes == span.resource.attributes
        assert span.context and event.log_record.trace_id == span.context.trace_id


@pytest.mark.parametrize(
    "setting", ["OTEL_METRIC_EXPORT_INTERVAL", "OTEL_METRICS_EXEMPLAR_FILTER"]
)
def test_invalid_metric_settings_close_exporter(
    setting: str, mocker: MockerFixture
) -> None:
    mocker.patch.dict(os.environ, {setting: "-1"})
    shutdown = mocker.spy(configuration.OTLPMetricExporter, "shutdown")
    with (
        pytest.raises(SystemExit, match="Unable to initialize OTLP"),
        telemetry(TelemetrySettings(metrics=True)),
    ):
        pytest.fail("Invalid metric settings should prevent startup")
    shutdown.assert_called_once()


def test_invalid_exporter_configuration_cleans_up_all_providers(
    mocker: MockerFixture,
) -> None:
    mocker.patch.object(
        configuration, "OTLPLogExporter", side_effect=ValueError("private")
    )
    mocker.patch.object(
        configuration, "OTLPSpanExporter", return_value=InMemorySpanExporter()
    )
    stop = mocker.spy(configuration, "_shutdown")
    with (
        pytest.raises(SystemExit, match="Unable to initialize OTLP") as error,
        telemetry(TelemetrySettings(True, True, metrics=True)),
    ):
        pytest.fail("Invalid exporter should prevent startup")
    assert "private" not in str(error.value)
    assert stop.call_count == 3


def test_sdk_warnings_do_not_echo_invalid_configuration(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    mocker.patch.dict(
        os.environ,
        {
            "OTEL_EXPORTER_OTLP_HEADERS": "synthetic-hidden",
            "OTEL_RESOURCE_ATTRIBUTES": "synthetic-hidden",
        },
        clear=True,
    )
    sdk = logging.getLogger("opentelemetry")
    previous = sdk.propagate
    with telemetry(TelemetrySettings(logs=True)):
        assert not sdk.propagate
    assert sdk.propagate == previous
    diagnostics = capsys.readouterr().err
    assert "WARNING from opentelemetry" in diagnostics
    assert "synthetic-hidden" not in diagnostics


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
def test_termination_flushes_once_and_preserves_status(
    signum: signal.Signals, mocker: MockerFixture, restore_default_logger: None
) -> None:
    mocker.patch.dict(
        os.environ,
        {"OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": "http://collector.test/v1/logs"},
        clear=True,
    )
    mocker.patch("main.HealthReporter")
    mocker.patch("main.load_dotenv")
    sink = InMemoryLogRecordExporter()
    shutdown = mocker.spy(sink, "shutdown")
    mocker.patch.object(configuration, "OTLPLogExporter", return_value=sink)
    register = mocker.patch("main.signal.signal")

    def terminate() -> None:
        get_logger("renamarr").info("Stopping")
        handlers = dict(call.args for call in register.call_args_list)
        handlers[signum](signum, None)

    mocker.patch.object(Main, "_start", side_effect=terminate)
    with pytest.raises(SystemExit) as error:
        run()
    assert error.value.code == 128 + signum
    shutdown.assert_called_once()
    [event] = sink.get_finished_logs()
    assert event.log_record.body == "Stopping"


def test_shutdown_error_does_not_mask_exit(
    mocker: MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    provider = mocker.Mock()
    provider.force_flush.side_effect = RuntimeError("private")
    configuration._shutdown(provider)
    provider.shutdown.assert_called_once_with()
    assert "OTLP shutdown failed" in caplog.text
    assert "private" not in caplog.text


def test_shutdown_wait_is_bounded(
    mocker: MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    released = Event()
    stopped = Event()
    provider = mocker.Mock()
    provider.force_flush.side_effect = lambda **_: released.wait(5)
    provider.shutdown.side_effect = stopped.set
    mocker.patch.object(configuration, "_SHUTDOWN_SECONDS", 0)
    try:
        configuration._shutdown(provider)
        assert "OTLP shutdown timed out" in caplog.text
    finally:
        released.set()
        assert stopped.wait(2)
