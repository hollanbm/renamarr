import json
import os
from collections.abc import Iterator
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib.metadata import version
from io import StringIO
from threading import Event, Thread
from uuid import uuid4

import pytest
import schedule
import urllib3
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from opentelemetry.proto.metrics.v1.metrics_pb2 import (
    AGGREGATION_TEMPORALITY_CUMULATIVE,
    HistogramDataPoint,
    ResourceMetrics,
)
from pyconfigparser import ConfigFileNotFoundError, configparser
from pytest_mock import MockerFixture
from structlog.contextvars import bound_contextvars
from urllib3.util import connection

from config_schema import CONFIG_SCHEMA
from main import Main
from renamarr.adapter_factory import ArrService, create_arr_adapter
from renamarr.exceptions import ArrOperationError
from renamarr.models.media import MediaItem
from renamarr.models.scan import WorkSummary
from renamarr.protocols import ArrAdapter
from renamarr.renamarr import Renamarr
from renamarr.telemetry.configuration import TelemetrySettings, telemetry
from renamarr.telemetry.http import ArrOperation, arr_api_call, arr_destination
from renamarr.telemetry.tracing import operation_span
from scripts import weaver_live_check as live

_OPT_IN = "OTEL_SEMCONV_STABILITY_OPT_IN"
_STARTUP_MODE = os.getenv(_OPT_IN)


@pytest.fixture
def metric_received() -> Event:
    return Event()


@pytest.fixture(scope="session")
def deliveries(request: pytest.FixtureRequest) -> Iterator[live.Captures | None]:
    captures = live.Captures() if os.getenv("RENAMARR_WEAVER_LIVE") == "1" else None
    yield captures
    if captures is not None and not request.session.testsfailed:
        terminal = request.config.get_terminal_writer()
        terminal.line()
        live.check(captures, terminal.line)


