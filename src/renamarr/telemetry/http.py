from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import Enum
from urllib.parse import parse_qsl, urlencode, urlsplit

from opentelemetry.attributes import BoundedAttributes
from opentelemetry.sdk.trace import ReadableSpan, SpanLimits, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.util.instrumentation import InstrumentationScope
from opentelemetry.semconv.schemas import Schemas
from opentelemetry.trace import Span, SpanKind, Status, StatusCode
from structlog.contextvars import get_contextvars
from urllib3 import HTTPConnectionPool, HTTPResponse
lazy from opentelemetry.instrumentation.urllib3 import RequestInfo, URLLib3Instrumentor

from renamarr.telemetry.fields import operation_attributes, redact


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
_HTTP_FIELDS = {
    "http.method",
    "http.request.method",
    "http.status_code",
    "http.response.status_code",
    "server.port",
    "url.scheme",
    "url.path",
    "url.query",
    "network.protocol.version",
    "http.request.body.size",
    "http.response.body.size",
    "http.request.header.content_type",
    "http.response.header.content_type",
    "user_agent.original",
    "exception.message",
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
    host = destination.hostname or ""
    # urllib3 pool hosts omit IPv6 brackets, while absolute URLs retain them.
    if ":" in host and url.startswith(f"{destination.scheme}://["):
        host = f"[{host}]"
    origin = f"{destination.scheme}://{host}{suffix}"
    if not url.startswith(f"{origin}{destination.path.rstrip('/')}/"):
        return "excluded"
    path, _, query = url.removeprefix(origin).partition("?")
    params = [
        (redact(name), redact(value))
        for name, value in parse_qsl(query, keep_blank_values=True)
        if name.lower().replace("-", "").replace("_", "") not in {"apikey", "xapikey"}
    ]
    # The instrumentor passes this URL to the request hook before trace propagation.
    return f"http://arr.invalid{redact(path)}?{urlencode(params)}"


def _request_metadata(
    span: Span, pool: HTTPConnectionPool, request: RequestInfo
) -> None:
    url = urlsplit(request.url)
    span.set_attribute("url.scheme", pool.scheme)
    span.set_attribute("url.path", url.path)
    if url.query:
        span.set_attribute("url.query", url.query)
    span.set_attribute(
        "server.port", pool.port or (443 if pool.scheme == "https" else 80)
    )
    headers = request.headers or {}
    if agent := headers.get("User-Agent"):
        span.set_attribute("user_agent.original", redact(agent))
    if content_type := headers.get("Content-Type"):
        span.set_attribute("http.request.header.content_type", redact(content_type))
    body = request.body
    if isinstance(body, str):
        body = body.encode()
    if isinstance(body, bytes):
        span.set_attribute("http.request.body.size", len(body))


def _response_metadata(
    span: Span, _pool: HTTPConnectionPool, response: HTTPResponse
) -> None:
    # Both generated clients defer every body read. Cache it before the span ends.
    _ = response.data
    if response.version:
        major, minor = divmod(response.version, 10)
        span.set_attribute("network.protocol.version", f"{major}.{minor}")
    if content_type := response.headers.get("Content-Type"):
        span.set_attribute("http.response.header.content_type", redact(content_type))
    if size := response.headers.get("Content-Length"):
        span.set_attribute("http.response.body.size", int(size))
    if response.status >= 400 and response.reason:
        span.set_attribute("exception.message", redact(response.reason))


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
        request_hook=_request_metadata,
        response_hook=_response_metadata,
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
        self,
        exporter: SpanExporter,
        *,
        limits: SpanLimits,
        full_trace: bool,
        excluded: frozenset[str],
    ) -> None:
        super().__init__(exporter)
        self._limits = limits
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
        scope = span.instrumentation_scope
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
            for legacy, canonical in (
                ("http.method", "http.request.method"),
                ("http.status_code", "http.response.status_code"),
            ):
                if legacy in attributes:
                    attributes.setdefault(canonical, attributes.pop(legacy))
            if scope and scope.name == URLLib3Instrumentor.__module__:
                scope = InstrumentationScope(
                    name=scope.name,
                    version=scope.version,
                    schema_url=Schemas.V1_21_0.value,
                    attributes=scope.attributes,
                )
            attributes["url.template"] = call.route
            attributes["renamarr.operation"] = call.operation
            attributes.update(server_attributes())
            if details := operation_attributes.get():
                attributes.update(details)
            for key in ("service", "instance"):
                if isinstance(value := context.get(key), str):
                    attributes[f"renamarr.{key}"] = redact(value)
            if span.status.status_code == StatusCode.ERROR:
                status = attributes.get("http.response.status_code")
                attributes["error.type"] = (
                    str(status)
                    if isinstance(status, int) and status >= 400
                    else "transport_error"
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
                attributes=BoundedAttributes(
                    maxlen=self._limits.max_span_attributes,
                    attributes=attributes,
                    max_value_len=self._limits.max_span_attribute_length,
                ),
                kind=span.kind,
                status=Status(span.status.status_code),
                start_time=span.start_time,
                end_time=span.end_time,
                instrumentation_scope=scope,
            )
        )
