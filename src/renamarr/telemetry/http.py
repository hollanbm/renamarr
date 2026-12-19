from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import Enum
from urllib.parse import urlsplit

from opentelemetry.instrumentation.urllib3 import URLLib3Instrumentor
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import SpanKind, Status, StatusCode
from structlog.contextvars import get_contextvars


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
}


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


class RenamarrSpanProcessor(BatchSpanProcessor):
    """Restrict automatic client spans to operational data before queueing."""

    def on_end(self, span: ReadableSpan) -> None:
        """Discard connection details, exception events and status descriptions."""
        if span.kind == SpanKind.CLIENT:
            call = arr_api_call.get()
            if call is None:
                return
            context = get_contextvars()
            attributes = {
                key: value
                for key, value in (span.attributes or {}).items()
                if key in _HTTP_FIELDS
            }
            attributes["url.template"] = call.route
            attributes["renamarr.operation"] = call.operation
            for key in ("service", "instance"):
                if isinstance(value := context.get(key), str):
                    attributes[f"renamarr.{key}"] = value
            if span.status.status_code == StatusCode.ERROR:
                attributes["error.type"] = str(
                    attributes.get(
                        "http.response.status_code",
                        attributes.get("http.status_code", "transport_error"),
                    )
                )
            span = ReadableSpan(
                name=f"{span.name} {call.route}",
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
        super().on_end(span)