@pytest.fixture
def receiver(
    mocker: MockerFixture, metric_received: Event, deliveries: live.Captures | None
) -> Iterator[dict[str, list[bytes]]]:
    requests: dict[str, list[bytes]] = {}
    moves: list[dict[str, object]] = []

    class Receiver(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            route = self.path.partition("?")[0].split("/")[-1]
            payload = {
                "mediamanagement": {"enableMediaInfo": True},
                "731": {"status": "completed", "result": "successful"},
                "732": {"status": "completed", "result": "successful"},
                "rename": [],
                "rootfolder": [{"path": "/media"}],
                "folder": {"folder": "Sample Title"},
                "command": moves,
            }.get(
                route, [{"id": 91824, "title": "Sample Title", "path": "/media/sample"}]
            )
            if self.path.startswith("/incomplete/"):
                self.send_response(200)
                self.send_header("Content-Length", "5")
                self.end_headers()
            elif self.path.startswith("/unavailable/"):
                self.respond({}, 503)
            elif (
                route == "rename"
                and self.path.startswith("/preview/")
                and self.path not in requests
            ):
                self.respond(
                    [
                        {
                            "episodeFileId": file_id,
                            "seasonNumber": 1,
                            "episodeNumbers": [file_id],
                            "movieFileId": file_id,
                            "existingPath": "/private/old.mkv",
                            "newPath": "/private/new.mkv",
                        }
                        for file_id in range(1, 9)
                    ]
                )
            elif (route == "731" and self.path.startswith("/preview/failed/")) or (
                route == "rename" and self.path.startswith("/private/sonarr")
            ):
                self.respond({"message": "private error"}, 400)
            else:
                self.respond(payload)

        def do_PUT(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            movie = self.path.endswith("/movie/editor")
            moves.append(
                {
                    "id": 732,
                    "name": "BulkMoveMovie" if movie else "BulkMoveSeries",
                    "status": "started",
                    "body": {
                        "destinationRootFolder": "/media",
                        "movies" if movie else "series": [
                            {
                                "movieId" if movie else "seriesId": 91824,
                                "sourcePath": "/media/sample",
                            }
                        ],
                    },
                }
            )
            self.respond({})

        def respond(self, payload: object, status: int = 200) -> None:
            body = json.dumps(payload).encode()
            requests.setdefault(self.path, []).append(
                self.headers.get("traceparent", "").encode()
            )
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Test", "private header")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path.endswith("/command"):
                self.respond({"id": 731})
                return
            assert "traceparent" not in self.headers
            assert self.headers["Content-Type"] == "application/x-protobuf"
            assert "Content-Encoding" not in self.headers
            assert self.headers["X-Test"] == "loopback"
            requests.setdefault(self.path, []).append(body)
            if self.path in {"/v1/metrics", "/reject"}:
                metric_received.set()
            self.send_response(400 if self.path == "/reject" else 200)
            self.send_header("Content-Type", "application/x-protobuf")
            self.send_header("Content-Length", "0")
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        mocker.patch.dict(
            os.environ,
            {
                "OTEL_EXPORTER_OTLP_ENDPOINT": f"http://127.0.0.1:{server.server_port}",
                "OTEL_EXPORTER_OTLP_HEADERS": "X-Test=loopback",
                "OTEL_RESOURCE_ATTRIBUTES": "service.namespace=media",
                "OTEL_SERVICE_NAME": "synthetic",
                "LOG_FORMAT": "json",
                "LOG_LEVEL": "DEBUG",
                "CONFIG_DIR": ".",
                "NO_PROXY": "*",
                **({_OPT_IN: _STARTUP_MODE} if _STARTUP_MODE is not None else {}),
            },
            clear=True,
        )
        mocker.patch("main.load_dotenv")
        mocker.patch("main.HealthReporter")
        worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        try:
            yield requests
        finally:
            server.shutdown()
            worker.join()
            schedule.clear()
        if deliveries is not None:
            deliveries.add(requests)


type _Measurements = dict[tuple[str, str], list[tuple[int, dict[str, str | bool]]]]


def _measurements(
    resource: ResourceMetrics, service: ArrService, instance: str
) -> _Measurements:
    [scope] = resource.scope_metrics
    assert scope.scope.name == "renamarr"
    values: _Measurements = {}
    for metric in scope.metrics:
        if metric.name.endswith(".duration"):
            assert metric.HasField("histogram")
            data = metric.histogram
        else:
            assert metric.sum.is_monotonic
            data = metric.sum
        assert data.aggregation_temporality == AGGREGATION_TEMPORALITY_CUMULATIVE
        key = metric.name, metric.unit
        assert key not in values
        values[key] = []
        for point in data.data_points:
            if isinstance(point, HistogramDataPoint):
                assert point.sum > 0
                assert sum(point.bucket_counts) == point.count
                value = point.count
            else:
                value = point.as_int
            fields: dict[str, str | bool] = {}
            for attr in point.attributes:
                assert attr.key.startswith("renamarr.")
                name = attr.key.removeprefix("renamarr.")
                if name == "dry_run":
                    assert attr.value.HasField("bool_value")
                    fields[name] = attr.value.bool_value
                else:
                    fields[name] = attr.value.string_value
            assert fields.pop("service") == service.value
            assert fields.pop("instance") == instance
            values[key].append((value, fields))
    return values


@pytest.mark.parametrize("service", ArrService)
@pytest.mark.parametrize("mode", ["compact", "full", "unsampled", "disabled"])
def test_generated_clients_complete_folder_move_and_rescan(
    receiver: dict[str, list[bytes]], service: ArrService, mode: str
) -> None:
    url = os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"]
    if mode == "unsampled":
        os.environ["OTEL_TRACES_SAMPLER"] = "always_off"
    settings = TelemetrySettings(traces=mode != "disabled", full_trace=mode == "full")
    with (
        telemetry(settings) as signals,
        bound_contextvars(service=service.value, instance=service.value),
        arr_destination.set(url),
        closing(create_arr_adapter(service, url, uuid4().hex)) as adapter,
    ):
        result = Renamarr(
            service.value,
            adapter,
            rename_folders=True,
            tracer=signals.tracer,
            full_trace=settings.full_trace,
        ).scan()
    assert result.successful
    assert result.folder_renames == WorkSummary(success=1)
    assert len(receiver["/api/v3/command"]) == 3
    assert "/api/v3/command/732" in receiver
    assert "/api/v3/command/731" in receiver
    assert ("/v1/traces" in receiver) == (mode in {"compact", "full"})


@pytest.mark.parametrize("service", ArrService)
def test_dry_run_exports_only_operational_counts_and_makes_no_writes(
    receiver: dict[str, list[bytes]],
    service: ArrService,
    mocker: MockerFixture,
    restore_default_logger: None,
) -> None:
    stream = StringIO()
    mocker.patch("renamarr.logging_config.stdout", stream)
    os.environ.update(
        RENAMARR_DRY_RUN="true", LOG_LEVEL="INFO", OTEL_METRICS_EXPORTER="otlp"
    )
    config = configparser.get_config(
        CONFIG_SCHEMA, config_dir="tests/fixtures", file_name="disabled.yml"
    )
    instance = getattr(config, service.value)[0]
    instance.url = os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] + "/preview"
    instance.renamarr.enabled = True
    instance.renamarr.schedule.enabled = False
    instance.renamarr.analyze_files = True
    instance.renamarr.rename_folders = True
    instance.renamarr.log_to_file = False
    mocker.patch("main.configparser.get_config", return_value=config)

    Main().start()

    assert len(receiver) == 7
    assert not any("command" in route or "editor" in route for route in receiver)
    assert "old.mkv" in stream.getvalue() and "new.mkv" in stream.getvalue()
    assert "/private" not in stream.getvalue() and "/media/" not in stream.getvalue()
    for route in ("/v1/logs", "/v1/traces", "/v1/metrics"):
        assert all(
            b".mkv" not in body and b"/private" not in body for body in receiver[route]
        )
    [summary] = [
        record
        for body in receiver["/v1/logs"]
        for resource in ExportLogsServiceRequest.FromString(body).resource_logs
        for scope in resource.scope_logs
        for record in scope.log_records
        if record.body.string_value == "Dry run complete"
    ]
    spans = {
        span.name: span
        for body in receiver["/v1/traces"]
        for resource in ExportTraceServiceRequest.FromString(body).resource_spans
        for scope in resource.scope_spans
        for span in scope.spans
    }
    for record in (summary, spans["renamarr.scan"]):
        attrs = {attr.key: attr.value for attr in record.attributes}
        assert attrs["renamarr.dry_run"].bool_value
        assert attrs["renamarr.file_renames.planned"].int_value == 8
        assert attrs["renamarr.folder_renames.planned"].int_value == 1
        assert attrs["renamarr.file_renames.success"].int_value == 0
    for phase in ("renamarr.file_renames", "renamarr.folder_renames"):
        attrs = {attr.key: attr.value for attr in spans[phase].attributes}
        assert attrs["renamarr.outcome"].string_value == "planned"
    [body] = receiver["/v1/metrics"]
    [metrics] = ExportMetricsServiceRequest.FromString(body).resource_metrics
    scan = {"dry_run": True, "outcome": "success"}
    assert _measurements(metrics, service, instance.name) == {
        ("renamarr.scan.count", "{scan}"): [(1, scan)],
        ("renamarr.scan.duration", "s"): [(1, scan)],
        ("renamarr.media.discovered", "{item}"): [(1, {"dry_run": True})],
        ("renamarr.rename.files.planned", "{file}"): [(8, {})],
        ("renamarr.rename.folders.planned", "{folder}"): [(1, {})],
        ("renamarr.phase.duration", "s"): [
            (1, {"dry_run": True, "phase": "analysis", "outcome": "skipped"}),
            (1, {"dry_run": True, "phase": "discovery", "outcome": "success"}),
            (1, {"dry_run": True, "phase": "file_renames", "outcome": "planned"}),
            (1, {"dry_run": True, "phase": "folder_renames", "outcome": "planned"}),
        ],
    }


@pytest.mark.parametrize("service", ArrService)
@pytest.mark.parametrize("outcome", ["success", "failed"])
def test_live_metrics_without_sampled_spans(
    receiver: dict[str, list[bytes]],
    service: ArrService,
    outcome: str,
    mocker: MockerFixture,
    restore_default_logger: None,
) -> None:
    url = os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"]
    if service is ArrService.SONARR:
        del os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"]
        os.environ["OTEL_EXPORTER_OTLP_METRICS_ENDPOINT"] = url + "/v1/metrics"
    else:
        os.environ.update(
            OTEL_METRICS_EXPORTER="otlp",
            OTEL_TRACES_SAMPLER="always_off",
            OTEL_PYTHON_DISABLED_INSTRUMENTATIONS="renamarr_polling",
        )
    config = configparser.get_config(
        CONFIG_SCHEMA, config_dir="tests/fixtures", file_name="disabled.yml"
    )
    instance = getattr(config, service.value)[0]
    instance.api_key = uuid4().hex
    instance.name = f"library-{instance.api_key}"
    instance.url = f"{url}/preview/{outcome}"
    instance.renamarr.enabled = True
    instance.renamarr.schedule.enabled = False
    instance.renamarr.analyze_files = False
    instance.renamarr.rename_folders = False
    instance.renamarr.log_to_file = False
    mocker.patch("main.configparser.get_config", return_value=config)

    Main().start()

    assert "/v1/traces" not in receiver
    assert ("/v1/logs" in receiver) == (service is ArrService.RADARR)
    [body] = receiver["/v1/metrics"]
    assert instance.api_key.encode() not in body
    assert b"Sample Title" not in body and b"private" not in body
    [metrics] = ExportMetricsServiceRequest.FromString(body).resource_metrics
    scan = {"dry_run": False, "outcome": outcome}
    command = {"command": "file_rename", "outcome": outcome}
    if outcome == "failed":
        command["failure_reason"] = "lookup_failed"
    renames = [
        (1, {"dry_run": False, "phase": "file_renames", "outcome": outcome}),
        (1, {"dry_run": False, "phase": "folder_renames", "outcome": "skipped"}),
    ]
    expected: _Measurements = {
        ("renamarr.scan.count", "{scan}"): [(1, scan)],
        ("renamarr.scan.duration", "s"): [(1, scan)],
        ("renamarr.media.discovered", "{item}"): [(1, {"dry_run": False})],
        ("renamarr.rename.items", "{item}"): renames,
        ("renamarr.command.wait.duration", "s"): [(1, command)],
        ("renamarr.command.polls", "{poll}"): [(1, command)],
        ("renamarr.phase.duration", "s"): [
            (1, {"dry_run": False, "phase": "analysis", "outcome": "skipped"}),
            (1, {"dry_run": False, "phase": "discovery", "outcome": "success"}),
            *renames,
        ],
    }
    if outcome == "success":
        expected["renamarr.rename.files.verified", "{file}"] = [(8, {})]
    assert _measurements(metrics, service, "library-[REDACTED]") == expected


@pytest.mark.parametrize(
    ("metric_route", "namespace"),
    [
        (None, "media"),
        ("/v1/metrics", "media"),
        ("/v1/metrics", None),
        ("/reject", "media"),
    ],
)
def test_otlp_delivery_for_initial_and_scheduled_jobs(
    receiver: dict[str, list[bytes]],
    metric_received: Event,
    metric_route: str | None,
    namespace: str | None,
    mocker: MockerFixture,
    restore_default_logger: None,
) -> None:
    if namespace is None:
        del os.environ["OTEL_RESOURCE_ATTRIBUTES"]
    if metric_route:
        os.environ.update(
            OTEL_EXPORTER_OTLP_METRICS_ENDPOINT=os.environ[
                "OTEL_EXPORTER_OTLP_ENDPOINT"
            ]
            + metric_route,
            OTEL_METRIC_EXPORT_INTERVAL="25",
            OTEL_PYTHON_SDK_INTERNAL_METRICS_ENABLED="true",
        )
    stream = StringIO()
    mocker.patch("renamarr.logging_config.stdout", stream)
    config = configparser.get_config(
        CONFIG_SCHEMA, config_dir="tests/fixtures", file_name="disabled.yml"
    )
    instance = config.radarr[0].renamarr
    instance.enabled = True
    instance.schedule.enabled = True
    instance.analyze_files = False
    instance.rename_folders = False
    instance.log_to_file = False
    mocker.patch("main.configparser.get_config", return_value=config)
    adapter = mocker.Mock(spec=ArrAdapter)
    adapter.list_media_items.return_value = [
        MediaItem(1, "private title", "/private/path")
    ]
    adapter.get_file_rename_candidate.side_effect = [
        None,
        ArrOperationError("private detail"),
    ]
    mocker.patch("main.create_arr_adapter", return_value=adapter)

    def run_scheduled_job() -> None:
        if metric_route:
            assert metric_received.wait(timeout=5)
        schedule.get_jobs()[0].run()

    mocker.patch.object(Main, "_run_scheduler_forever", side_effect=run_scheduled_job)

    Main().start()

    assert set(receiver) == {"/v1/logs", "/v1/traces"} | (
        {metric_route} if metric_route else set()
    )
    assert (
        "private title" in stream.getvalue() and "private detail" in stream.getvalue()
    )
    assert all(
        b"private" not in body for batches in receiver.values() for body in batches
    )
    logs = [
        entry
        for body in receiver["/v1/logs"]
        for entry in ExportLogsServiceRequest.FromString(body).resource_logs
    ]
    traces = [
        entry
        for body in receiver["/v1/traces"]
        for entry in ExportTraceServiceRequest.FromString(body).resource_spans
    ]
    assert logs[0].resource == traces[0].resource
    if metric_route:
        snapshots = receiver[metric_route]
        assert len(snapshots) >= 2
        [metrics] = ExportMetricsServiceRequest.FromString(
            snapshots[-1]
        ).resource_metrics
        assert metrics.resource == logs[0].resource
        values = _measurements(metrics, ArrService.RADARR, config.radarr[0].name)
        assert values["renamarr.media.discovered", "{item}"] == [
            (2, {"dry_run": False})
        ]
        scans = [
            (1, {"dry_run": False, "outcome": "success"}),
            (1, {"dry_run": False, "outcome": "failed"}),
        ]
        assert values["renamarr.scan.count", "{scan}"] == scans
        assert values["renamarr.scan.duration", "s"] == scans
    attrs = {attr.key: attr.value.string_value for attr in logs[0].resource.attributes}
    assert attrs["service.name"] == "synthetic"
    assert attrs["service.instance.id"]
    assert attrs.get("service.namespace") == namespace
    assert attrs["telemetry.sdk.language"] == "python"
    assert attrs["telemetry.sdk.name"] == "opentelemetry"
    assert attrs["telemetry.sdk.version"]
    records = [
        r for entry in logs for scope in entry.scope_logs for r in scope.log_records
    ]
    spans = [s for entry in traces for scope in entry.scope_spans for s in scope.spans]
    roots = {s.trace_id: s.span_id for s in spans if s.name == "renamarr.scan"}
    assert len(roots) == 2
    local = [json.loads(line) for line in stream.getvalue().splitlines()]
    summaries = [
        r for r in records if r.body.string_value.startswith("Finished Renamarr")
    ]
    assert len(summaries) == 2
    for summary in summaries:
        assert summary.span_id == roots[summary.trace_id]
        assert any(
            e.get("trace_id") == summary.trace_id.hex()
            and e.get("span_id") == summary.span_id.hex()
            and e["message"] == summary.body.string_value
            for e in local
        )
        assert any(
            attr.key == "renamarr.items_found" and attr.value.int_value == 1
            for attr in summary.attributes
        )
    [failure] = [r for r in records if r.body.string_value == "Arr operation failed"]
    assert any(
        s.name == "renamarr.file_renames" and s.span_id == failure.span_id
        for s in spans
    )


def test_rejected_export_preserves_configuration_exit(
    receiver: dict[str, list[bytes]],
    mocker: MockerFixture,
    restore_default_logger: None,
) -> None:
    os.environ["OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"] = (
        os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] + "/reject"
    )
    os.environ["OTEL_TRACES_EXPORTER"] = "none"
    mocker.patch(
        "main.configparser.get_config",
        side_effect=ConfigFileNotFoundError("private detail"),
    )
    with pytest.raises(SystemExit) as error:
        Main().start()
    assert error.value.code == 1
    assert set(receiver) == {"/reject"}
    assert b"private" not in receiver["/reject"][0]


