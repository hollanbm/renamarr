"""Replay synthetic delivery tests through Weaver without an external collector."""

import json
import os
import re
import subprocess
import time
from collections import Counter
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, NotRequired, TypedDict

import pytest
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)

type Batches = list[tuple[str, bytes]]
type Findings = Counter[tuple[str, str, str]]

_METRIC_NOTICES = {"not_stable", "conditionally_required_attribute_not_present"}
_TRACE_AND_LOG_NOTICES = _METRIC_NOTICES | {"opt_in_attribute_not_present"}
# Match the full (signal, finding, field) tuple so a known exception cannot
# hide the same problem elsewhere. See docs/local-development/reviewing-telemetry.md.
_EXCEPTIONS = {
    ("span", "deprecated", "http.method"),
    ("span", "deprecated", "http.status_code"),
    ("span", "illegal_namespace", "renamarr.command.id"),
    ("span", "undefined_enum_variant", "error.type"),
    ("resource", "missing_attribute", "service.instance.id"),
    ("resource", "missing_attribute", "service.name"),
    ("resource", "missing_attribute", "service.namespace"),
    ("resource", "missing_attribute", "telemetry.sdk.language"),
    ("resource", "missing_attribute", "telemetry.sdk.name"),
    ("resource", "missing_attribute", "telemetry.sdk.version"),
}


class Measurement(TypedDict):
    """One synthetic metric observation before OTLP aggregation."""

    name: str
    unit: str
    value: float
    attributes: dict[str, str | bool | int]
    instrument: NotRequired[str]
    service: NotRequired[str]


def _sample(row: Measurement) -> dict[str, object]:
    instrument = row.get(
        "instrument", "histogram" if row["name"].endswith(".duration") else "counter"
    )
    fields = {
        "service": row.get("service", "sonarr"),
        "instance": "example",
        **row["attributes"],
    }
    point = (
        {"count": 1, "sum": row["value"], "bucket_counts": [1]}
        if instrument == "histogram"
        else {"value": row["value"]}
    )
    return {
        "metric": {
            "name": "renamarr." + row["name"],
            "unit": row["unit"],
            "instrument": instrument,
            "data_points": [
                {
                    **point,
                    "attributes": [
                        {"name": "renamarr." + key, "value": value}
                        for key, value in fields.items()
                    ],
                }
            ],
        }
    }


def _check_metrics() -> None:
    # Positive cases in metric-examples.json name workflows. Each negative case
    # is keyed by the Weaver finding its invalid measurement should trigger once.
    examples: dict[str, dict[str, list[Measurement]]] = json.loads(
        Path("otel/metric-examples.json").read_text()
    )
    for kind, cases in examples.items():
        samples = [_sample(row) for case in cases.values() for row in case]
        report = subprocess.check_output(
            [
                "weaver",
                "registry",
                "live-check",
                "--registry",
                "otel/semantic-conventions",
                "--v2",
                "--max-dependency-warnings",
                "1",
                "--input-source",
                "stdin",
                "--format",
                "jsonl",
                "--fail-on",
                "none",
            ],
            input=json.dumps(samples).encode(),
        )
        # Weaver ends the JSON Lines stream with totals across all samples.
        stats = json.loads(report.splitlines()[-1])
        findings = stats["advice_type_counts"]
        if kind == "positive":
            metrics = stats["seen_registry_metrics"]
            assert metrics and all(metrics.values()), metrics
            assert set(findings) <= _METRIC_NOTICES, findings
        else:
            assert all(findings.get(reason) == 1 for reason in cases), findings


class Captures:
    """Collect only successful OTLP routes from the delivery tests' loopback receiver."""

    def __init__(self) -> None:
        self.standard: Batches = []
        self.excluded: Batches = []
        self.metrics: Batches = []

    @pytest.hookimpl(trylast=True)
    def pytest_runtest_call(self, item: pytest.Function) -> None:
        """Read the receiver after the test and before its environment is restored."""
        receiver = item.funcargs.get("receiver", {})
        assert isinstance(receiver, dict)
        batches = (
            self.excluded if os.getenv("RENAMARR_TRACE_EXCLUDE") else self.standard
        )
        for route in ("/v1/traces", "/v1/logs"):
            batches.extend((route, body) for body in receiver.get(route, []))
        self.metrics.extend(
            ("/v1/metrics", body) for body in receiver.get("/v1/metrics", [])
        )


def _request(port: int, path: str, body: bytes | None = None) -> bytes:
    with closing(HTTPConnection("127.0.0.1", port, timeout=15)) as connection:
        connection.request(
            "GET" if body is None else "POST",
            path,
            body,
            {"Content-Type": "application/x-protobuf"},
        )
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Weaver {path} returned HTTP {response.status}")
        return response.read()


def _ports(process: subprocess.Popen[bytes], log: Path) -> tuple[int, int]:
    deadline = time.monotonic() + 60
    while process.poll() is None and time.monotonic() < deadline:
        startup = log.read_text()
        http = re.search(r"OTLP HTTP listener started on 127\.0\.0\.1:(\d+)", startup)
        admin = re.search(r"http://127\.0\.0\.1:(\d+)/stop", startup)
        if http and admin:
            return int(http[1]), int(admin[1])
        time.sleep(0.05)
    raise RuntimeError(f"Weaver did not start\n{log.read_text()}")


