import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
from threading import Barrier
from uuid import uuid4

import pytest
import urllib3
from opentelemetry.instrumentation.urllib3 import URLLib3Instrumentor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from pytest_mock import MockerFixture

from renamarr.adapter_factory import ArrService, create_arr_adapter
from renamarr.models.media import MediaItem
from renamarr.models.scan import ScanPhase
from renamarr.telemetry.configuration import TelemetrySettings, telemetry
from renamarr.telemetry.fields import arr_api_key, redact
from renamarr.telemetry.http import (
    ArrOperation,
    _filtered_url,
    arr_api_call,
    arr_destination,
    server_attributes,
)
from renamarr.telemetry.tracing import item_span, phase_span


@pytest.fixture
def sink(mocker: MockerFixture) -> InMemorySpanExporter:
    exporter = InMemorySpanExporter()
    mocker.patch(
        "renamarr.telemetry.configuration.OTLPSpanExporter", return_value=exporter
    )
    return exporter


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://synthetic@arr.example.test:8989/base?query=private#frag",
            {"server.address": "arr.example.test"},
        ),
        ("http://[2001:db8::1]:7878", {"server.address": "2001:db8::1"}),
        ("http://[invalid", {}),
    ],
)
def test_server_attributes_only_include_the_configured_host(
    url: str, expected: dict[str, str]
) -> None:
    with arr_destination.set(url):
        assert server_attributes() == expected


def test_redact_removes_url_credentials_without_an_active_key() -> None:
    assert (
        redact("Failed https://example:p%40ss@arr.test/path and http://user@[::1]:80")
        == "Failed https://[REDACTED]@arr.test/path and http://[REDACTED]@[::1]:80"
    )


@pytest.mark.parametrize("host", ["[2001:db8::1]", "2001:db8::1"])
def test_ipv6_filter_preserves_port_and_base_path_boundaries(host: str) -> None:
    with (
        arr_destination.set("http://[2001:db8::1]:8989/base"),
        arr_api_call.set(ArrOperation.FILE_PREVIEW),
    ):
        assert (
            _filtered_url(f"http://{host}:8989/base/api")
            == "http://arr.invalid/base/api?"
        )
        assert _filtered_url(f"http://{host}:8990/base/api") == "excluded"
        assert _filtered_url(f"http://{host}:8989/base-other/api") == "excluded"


def test_unscoped_client_spans_are_discarded(sink: InMemorySpanExporter) -> None:
    with (
        telemetry(TelemetrySettings(traces=True)) as signals,
        signals.tracer.start_as_current_span("unrelated", kind=SpanKind.CLIENT),
    ):
        pass
    assert not sink.get_finished_spans()


@pytest.mark.parametrize("service", ArrService)
def test_compact_trace_includes_slow_preview_body_download(
    service: ArrService, sink: InMemorySpanExporter, mocker: MockerFixture
) -> None:
    clock = mocker.patch("opentelemetry.sdk.trace.time_ns", return_value=1)

    class SlowBody(BytesIO):
        def read(self, size: int | None = -1, /) -> bytes:
            clock.return_value += 600_000_000
            return super().read(size)

    response = urllib3.HTTPResponse(
        body=SlowBody(b"[]"), preload_content=False, status=200
    )
    mocker.patch.object(
        urllib3.HTTPConnectionPool, "_make_request", return_value=response
    )
    with (
        telemetry(TelemetrySettings(traces=True)) as signals,
        phase_span(signals.tracer, ScanPhase.FILE_RENAMES),
        arr_destination.set("http://arr.test"),
        closing(
            create_arr_adapter(service, arr_destination.get(), uuid4().hex)
        ) as adapter,
    ):
        assert (
            adapter.get_file_rename_candidate(MediaItem(1, "Sample", "/sample")) is None
        )
    request, phase = sink.get_finished_spans()
    assert request.name == "GET /api/v3/rename"
    assert request.end_time == 600_000_001
    assert phase.attributes and phase.attributes["renamarr.http.total_ms"] == 600
    assert phase.attributes["renamarr.http.slow"] == 1


def test_incomplete_body_is_a_transport_error_after_successful_headers(
    sink: InMemorySpanExporter, mocker: MockerFixture
) -> None:
    body = BytesIO()
    mocker.patch.object(body, "read", side_effect=OSError("private"))
    mocker.patch.object(
        urllib3.HTTPConnectionPool,
        "_make_request",
        return_value=urllib3.HTTPResponse(body=body, preload_content=False, status=200),
    )
    with (
        telemetry(TelemetrySettings(traces=True)) as signals,
        phase_span(signals.tracer, ScanPhase.DISCOVERY),
        arr_destination.set("http://arr.test"),
        closing(
            create_arr_adapter(ArrService.SONARR, arr_destination.get(), uuid4().hex)
        ) as adapter,
        pytest.raises(urllib3.exceptions.ProtocolError),
    ):
        adapter.list_media_items()
    request, phase = sink.get_finished_spans()
    assert request.status.status_code == StatusCode.ERROR
    assert request.attributes and request.attributes["error.type"] == "transport_error"
    assert request.attributes["http.response.status_code"] == 200
    assert "http.status_code" not in request.attributes
    assert not request.events and not request.status.description
    assert phase.attributes and phase.attributes["renamarr.http.failed"] == 1


