import re
from contextvars import ContextVar
from urllib.parse import quote, quote_plus

type TraceValues = dict[str, str | int | tuple[int, ...]]
operation_attributes = ContextVar[TraceValues | None](
    "operation_attributes", default=None
)
arr_api_key = ContextVar("arr_api_key", default="")

_GROUPS = {
    "titles": {"renamarr.media.title", "renamarr.batch.description"},
    "paths": {"renamarr.media.path", "renamarr.batch.root", "url.path"},
    "ids": {
        "renamarr.media.id",
        "renamarr.command.id",
        "renamarr.batch.item_ids",
        "renamarr.batch.file_ids",
        "url.path",
        "url.query",
    },
    "host": {"server.address", "server.port"},
    "instance": {"renamarr.instance"},
    "batches": {
        "renamarr.batch.description",
        "renamarr.batch.root",
        "renamarr.batch.item_ids",
        "renamarr.batch.file_ids",
        "renamarr.batch.item_count",
        "renamarr.batch.file_count",
    },
    "commands": {
        "renamarr.command",
        "renamarr.command.id",
        "renamarr.poll_attempts",
        "url.path",
    },
    "query": {"url.query"},
    "http": {
        "url.scheme",
        "url.path",
        "url.query",
        "network.protocol.version",
        "http.request.body.size",
        "http.response.body.size",
        "http.request.header.content_type",
        "http.response.header.content_type",
        "user_agent.original",
    },
    "errors": {"error.type", "exception.message", "renamarr.failure_reason"},
}


def excluded_fields(setting: str) -> frozenset[str]:
    """Resolve trace exclusions once and reject unknown groups without echoing input."""
    groups = {name.strip().lower() for name in setting.split(",")} - {""}
    if groups - _GROUPS.keys():
        raise SystemExit(
            "Unknown RENAMARR_TRACE_EXCLUDE category. Choose from "
            + ", ".join(sorted(_GROUPS))
        )
    fields = {key for group in groups for key in _GROUPS[group]}
    # Free-form errors may repeat excluded values, including URLs and media details.
    if groups:
        fields.add("exception.message")
    return frozenset(fields)


def redact(value: str) -> str:
    """Remove URL credentials and the instance key before truncation or export."""
    value = re.sub(r"(://)[^/?#\s]+@", r"\1[REDACTED]@", value)
    key = arr_api_key.get()
    if not key or (key not in value and "%" not in value and "+" not in value):
        return value
    for token in (quote(key, safe=""), quote_plus(key), key):
        value = value.replace(token, "[REDACTED]")
    return value