def _replay(batches: Batches) -> bytes:
    command = ["weaver", "registry", "live-check", "--config", "otel/live-check.toml"]
    with TemporaryDirectory() as directory:
        log = Path(directory) / "startup.log"
        with (
            log.open("wb") as stderr,
            subprocess.Popen(command, stderr=stderr) as process,
        ):
            try:
                http, admin = _ports(process, log)
                _request(admin, "/health")
                for route, body in batches:
                    _request(http, route, body)
                # Stop collection to finalize the report while the admin server
                # is still available to serve it.
                _request(admin, "/stop", b"")
                report = _request(admin, "/report")
                _request(admin, "/shutdown", b"")
                if process.wait(timeout=10):
                    raise RuntimeError(log.read_text())
                return report
            finally:
                if process.poll() is None:
                    process.kill()


def _mismatch(batches: Batches) -> Batches:
    for route, body in batches:
        if route != "/v1/logs":
            continue
        request = ExportLogsServiceRequest.FromString(body)
        fields = (
            field
            for resource in request.resource_logs
            for scope in resource.scope_logs
            for record in scope.log_records
            for field in record.attributes
        )
        for field in fields:
            if field.key == "renamarr.dry_run":
                field.value.string_value = "invalid"
                return [(route, request.SerializeToString())]
    raise AssertionError("Expected renamarr.dry_run on a scan log")


def _assess(
    batches: Batches, *, mode: Literal["standard", "control", "metrics"] = "standard"
) -> Findings:
    findings: Findings = Counter()

    def collect(node: dict[str, object]) -> dict[str, object]:
        if node.get("type") != "PolicyFinding":
            return node
        context = node["context"]
        key = context.get("attribute_key") if isinstance(context, dict) else None
        findings[str(node["signal_type"]), str(node["id"]), str(key or "—")] += 1
        return node

    # Findings are nested under individual samples. The summary counts alone
    # cannot tell us which field triggered a rule.
    stats = json.loads(_replay(batches), object_hook=collect)["statistics"]
    totals = stats["total_entities_by_type"]
    if mode == "metrics":
        metrics = stats["seen_registry_metrics"]
        assert all(metrics.values()), metrics
        assert sum(metrics.values()) == totals.get("metric", 0) > 0, metrics
        return findings

    matchers = stats["matchers"]
    assert all(not item["errors"] for item in matchers), matchers
    matches = {item["id"]: item["matched"] for item in matchers}
    assert matches["renamarr.log"] == totals["log"] > 0
    if mode != "control":
        spans = stats["seen_registry_spans"]
        assert all(spans.values()), spans
        assert sum(spans.values()) == totals["span"] > 0, spans
    return findings


def _report(findings: Findings) -> None:
    lines = [
        "## Weaver live-check",
        "",
        "All synthetic spans and logs matched, including runs with exclusions.",
        "Negative control detected `type_mismatch` on `renamarr.dry_run`.",
        "OTLP exports covered every workflow metric in the registry.",
        "Metric examples matched the registry and the negative controls produced the expected findings.",
        "",
        "Unexpected findings fail the check. Documented exceptions and notices are advisory.",
        "",
        "| Category | Signal | Finding | Field | Count |",
        "| --- | --- | --- | --- | ---: |",
    ]
    details = []
    failures = []
    for (signal, finding, field), count in sorted(findings.items()):
        notices = (
            _TRACE_AND_LOG_NOTICES if signal in {"span", "log"} else _METRIC_NOTICES
        )
        row = f"{signal} | `{finding}` | `{field}` | {count} |"
        if finding in notices:
            details.append(f"| {row}")
        elif (signal, finding, field) in _EXCEPTIONS:
            lines.append(f"| Exception | {row}")
        else:
            lines.append(f"| Failure | {row}")
            failures.append(f"{signal} {finding} on {field}")
    if details:
        lines.extend(
            [
                "",
                "<details><summary>Stability and optional or conditional fields</summary>",
                "",
                "| Signal | Finding | Field | Count |",
                "| --- | --- | --- | ---: |",
                *details,
                "",
                "</details>",
            ]
        )
    summary = "\n".join(lines)
    print(summary)
    if output := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(output).open("a") as stream:
            print(summary, file=stream)
    if failures:
        raise SystemExit("Unexpected Weaver findings:\n" + "\n".join(failures))


def _main() -> None:
    captures = Captures()
    result = pytest.main(
        [
            "--no-cov",
            "-q",
            "tests/telemetry/test_otlp_delivery.py",
            "tests/telemetry/test_metric_examples.py",
        ],
        plugins=[captures],
    )
    if result:
        raise SystemExit(result)
    standard = _assess(captures.standard)
    excluded = _assess(captures.excluded)
    # Replay the corrupted log separately so its expected failure never masks
    # a real type mismatch in the captured exports.
    control = _assess(_mismatch(captures.standard), mode="control")
    assert control["log", "type_mismatch", "renamarr.dry_run"] == 1, control
    metrics = _assess(captures.metrics, mode="metrics")
    _check_metrics()
    _report(standard + excluded + metrics)


if __name__ == "__main__":
    _main()