@pytest.mark.parametrize(
    "mode", [None, "", "http", "http/dup", "http,http/dup", "database"]
)
def test_http_export_at_startup(mode: str | None) -> None:
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--no-cov",
            "-q",
            "tests/telemetry/test_otlp_delivery.py::test_http_response_and_transport_status",
        ],
        env={} if mode is None else {"OTEL_SEMCONV_STABILITY_OPT_IN": mode},
        check=True,
    )


def test_canonical_http_fields_take_precedence(sink: InMemorySpanExporter) -> None:
    with (
        telemetry(TelemetrySettings(traces=True)) as signals,
        arr_api_call.set(ArrOperation.FILE_PREVIEW),
        signals.tracer.start_as_current_span("GET", kind=SpanKind.CLIENT) as span,
    ):
        span.set_attributes(
            {
                "http.request.method": "GET",
                "http.method": "POST",
                "http.response.status_code": 503,
                "http.status_code": 200,
            }
        )
        span.set_status(StatusCode.ERROR)
    [request] = sink.get_finished_spans()
    assert request.attributes
    assert request.attributes["http.request.method"] == "GET"
    assert request.attributes["http.response.status_code"] == 503
    assert request.attributes["error.type"] == "503"
    assert {"http.method", "http.status_code"}.isdisjoint(request.attributes)


@pytest.mark.parametrize("limit", [3, 128])
def test_http_enrichment_respects_sdk_attribute_limits(
    limit: int, sink: InMemorySpanExporter, mocker: MockerFixture
) -> None:
    mocker.patch.dict(
        os.environ,
        OTEL_SPAN_ATTRIBUTE_COUNT_LIMIT=str(limit),
        OTEL_SPAN_ATTRIBUTE_VALUE_LENGTH_LIMIT="12",
    )
    item = MediaItem(1, "Sample Movie Title", "/media/Sample Movie Title")
    with (
        telemetry(TelemetrySettings(traces=True, full_trace=True)) as signals,
        arr_destination.set("http://arr.test"),
        item_span(signals.tracer, "file_preview", item),
        arr_api_call.set(ArrOperation.FILE_PREVIEW),
        signals.tracer.start_as_current_span("GET", kind=SpanKind.CLIENT),
    ):
        pass
    request, parent = sink.get_finished_spans()
    assert request.attributes and len(request.attributes) <= limit
    if limit == 128:
        assert parent.attributes
        for field in ("renamarr.media.title", "renamarr.media.path"):
            assert request.attributes[field] == parent.attributes[field]
            assert len(str(request.attributes[field])) == 12


def test_compact_trace_summarizes_fast_calls_and_keeps_slow_requests(
    sink: InMemorySpanExporter,
) -> None:
    with (
        telemetry(TelemetrySettings(traces=True)) as signals,
        phase_span(signals.tracer, ScanPhase.FILE_RENAMES),
        arr_api_call.set(ArrOperation.FILE_PREVIEW),
    ):
        for duration_ms in [5] * 2190 + [499, 500]:
            request = signals.tracer.start_span(
                "GET", kind=SpanKind.CLIENT, start_time=1
            )
            request.end(end_time=1 + duration_ms * 1_000_000)
    slow, phase = sink.get_finished_spans()
    assert slow.name == "GET /api/v3/rename"
    assert slow.parent == phase.context
    assert phase.attributes == {
        "renamarr.phase": "file_renames",
        "renamarr.http.requests": 2192,
        "renamarr.http.slow": 1,
        "renamarr.http.failed": 0,
        "renamarr.http.total_ms": 11949,
        "renamarr.http.max_ms": 500,
    }


def test_external_instrumentation_remains_owned_by_caller(
    sink: InMemorySpanExporter,
) -> None:
    instrumentor = URLLib3Instrumentor()
    instrumentor.instrument()
    try:
        with telemetry(TelemetrySettings(traces=True)):
            assert instrumentor.is_instrumented_by_opentelemetry
        assert instrumentor.is_instrumented_by_opentelemetry
    finally:
        instrumentor.uninstrument()


