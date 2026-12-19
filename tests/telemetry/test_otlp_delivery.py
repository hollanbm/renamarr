import json
import os
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
from threading import Thread

import pytest
import schedule
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from pyconfigparser import ConfigFileNotFoundError, configparser
from pytest_mock import MockerFixture

from config_schema import CONFIG_SCHEMA
from main import Main
from renamarr.exceptions import ArrOperationError
from renamarr.models.media import MediaItem
from renamarr.protocols import ArrAdapter


@pytest.fixture
def receiver(mocker: MockerFixture) -> Iterator[dict[str, list[bytes]]]:
    requests: dict[str, list[bytes]] = {}

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            assert self.headers["Content-Type"] == "application/x-protobuf"
            assert self.headers["X-Test"] == "loopback"
            requests.setdefault(self.path, []).append(body)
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


def test_otlp_delivery_for_initial_and_scheduled_jobs(
    receiver: dict[str, list[bytes]],
    mocker: MockerFixture,
    restore_default_logger: None,
) -> None:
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
    mocker.patch.object(
        Main, "_run_scheduler_forever", side_effect=lambda: schedule.get_jobs()[0].run()
    )

    Main().start()

    assert set(receiver) == {"/v1/logs", "/v1/traces"}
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
    attrs = {attr.key: attr.value.string_value for attr in logs[0].resource.attributes}
    assert attrs["service.name"] == "synthetic"
    assert attrs["service.namespace"] == "media"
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
