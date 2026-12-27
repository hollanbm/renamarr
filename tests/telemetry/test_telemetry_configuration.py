import os
import subprocess
import sys

import pytest
from pytest_mock import MockerFixture

from renamarr.telemetry.configuration import TelemetrySettings, create_resource

ENDPOINT = "http://collector.test:4318"


@pytest.mark.parametrize(
    "settings",
    [
        {"OTEL_SDK_DISABLED": "true"},
        {"OTEL_TRACES_EXPORTER": "none"},
        {"OTEL_PYTHON_DISABLED_INSTRUMENTATIONS": "urllib3"},
    ],
    ids=["sdk-disabled", "logs-only", "http-disabled"],
)
def test_unused_http_instrumentation_does_not_load_propagators(
    settings: dict[str, str],
) -> None:
    subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import main\n"
                "with main.telemetry(main.TelemetrySettings.from_environment()): pass"
            ),
        ],
        cwd="src",
        env={
            **os.environ,
            "OTEL_EXPORTER_OTLP_ENDPOINT": ENDPOINT,
            "OTEL_PROPAGATORS": "unavailable",
            **settings,
        },
        check=True,
    )


def test_invalid_trace_detail_only_matters_when_tracing(mocker: MockerFixture) -> None:
    mocker.patch.dict(os.environ, RENAMARR_TRACE_DETAIL="invalid", clear=True)
    assert TelemetrySettings.from_environment() == TelemetrySettings()
    os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = ENDPOINT
    with pytest.raises(
        SystemExit, match="RENAMARR_TRACE_DETAIL must be compact or full"
    ):
        TelemetrySettings.from_environment()


@pytest.mark.parametrize(
    ("settings", "logs", "traces"),
    [
        ({}, False, False),
        ({"EXPORTER_OTLP_ENDPOINT": ENDPOINT}, True, True),
        ({"EXPORTER_OTLP_LOGS_ENDPOINT": ENDPOINT + "/v1/logs"}, True, False),
        ({"EXPORTER_OTLP_TRACES_ENDPOINT": ENDPOINT + "/v1/traces"}, False, True),
        ({"EXPORTER_OTLP_ENDPOINT": ENDPOINT, "LOGS_EXPORTER": "none"}, False, True),
        ({"EXPORTER_OTLP_ENDPOINT": ENDPOINT, "TRACES_EXPORTER": "none"}, True, False),
        (
            {
                "EXPORTER_OTLP_ENDPOINT": ENDPOINT,
                "TRACES_EXPORTER": "none",
                "LOGS_EXPORTER": "none",
            },
            False,
            False,
        ),
        ({"SDK_DISABLED": "TRUE", "EXPORTER_OTLP_ENDPOINT": "invalid"}, False, False),
        ({"LOGS_EXPORTER": "otlp", "TRACES_EXPORTER": "otlp"}, False, False),
        (
            {
                "EXPORTER_OTLP_LOGS_ENDPOINT": "https://collector.test/logs",
                "EXPORTER_OTLP_LOGS_PROTOCOL": "http/protobuf",
                "EXPORTER_OTLP_PROTOCOL": "grpc",
            },
            True,
            False,
        ),
    ],
)
def test_activation(
    settings: dict[str, str], logs: bool, traces: bool, mocker: MockerFixture
) -> None:
    mocker.patch.dict(
        os.environ,
        {f"OTEL_{key}": value for key, value in settings.items()},
        clear=True,
    )
    assert TelemetrySettings.from_environment() == TelemetrySettings(logs, traces)


@pytest.mark.parametrize(
    ("settings", "enabled"),
    [
        ({"OTEL_METRICS_EXPORTER": "otlp"}, False),
        ({"OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": ENDPOINT + "/v1/metrics"}, True),
        (
            {
                "OTEL_EXPORTER_OTLP_ENDPOINT": ENDPOINT,
                "OTEL_METRICS_EXPORTER": " OTLP ",
            },
            True,
        ),
        (
            {"OTEL_EXPORTER_OTLP_ENDPOINT": ENDPOINT, "OTEL_METRICS_EXPORTER": " "},
            False,
        ),
        (
            {
                "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": "invalid",
                "OTEL_METRICS_EXPORTER": "none",
            },
            False,
        ),
        (
            {
                "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": "invalid",
                "OTEL_SDK_DISABLED": "true",
            },
            False,
        ),
    ],
)
def test_metric_opt_in(
    settings: dict[str, str], enabled: bool, mocker: MockerFixture
) -> None:
    mocker.patch.dict(os.environ, settings, clear=True)
    assert TelemetrySettings.from_environment().metrics is enabled


