import os
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from opentelemetry.sdk.resources import OTELResourceDetector, Resource


def _enabled(signal: Literal["LOGS", "TRACES"]) -> bool:
    """Validate the effective OTLP destination before creating any exporters."""
    exporter = f"OTEL_{signal}_EXPORTER"
    selection = os.getenv(exporter, "").strip().lower() or "otlp"
    if selection == "none":
        return False
    if selection != "otlp":
        raise SystemExit(f"{exporter} must be otlp or none")

    prefix = f"OTEL_EXPORTER_OTLP_{signal}"
    endpoint = os.getenv(f"{prefix}_ENDPOINT") or os.getenv(
        "OTEL_EXPORTER_OTLP_ENDPOINT"
    )
    if not endpoint:
        return False
    protocol = (
        os.getenv(f"{prefix}_PROTOCOL")
        or os.getenv("OTEL_EXPORTER_OTLP_PROTOCOL")
        or "http/protobuf"
    )
    if protocol != "http/protobuf":
        raise SystemExit(f"Only http/protobuf is supported for OTLP {signal}")

    try:
        url = urlsplit(endpoint)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username is not None
            or url.port == 0
            or any(character.isspace() for character in endpoint)
        ):
            raise ValueError
    except ValueError:
        raise SystemExit(
            f"Invalid OTLP {signal} endpoint. Use an absolute HTTP(S) URL without credentials."
        ) from None
    return True


@dataclass(frozen=True, slots=True)
class TelemetrySettings:
    """Signals enabled for this process after applying environment overrides."""

    logs: bool = False
    traces: bool = False

    @classmethod
    def from_environment(cls) -> TelemetrySettings:
        """Resolve explicit opt-outs before applying endpoint defaults."""
        if os.getenv("OTEL_SDK_DISABLED", "").strip().lower() == "true":
            return cls()
        return cls(logs=_enabled("LOGS"), traces=_enabled("TRACES"))


def create_resource() -> Resource:
    """Use the SDK's service identity precedence with a Renamarr default."""
    name = OTELResourceDetector().detect().attributes.get("service.name", "renamarr")
    return Resource.create({"service.name": name})
