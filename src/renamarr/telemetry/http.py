from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlsplit

from opentelemetry.instrumentation.urllib3 import URLLib3Instrumentor
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.trace import Span, SpanKind, Status, StatusCode
from structlog.contextvars import get_contextvars

from renamarr.telemetry.fields import redact


class ArrOperation(Enum):
    """Static operation names and route templates for generated Arr clients."""

    LIST_MOVIES = "list_movies", "/api/v3/movie"
    LIST_SERIES = "list_series", "/api/v3/series"
    MEDIA_SETTINGS = "media_settings", "/api/v3/config/mediamanagement"
    START_ANALYSIS = "start_analysis", "/api/v3/command"
    COMMAND_STATUS = "command_status", "/api/v3/command/{id}"
    FILE_PREVIEW = "file_preview", "/api/v3/rename"
    START_FILE_RENAME = "start_file_rename", "/api/v3/command"
    ROOT_FOLDERS = "root_folders", "/api/v3/rootfolder"
    MOVIE_FOLDER = "movie_folder", "/api/v3/movie/{id}/folder"
    SERIES_FOLDER = "series_folder", "/api/v3/series/{id}/folder"
    LIST_COMMANDS = "list_commands", "/api/v3/command"
    MOVE_MOVIES = "move_movies", "/api/v3/movie/editor"
    MOVE_SERIES = "move_series", "/api/v3/series/editor"
    START_FOLDER_RESCAN = "start_folder_rescan", "/api/v3/command"

    def __init__(self, operation: str, route: str) -> None:
        self.operation = operation
        self.route = route


arr_destination = ContextVar("arr_destination", default="")
arr_api_call = ContextVar[ArrOperation | None]("arr_api_call", default=None)
media_attributes = ContextVar[dict[str, str] | None]("media_attributes", default=None)
_HTTP_FIELDS = {
    "http.method",
    "http.request.method",
    "http.status_code",
    "http.response.status_code",
}


def server_attributes() -> dict[str, str]:
    """Identify the configured Arr host without exposing its full URL."""
    try:
        hostname = urlsplit(arr_destination.get()).hostname
    except ValueError:
        return {}
    return {"server.address": redact(hostname)} if hostname else {}


def _filtered_url(url: str) -> str:
    """Exclude unrelated requests before urllib3 injects trace headers."""
    base = arr_destination.get()
    if not base or not arr_api_call.get():
        return "excluded"
    try:
        destination = urlsplit(base)
        port = destination.port
    except ValueError:
        return "excluded"
    default_port = {"http": 80, "https": 443}.get(destination.scheme)
    suffix = f":{port}" if port and port != default_port else ""
    origin = f"{destination.scheme}://{destination.hostname}{suffix}"
    if url.startswith(f"{origin}{destination.path.rstrip('/')}/"):
        return "http://arr.invalid/"
    return "excluded"


@contextmanager
def instrument_arr_http(provider: TracerProvider) -> Generator[None]:
    """Own the urllib3 wrapper only when it was installed by Renamarr."""
    instrumentor = URLLib3Instrumentor()
    if instrumentor.is_instrumented_by_opentelemetry:
        yield
        return
    instrumentor.instrument(
        tracer_provider=provider,
        url_filter=_filtered_url,
        excluded_urls="^excluded$",
        captured_request_headers=[],
        captured_response_headers=[],
    )
    try:
        yield
    finally:
        instrumentor.uninstrument()


_SLOW_REQUEST_NS = 500_000_000


@dataclass(slots=True)
class _HttpSummary:
    requests: int = 0
    failed: int = 0
    slow: int = 0
    total_ns: int = 0
    max_ns: int = 0


_summary = ContextVar[_HttpSummary | None]("http_summary", default=None)


@contextmanager
def summarize_http(phase: Span) -> Generator[None]:
    """Include all completed requests in phase totals, even on failed scans."""
    summary = _HttpSummary()
    with _summary.set(summary):
        try:
            yield
        finally:
            if summary.requests:
                phase.set_attributes(
                    {
                        "renamarr.http.requests": summary.requests,
                        "renamarr.http.failed": summary.failed,
                        "renamarr.http.slow": summary.slow,
                        "renamarr.http.total_ms": summary.total_ns / 1_000_000,
                        "renamarr.http.max_ms": summary.max_ns / 1_000_000,
                    }
                )


class RenamarrSpanProcessor(BatchSpanProcessor):
    """Restrict automatic client spans to operational data before queueing."""

    def __init__(
        self, exporter: SpanExporter, *, full_trace: bool, excluded: frozenset[str]
    ) -> None:
        super().__init__(exporter)
        self._full_trace = full_trace
        self._excluded = excluded

    def _keep_request(self, span: ReadableSpan) -> bool:
        duration = (span.end_time or 0) - (span.start_time or 0)
        failed = span.status.status_code == StatusCode.ERROR
        slow = duration >= _SLOW_REQUEST_NS
        if summary := _summary.get():
            summary.requests += 1
            summary.failed += failed
            summary.slow += slow
            summary.total_ns += duration
            summary.max_ns = max(summary.max_ns, duration)
        return self._full_trace or failed or slow or span.name != "GET"

    def on_end(self, span: ReadableSpan) -> None:
        """Keep the Arr host and discard raw URLs, events and status descriptions."""
        name = span.name
        if span.kind == SpanKind.CLIENT:
            call = arr_api_call.get()
            if call is None or not self._keep_request(span):
                return
            context = get_contextvars()
            attributes = {
                key: value
                for key, value in (span.attributes or {}).items()
                if key in _HTTP_FIELDS
            }
            attributes["url.template"] = call.route
            attributes["renamarr.operation"] = call.operation
            attributes.update(server_attributes())
            if media := media_attributes.get():
                attributes.update(media)
            for key in ("service", "instance"):
                if isinstance(value := context.get(key), str):
                    attributes[f"renamarr.{key}"] = redact(value)
            if span.status.status_code == StatusCode.ERROR:
                attributes["error.type"] = str(
                    attributes.get(
                        "http.response.status_code",
                        attributes.get("http.status_code", "transport_error"),
                    )
                )
            name = f"{span.name} {call.route}"
        elif self._excluded:
            attributes = dict(span.attributes or {})
        else:
            super().on_end(span)
            return
        for field in self._excluded:
            attributes.pop(field, None)
        super().on_end(
            ReadableSpan(
                name=name,
                context=span.context,
                parent=span.parent,
                resource=span.resource,
                attributes=attributes,
                kind=span.kind,
                status=Status(span.status.status_code),
                start_time=span.start_time,
                end_time=span.end_time,
                instrumentation_scope=span.instrumentation_scope,
            )
        )