@pytest.mark.parametrize(
    ("detail", "disabled", "exclude"),
    [
        ("compact", "", ""),
        ("full", "", ""),
        ("full", "renamarr_items,renamarr_polling", ""),
        ("full", "urllib3", ""),
        ("full", "", "ids"),
        ("full", "", "commands"),
        ("full", "", "http"),
        ("full", "", "errors"),
        (
            "full",
            "",
            "titles,paths,ids,host,query,errors,instance,commands,batches,http",
        ),
    ],
)
def test_generated_arr_clients_export_only_safe_http_spans(
    receiver: dict[str, list[bytes]],
    detail: str,
    disabled: str,
    exclude: str,
    mocker: MockerFixture,
    restore_default_logger: None,
) -> None:
    os.environ.update(
        RENAMARR_TRACE_DETAIL=detail,
        RENAMARR_TRACE_EXCLUDE=exclude,
        OTEL_PYTHON_DISABLED_INSTRUMENTATIONS=disabled,
        OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_CLIENT_REQUEST=".*",
        OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_CLIENT_RESPONSE=".*",
    )
    config = configparser.get_config(
        CONFIG_SCHEMA, config_dir="tests/fixtures", file_name="disabled.yml"
    )
    synthetic_key = uuid4().hex
    for instance in (config.sonarr[0], config.radarr[0]):
        instance.api_key = synthetic_key
        instance.url = (
            f"{os.environ['OTEL_EXPORTER_OTLP_ENDPOINT']}/private/{instance.name}"
        )
        instance.renamarr.enabled = True
        instance.renamarr.schedule.enabled = False
        instance.renamarr.analyze_files = True
        instance.renamarr.rename_folders = False
        instance.renamarr.log_to_file = False
    mocker.patch("main.configparser.get_config", return_value=config)

    Main().start()

    exported = [
        body for route in ("/v1/logs", "/v1/traces") for body in receiver[route]
    ]
    assert all(
        synthetic_key.encode() not in body
        and b"private header" not in body
        and b"private error" not in body
        and b"127.0.0.1:" not in body
        and b"RescanMovie" not in body
        and b"RescanSeries" not in body
        for body in exported
    )
    assert all(
        b"Sample Title" not in body
        and b"/media/sample" not in body
        and b"127.0.0.1" not in body
        for body in receiver["/v1/logs"]
    )
    spans = {
        span.span_id: span
        for body in receiver["/v1/traces"]
        for resource in ExportTraceServiceRequest.FromString(body).resource_spans
        for scope in resource.scope_spans
        for span in scope.spans
    }
    requests = {
        path: headers
        for path, headers in receiver.items()
        if path.startswith("/private/")
    }
    assert len(requests) == 10
    clients = [s for s in spans.values() if s.kind == s.SPAN_KIND_CLIENT]
    waits = [s for s in spans.values() if s.name == "renamarr.command.wait"]
    polls = [s for s in clients if s.name == "GET /api/v3/command/{id}"]
    assert len(waits) == (0 if "renamarr_polling" in disabled else 2)
    assert len(polls) == (2 if detail == "full" and disabled != "urllib3" else 0)
    groups = set(exclude.split(","))
    for span in spans.values():
        fields = {a.key: a.value for a in span.attributes}
        assert "renamarr.command.id" not in fields
        if span.name in {"renamarr.command.wait", "GET /api/v3/command/{id}"}:
            if groups & {"ids", "commands"}:
                assert "renamarr.command_id" not in fields
            else:
                assert fields["renamarr.command_id"].int_value == 731
            if "commands" in groups:
                assert "renamarr.command" not in fields
                assert "renamarr.poll_attempts" not in fields
            else:
                assert fields["renamarr.command"].string_value == "analysis"
                if span.name == "renamarr.command.wait":
                    assert fields["renamarr.poll_attempts"].int_value == 1
        else:
            assert "renamarr.command_id" not in fields
    if exclude:
        assert len(clients) == 10
        for span in clients:
            fields = {a.key: a.value for a in span.attributes}
            method, template = span.name.split()
            assert fields["http.request.method"].string_value == method
            assert fields["url.template"].string_value == template
            failed = (
                template.endswith("/rename")
                and fields["renamarr.service"].string_value == "sonarr"
            )
            assert fields["http.response.status_code"].int_value == (
                400 if failed else 200
            )
            assert ("error.type" in fields) == (failed and "errors" not in groups)
            assert "exception.message" not in fields
            assert ("url.path" in fields) == groups.isdisjoint(
                {"ids", "commands", "http", "paths"}
            )
            assert ("url.scheme" in fields) == ("http" not in groups)
            if template.endswith("/rename"):
                assert ("url.query" in fields) == groups.isdisjoint(
                    {"ids", "http", "query"}
                )
                assert ("renamarr.media.id" in fields) == ("ids" not in groups)
        if "," not in exclude:
            return
        assert any(span.name == "renamarr.item" for span in spans.values())
        for span in spans.values():
            fields = {a.key for a in span.attributes}
            assert fields.isdisjoint(
                {
                    "server.address",
                    "server.port",
                    "renamarr.instance",
                    "error.type",
                    "exception.message",
                    "renamarr.command",
                    "renamarr.command_id",
                    "renamarr.poll_attempts",
                    "renamarr.media.title",
                    "renamarr.media.path",
                    "renamarr.media.id",
                    "url.path",
                    "url.query",
                    "url.scheme",
                    "user_agent.original",
                    "http.response.body.size",
                }
            )
        assert all(
            b"Sample Title" not in body
            and b"/media/sample" not in body
            and b"127.0.0.1" not in body
            and b"movieId=91824" not in body
            and b"seriesId=91824" not in body
            for body in receiver["/v1/traces"]
        )
        return
    for span in spans.values():
        addresses = [
            a.value.string_value for a in span.attributes if a.key == "server.address"
        ]
        if span.name == "renamarr.item" or span.kind == span.SPAN_KIND_CLIENT:
            assert addresses == ["127.0.0.1"]
        else:
            assert not addresses
        media = {
            attr.key: attr.value.string_value or attr.value.int_value
            for attr in span.attributes
            if attr.key.startswith("renamarr.media.")
        }
        if span.name in {"renamarr.item", "GET /api/v3/rename"}:
            assert media == {
                "renamarr.media.id": 91824,
                "renamarr.media.title": "Sample Title",
                "renamarr.media.path": "/media/sample",
            }
        else:
            assert not media
    if disabled == "urllib3":
        assert not clients
        assert all(headers == [b""] for headers in requests.values())
        return
    if detail == "compact":
        assert not any(s.name == "renamarr.item" for s in spans.values())
        assert sorted(s.name for s in clients) == [
            "GET /api/v3/rename",
            "POST /api/v3/command",
            "POST /api/v3/command",
        ]
        for phase in (
            "renamarr.analysis",
            "renamarr.discovery",
            "renamarr.file_renames",
        ):
            summaries = [
                {a.key: a.value.int_value for a in s.attributes}
                for s in spans.values()
                if s.name == phase
            ]
            assert len(summaries) == 2
            assert all(
                s["renamarr.http.requests"]
                == (3 if phase == "renamarr.analysis" else 1)
                for s in summaries
            )
            assert sum(s["renamarr.http.failed"] for s in summaries) == int(
                phase == "renamarr.file_renames"
            )
    else:
        assert len(clients) == len(requests)
    for path, (header,) in requests.items():
        _, trace_id, span_id, _ = header.decode().split("-")
        if detail == "compact" and bytes.fromhex(span_id) not in spans:
            continue
        span = spans[bytes.fromhex(span_id)]
        assert span.trace_id.hex() == trace_id
        parent = spans[span.parent_span_id]
        assert span.trace_id == parent.trace_id
        _, _, service, route = path.partition("?")[0].split("/", 3)
        template = "/" + route.replace("/731", "/{id}")
        method = "POST" if path.endswith("/command") else "GET"
        assert span.name == f"{method} {template}"
        assert not span.events and not span.status.message
        fields = {attr.key: attr.value for attr in span.attributes}
        assert fields["renamarr.service"].string_value == service
        assert fields["renamarr.instance"].string_value == service
        assert fields["url.template"].string_value == template
        assert fields["url.scheme"].string_value == "http"
        assert fields["url.path"].string_value == path.partition("?")[0]
        assert fields["server.port"].int_value == int(
            os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"].split(":")[-1]
        )
        assert fields["network.protocol.version"].string_value
        assert fields["http.response.body.size"].int_value > 0
        assert (
            fields["http.response.header.content_type"].string_value
            == "application/json"
        )
        if method == "POST":
            assert fields["http.request.body.size"].int_value > 0
        if "/rename" in path:
            assert fields["url.query"].string_value == path.partition("?")[2]
        assert (
            fields["renamarr.operation"].string_value
            == {
                "/api/v3/command": "start_analysis",
                "/api/v3/command/{id}": "command_status",
                "/api/v3/movie": "list_movies",
                "/api/v3/series": "list_series",
                "/api/v3/config/mediamanagement": "media_settings",
                "/api/v3/rename": "file_preview",
            }[template]
        )
        assert fields.keys() <= {
            "server.address",
            "server.port",
            "url.scheme",
            "url.path",
            "url.query",
            "http.request.body.size",
            "http.response.body.size",
            "http.request.header.content_type",
            "http.response.header.content_type",
            "network.protocol.version",
            "user_agent.original",
            "exception.message",
            "renamarr.service",
            "renamarr.instance",
            "url.template",
            "renamarr.operation",
            "renamarr.media.id",
            "renamarr.command",
            "renamarr.command_id",
            "renamarr.media.title",
            "renamarr.media.path",
            "http.request.method",
            "http.response.status_code",
            "error.type",
        }
        assert fields["http.request.method"].string_value == method
        code = fields["http.response.status_code"]
        failed = "/sonarr/" in path and "/rename" in path
        assert code.int_value == (400 if failed else 200)
        if failed:
            assert fields["error.type"].string_value == "400"
            assert fields["exception.message"].string_value == "Bad Request"
        if path.endswith("/731") and not disabled:
            assert parent.name == "renamarr.command.wait"
        elif "/rename" in path:
            assert parent.name == (
                "renamarr.file_renames"
                if disabled or detail == "compact"
                else "renamarr.item"
            )
        elif path.endswith(("/movie", "/series")):
            assert parent.name == "renamarr.discovery"
        else:
            assert parent.name == "renamarr.analysis"