@pytest.mark.parametrize(
    "disabled",
    [
        {"renamarr_items"},
        {"renamarr_polling"},
        {"urllib3"},
        {"renamarr_items", "renamarr_polling", "urllib3"},
    ],
)
def test_detail_opt_outs_preserve_both_signals(
    disabled: set[str], mocker: MockerFixture
) -> None:
    mocker.patch.dict(
        os.environ,
        {
            "OTEL_EXPORTER_OTLP_ENDPOINT": ENDPOINT,
            "OTEL_PYTHON_DISABLED_INSTRUMENTATIONS": ", ".join(
                ["requests", *sorted(disabled), ""]
            ),
        },
        clear=True,
    )
    assert TelemetrySettings.from_environment() == TelemetrySettings(
        True, True, frozenset(disabled)
    )


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("LOGS_EXPORTER", "console"),
        ("TRACES_EXPORTER", "zipkin"),
        ("METRICS_EXPORTER", "prometheus"),
        ("EXPORTER_OTLP_METRICS_ENDPOINT", "invalid"),
        ("EXPORTER_OTLP_PROTOCOL", "grpc"),
        ("EXPORTER_OTLP_TRACES_PROTOCOL", "http/json"),
        ("EXPORTER_OTLP_ENDPOINT", "ftp://collector.test"),
        ("EXPORTER_OTLP_ENDPOINT", "http:///logs"),
        ("EXPORTER_OTLP_ENDPOINT", "http://user@collector.test"),
        ("EXPORTER_OTLP_ENDPOINT", "http://collector.test:bad"),
        ("EXPORTER_OTLP_ENDPOINT", "https://invalid host"),
        ("EXPORTER_OTLP_ENDPOINT", "http://collector.test:0"),
    ],
)
def test_invalid_configuration_omits_values(
    key: str, value: str, mocker: MockerFixture
) -> None:
    mocker.patch.dict(
        os.environ,
        {"OTEL_EXPORTER_OTLP_ENDPOINT": ENDPOINT, f"OTEL_{key}": value},
        clear=True,
    )
    with pytest.raises(SystemExit) as error:
        TelemetrySettings.from_environment()
    assert value not in str(error.value)


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, "renamarr"),
        ({"OTEL_RESOURCE_ATTRIBUTES": "service.name=worker"}, "worker"),
        (
            {
                "OTEL_SERVICE_NAME": "primary",
                "OTEL_RESOURCE_ATTRIBUTES": "service.name=worker",
            },
            "primary",
        ),
    ],
)
def test_resource_identity(
    env: dict[str, str], expected: str, mocker: MockerFixture
) -> None:
    mocker.patch.dict(os.environ, env, clear=True)
    resource = create_resource()
    assert resource.attributes["service.name"] == expected
    assert resource.attributes["service.instance.id"]


def test_trace_exclusions_are_validated_only_when_tracing(
    mocker: MockerFixture,
) -> None:
    mocker.patch.dict(os.environ, RENAMARR_TRACE_EXCLUDE="unknown-field", clear=True)
    assert TelemetrySettings.from_environment() == TelemetrySettings()
    os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = ENDPOINT
    with pytest.raises(SystemExit, match="RENAMARR_TRACE_EXCLUDE") as error:
        TelemetrySettings.from_environment()
    assert "unknown-field" not in str(error.value)
    os.environ["RENAMARR_TRACE_EXCLUDE"] = " Titles, HOST, titles, ,"
    assert TelemetrySettings.from_environment().excluded_trace_fields == {
        "renamarr.media.title",
        "renamarr.batch.description",
        "server.address",
        "server.port",
        "exception.message",
    }
