import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import urllib3
from opentelemetry.instrumentation.urllib3 import URLLib3Instrumentor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from pytest_mock import MockerFixture

from renamarr.telemetry.configuration import TelemetrySettings, telemetry
from renamarr.telemetry.http import ArrOperation, arr_api_call, arr_destination


@pytest.fixture
def sink(mocker: MockerFixture) -> InMemorySpanExporter:
    exporter = InMemorySpanExporter()
    mocker.patch(
        "renamarr.telemetry.configuration.OTLPSpanExporter", return_value=exporter
    )
    return exporter


def test_unscoped_client_spans_are_discarded(sink: InMemorySpanExporter) -> None:
    with (
        telemetry(TelemetrySettings(traces=True)) as tracer,
        tracer.start_as_current_span("unrelated", kind=SpanKind.CLIENT),
    ):
        pass
    assert not sink.get_finished_spans()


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
        telemetry(TelemetrySettings(traces=True)) as tracer,
        tracer.start_as_current_span("scan"),
        arr_destination.set("http://arr.test:80"),
        arr_api_call.set(ArrOperation.FILE_PREVIEW),
        urllib3.PoolManager() as client,
        pytest.raises(RuntimeError, match="private"),
    ):
        client.request("GET", "http://arr.test/private?key=private")
    assert not URLLib3Instrumentor().is_instrumented_by_opentelemetry
    if not sampled:
        assert not sink.get_finished_spans()
        return
    request, parent = sink.get_finished_spans()
    assert request.parent == parent.context
    assert request.status.status_code == StatusCode.ERROR
    assert request.attributes and request.attributes["error.type"] == "transport_error"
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
            tracer.start_as_current_span(base),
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
        telemetry(TelemetrySettings(traces=True)) as tracer,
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