def test_http_response_and_transport_status(
    receiver: dict[str, list[bytes]], mocker: MockerFixture
) -> None:
    connect = connection.create_connection

    def fail_arr(address: tuple[str, int], *args, **kwargs):
        if address[0] == "arr.test":
            raise OSError("synthetic transport failure")
        return connect(address, *args, **kwargs)

    mocker.patch.object(connection, "create_connection", fail_arr)
    endpoint = os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"]
    with (
        telemetry(TelemetrySettings(traces=True, full_trace=True)) as signals,
        bound_contextvars(service="sonarr", instance="synthetic"),
        arr_api_call.set(ArrOperation.FILE_PREVIEW),
        urllib3.PoolManager() as client,
        pytest.raises(ValueError, match="synthetic scan failure"),
        operation_span(
            signals.tracer,
            "renamarr.scan",
            {"renamarr.service": "sonarr", "renamarr.dry_run": False},
        ),
    ):
        assert os.getenv(_OPT_IN) == _STARTUP_MODE
        with arr_destination.set(endpoint):
            for prefix in ("ok", "private/sonarr", "unavailable"):
                client.request(
                    "GET", f"{endpoint}/{prefix}/api/v3/rename", retries=False
                )
            with pytest.raises(urllib3.exceptions.ProtocolError):
                client.request(
                    "GET",
                    f"{endpoint}/incomplete/api/v3/rename",
                    retries=False,
                    preload_content=False,
                )
        with (
            arr_destination.set("http://arr.test"),
            pytest.raises(urllib3.exceptions.NewConnectionError),
        ):
            client.request("GET", "http://arr.test/api/v3/rename", retries=False)
        raise ValueError("synthetic scan failure")

    assert os.getenv(_OPT_IN) == _STARTUP_MODE
    spans = [
        (scope, span)
        for body in receiver["/v1/traces"]
        for resource in ExportTraceServiceRequest.FromString(body).resource_spans
        for scope in resource.scope_spans
        for span in scope.spans
    ]
    *requests, (scan_scope, scan) = spans
    assert scan_scope.scope.name == "renamarr"
    assert scan_scope.schema_url == ""
    assert scan.name == "renamarr.scan"
    assert {a.key: a.value.string_value for a in scan.attributes}[
        "error.type"
    ] == "ValueError"
    expected = [
        (200, None),
        (400, "400"),
        (503, "503"),
        (200, "transport_error"),
        (None, "transport_error"),
    ]
    instrumentor_version = version("opentelemetry-instrumentation-urllib3")
    for (scope, span), (status, error) in zip(requests, expected, strict=True):
        assert scope.schema_url == "https://opentelemetry.io/schemas/1.21.0"
        assert scope.scope.name == "opentelemetry.instrumentation.urllib3"
        assert scope.scope.version == instrumentor_version
        assert not scope.scope.attributes
        assert span.name == "GET /api/v3/rename"
        assert not span.events and not span.status.message
        fields = {a.key: a.value for a in span.attributes}
        assert fields["http.request.method"].string_value == "GET"
        assert {"http.method", "http.status_code"}.isdisjoint(fields)
        if status is None:
            assert "http.response.status_code" not in fields
        else:
            assert fields["http.response.status_code"].int_value == status
        if error is None:
            assert span.status.code == span.status.STATUS_CODE_UNSET
            assert "error.type" not in fields
        else:
            assert span.status.code == span.status.STATUS_CODE_ERROR
            assert fields["error.type"].string_value == error