@pytest.mark.parametrize("sampled", [True, False])
def test_transport_errors_are_sanitized_and_respect_sampling(
    sampled: bool, sink: InMemorySpanExporter, mocker: MockerFixture
) -> None:
    if not sampled:
        mocker.patch.dict(os.environ, OTEL_TRACES_SAMPLER="always_off")
    mocker.patch.object(
        urllib3.HTTPConnectionPool, "_make_request", side_effect=RuntimeError("private")
    )
    with (
        telemetry(TelemetrySettings(traces=True)) as signals,
        signals.tracer.start_as_current_span("scan"),
        arr_destination.set("http://arr.test:80"),
        arr_api_call.set(ArrOperation.FILE_PREVIEW),
        urllib3.PoolManager() as client,
        pytest.raises(RuntimeError, match="private"),
    ):
        client.request(
            "GET",
            "http://arr.test/api/v3/rename?apiKey=private&X-Api-Key=private&api_key=private&movieId=7&movieId=8",
        )
    assert not URLLib3Instrumentor().is_instrumented_by_opentelemetry
    if not sampled:
        assert not sink.get_finished_spans()
        return
    request, parent = sink.get_finished_spans()
    assert request.parent == parent.context
    assert request.status.status_code == StatusCode.ERROR
    assert request.attributes and request.attributes["error.type"] == "transport_error"
    assert request.attributes["server.address"] == "arr.test"
    assert request.attributes["url.query"] == "movieId=7&movieId=8"
    assert not request.events and not request.status.description
    assert "private" not in str(request.attributes)


def test_only_active_arr_requests_propagate_across_concurrent_scans(
    sink: InMemorySpanExporter, mocker: MockerFixture
) -> None:
    barrier = Barrier(2)
    send = mocker.patch.object(urllib3.HTTPConnectionPool, "_make_request")
    send.side_effect = lambda *args, **kwargs: urllib3.HTTPResponse(
        status=200, body=b"[]"
    )

    def scan(base: str, other: str) -> None:
        with (
            signals.tracer.start_as_current_span(base),
            arr_destination.set(base),
            urllib3.PoolManager() as client,
        ):
            barrier.wait(timeout=5)
            client.request("GET", base + "/outside")
            with arr_api_call.set(ArrOperation.FILE_PREVIEW):
                client.request("GET", base + "/inside")
                client.request("GET", other + "/unrelated")
                with arr_destination.set("http://arr.test:invalid"):
                    client.request("GET", base + "/invalid")

    with (
        telemetry(TelemetrySettings(traces=True, full_trace=True)) as signals,
        ThreadPoolExecutor(2) as pool,
    ):
        first = "http://arr.test/one"
        second = "http://arr.test/one-more"
        jobs = [pool.submit(scan, first, second), pool.submit(scan, second, first)]
        for job in jobs:
            job.result()
    spans = sink.get_finished_spans()
    assert len(spans) == 4
    roots = {s.context.span_id for s in spans if s.context and s.parent is None}
    assert len(roots) == 2
    assert {
        s.parent.span_id for s in spans if s.parent and s.name == "GET /api/v3/rename"
    } == roots
    assert send.call_count == 8
    for call in send.call_args_list:
        assert ("traceparent" in call.kwargs["headers"]) == call.args[2].endswith(
            "/inside"
        )


def test_exclusions_apply_to_application_and_http_spans_without_changing_outcomes(
    mocker: MockerFixture, sink: InMemorySpanExporter
) -> None:
    mocker.patch.dict(
        os.environ,
        OTEL_EXPORTER_OTLP_TRACES_ENDPOINT="http://collector.test/traces",
        RENAMARR_TRACE_EXCLUDE="paths,host,instance,errors",
    )
    with (
        telemetry(TelemetrySettings.from_environment()) as signals,
        arr_destination.set("https://arr.test"),
        arr_api_key.set("sample/key value"),
        signals.tracer.start_as_current_span(
            "scan", attributes={"renamarr.instance": "example"}
        ),
        item_span(
            signals.tracer,
            "file_preview",
            MediaItem(3, "sample/key value", "/media/sample"),
        ),
        arr_api_call.set(ArrOperation.FILE_PREVIEW),
        signals.tracer.start_as_current_span("GET", kind=SpanKind.CLIENT) as request,
    ):
        request.set_status(StatusCode.ERROR)
        assert (
            redact("sample%2Fkey+value sample%2Fkey%20value") == "[REDACTED] [REDACTED]"
        )
    http, item, scan = sink.get_finished_spans()
    assert scan.attributes == {}
    assert http.status.status_code == StatusCode.ERROR
    for span in (http, item):
        assert (
            span.attributes and span.attributes["renamarr.media.title"] == "[REDACTED]"
        )
        assert span.attributes.keys().isdisjoint(
            {"renamarr.media.path", "server.address", "renamarr.instance", "error.type"}
        )
