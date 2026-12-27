import logging
import os
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from threading import Thread
from typing import Literal
from urllib.parse import urlsplit

from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.metrics import Meter, NoOpMeter
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import DropAggregation, View
from opentelemetry.sdk.resources import OTELResourceDetector, Resource
from opentelemetry.sdk.trace import SpanLimits, TracerProvider
from opentelemetry.trace import NoOpTracer, Tracer

from renamarr.telemetry.fields import excluded_fields
from renamarr.telemetry.http import RenamarrSpanProcessor, instrument_arr_http
from renamarr.telemetry.logging import TelemetryHandler

_SHUTDOWN_SECONDS = 3


class _SdkFormatter(logging.Formatter):
    """Keep SDK diagnostics separate from exports and omit untrusted values."""

    def format(self, record: logging.LogRecord) -> str:
        """Avoid echoing malformed credentials or collector response text."""
        return f"{record.levelname} from {record.name}. Check OTLP settings and collector connectivity."


@contextmanager
def _sdk_diagnostics() -> Generator[None]:
    """Limit SDK diagnostics to a sanitized stderr stream during export."""
    sdk = logging.getLogger("opentelemetry")
    previous = sdk.propagate
    handler = logging.StreamHandler()
    handler.setFormatter(_SdkFormatter())
    sdk.propagate = False
    sdk.addHandler(handler)
    try:
        yield
    finally:
        sdk.removeHandler(handler)
        handler.close()
        sdk.propagate = previous


def _enabled(signal: Literal["LOGS", "TRACES", "METRICS"]) -> bool:
    """Validate the effective OTLP destination before creating any exporters."""
    exporter = f"OTEL_{signal}_EXPORTER"
    selection = os.getenv(exporter, "").strip().lower()
    if selection == "none":
        return False
    if selection and selection != "otlp":
        raise SystemExit(f"{exporter} must be otlp or none")

    prefix = f"OTEL_EXPORTER_OTLP_{signal}"
    endpoint = os.getenv(f"{prefix}_ENDPOINT")
    if signal == "METRICS" and not selection and not endpoint:
        return False
    endpoint = endpoint or os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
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
    disabled_instrumentations: frozenset[str] = frozenset()
    full_trace: bool = False
    excluded_trace_fields: frozenset[str] = frozenset()
    metrics: bool = False

    @classmethod
    def from_environment(cls) -> TelemetrySettings:
        """Resolve explicit opt-outs before applying endpoint defaults."""
        if os.getenv("OTEL_SDK_DISABLED", "").strip().lower() == "true":
            return cls()
        traces = _enabled("TRACES")
        detail = os.getenv("RENAMARR_TRACE_DETAIL", "").strip().lower() or "compact"
        if traces and detail not in {"compact", "full"}:
            raise SystemExit("RENAMARR_TRACE_DETAIL must be compact or full")
        disabled = os.getenv("OTEL_PYTHON_DISABLED_INSTRUMENTATIONS", "")
        return cls(
            logs=_enabled("LOGS"),
            traces=traces,
            metrics=_enabled("METRICS"),
            full_trace=traces and detail == "full",
            excluded_trace_fields=excluded_fields(
                os.getenv("RENAMARR_TRACE_EXCLUDE", "")
            )
            if traces
            else frozenset(),
            disabled_instrumentations=frozenset(
                name.strip().lower() for name in disabled.split(",")
            ).intersection({"renamarr_items", "renamarr_polling", "urllib3"}),
        )


def create_resource() -> Resource:
    """Use the SDK's service identity precedence with a Renamarr default."""
    name = OTELResourceDetector().detect().attributes.get("service.name", "renamarr")
    return Resource.create({"service.name": name})


def _meter_provider(resource: Resource) -> MeterProvider:
    with ExitStack() as pending:
        exporter = OTLPMetricExporter()
        pending.callback(exporter.shutdown)
        reader = PeriodicExportingMetricReader(exporter)
        pending.pop_all()
        pending.callback(reader.shutdown)
        provider = MeterProvider(
            resource=resource,
            metric_readers=[reader],
            shutdown_on_exit=False,
            views=[
                View(instrument_name="*", aggregation=DropAggregation()),
                View(meter_name="renamarr"),
            ],
        )
        pending.pop_all()
        return provider


def _shutdown(provider: LoggerProvider | TracerProvider | MeterProvider) -> None:
    """Limit shutdown time even when a batch exporter blocks during flush."""

    def drain() -> None:
        try:
            if isinstance(provider, MeterProvider):
                # The periodic reader already collects once during shutdown.
                provider.shutdown(timeout_millis=_SHUTDOWN_SECONDS * 1000)
                return
            try:
                provider.force_flush(timeout_millis=_SHUTDOWN_SECONDS * 1000)
            finally:
                provider.shutdown()
        except Exception:  # noqa: BLE001 - Preserve the application's exit status.
            logging.getLogger("opentelemetry").warning("OTLP shutdown failed")

    worker = Thread(target=drain, name="renamarr-otel-shutdown", daemon=True)
    worker.start()
    worker.join(_SHUTDOWN_SECONDS)
    if worker.is_alive():
        logging.getLogger("opentelemetry").warning("OTLP shutdown timed out")


@dataclass(frozen=True, slots=True)
class Telemetry:
    """Application-owned instrumentation for immediate and scheduled jobs."""

    tracer: Tracer = field(default_factory=NoOpTracer)
    meter: Meter = field(default_factory=lambda: NoOpMeter("renamarr"))


@contextmanager
def telemetry(settings: TelemetrySettings) -> Generator[Telemetry]:
    """Own the providers and log handler for the entire application run."""
    if not (settings.logs or settings.traces or settings.metrics):
        yield Telemetry()
        return

    with _sdk_diagnostics(), ExitStack() as cleanup:
        tracer: Tracer = NoOpTracer()
        meter: Meter = NoOpMeter("renamarr")
        try:
            resource = create_resource()
            if settings.metrics:
                metrics = _meter_provider(resource)
                cleanup.callback(_shutdown, metrics)
                meter = metrics.get_meter("renamarr")
            if settings.traces:
                limits = SpanLimits()
                traces = TracerProvider(
                    resource=resource, span_limits=limits, shutdown_on_exit=False
                )
                cleanup.callback(_shutdown, traces)
                traces.add_span_processor(
                    RenamarrSpanProcessor(
                        OTLPSpanExporter(),
                        limits=limits,
                        full_trace=settings.full_trace,
                        excluded=settings.excluded_trace_fields,
                    )
                )
                tracer = traces.get_tracer("renamarr")
                if "urllib3" not in settings.disabled_instrumentations:
                    cleanup.enter_context(instrument_arr_http(traces))
            if settings.logs:
                logs = LoggerProvider(resource=resource, shutdown_on_exit=False)
                cleanup.callback(_shutdown, logs)
                logs.add_log_record_processor(
                    BatchLogRecordProcessor(OTLPLogExporter())
                )
                handler = TelemetryHandler(logs.get_logger("renamarr"))
                namespace = logging.getLogger("renamarr")
                namespace.addHandler(handler)
                cleanup.callback(handler.close)
                cleanup.callback(namespace.removeHandler, handler)
        except ValueError, TypeError:
            raise SystemExit(
                "Unable to initialize OTLP. Check the OpenTelemetry settings."
            ) from None
        yield Telemetry(tracer, meter)
