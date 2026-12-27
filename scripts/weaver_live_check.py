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

_METRIC_NOTICES = {"not_stable", "conditionally_required_attribute_not_present"}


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


type Findings = Counter[tuple[str, str]]


def _assess(
    batches: Batches, *, mode: Literal["standard", "control", "metrics"] = "standard"
) -> Findings:
    findings: Findings = Counter()

    def collect(node: dict[str, object]) -> dict[str, object]:
        if node.get("type") != "PolicyFinding":
            return node
        finding = str(node["id"])
        if mode == "metrics" and finding not in _METRIC_NOTICES:
            assert (
                node["signal_type"] == "resource" and finding == "missing_attribute"
            ), node
        context = node["context"]
        key = context.get("attribute_key") if isinstance(context, dict) else None
        findings[finding, str(key or node["signal_type"])] += 1
        return node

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


def _summary(findings: Findings) -> str:
    notices = _METRIC_NOTICES | {"opt_in_attribute_not_present"}
    lines = [
        "## Weaver live-check",
        "",
        "All synthetic spans and logs matched. No required fields were missing with exclusions.",
        "Negative control detected `type_mismatch` on `renamarr.dry_run`.",
        "OTLP exports covered every workflow metric in the registry.",
        "Metric examples matched the registry and the negative controls produced the expected findings.",
        "",
        "Unexpected workflow metric findings fail the check. Other findings are advisory.",
        "Renamarr uses scalar `content_type` headers where OpenTelemetry uses `content-type` arrays.",
        "",
        "| Category | Finding | Field | Count |",
        "| --- | --- | --- | ---: |",
    ]
    details = []
    for (finding, field), count in sorted(findings.items()):
        row = f"`{finding}` | `{field}` | {count} |"
        if finding in notices:
            details.append(f"| {row}")
        else:
            known = finding == "deprecated" and field in {
                "http.method",
                "http.status_code",
            }
            lines.append(f"| {'Known HTTP' if known else 'Review'} | {row}")
    if details:
        lines.extend(
            [
                "",
                "<details><summary>Stability and optional or conditional fields</summary>",
                "",
                "| Finding | Field | Count |",
                "| --- | --- | ---: |",
                *details,
                "",
                "</details>",
            ]
        )
    return "\n".join(lines)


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
    assert not any(
        finding == "required_attribute_not_present" for finding, _ in excluded
    ), excluded
    control = _assess(_mismatch(captures.standard), mode="control")
    assert control["type_mismatch", "renamarr.dry_run"] == 1, control
    metrics = _assess(captures.metrics, mode="metrics")
    _check_metrics()
    summary = _summary(standard + excluded + metrics)
    print(summary)
    if output := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(output).open("a") as stream:
            print(summary, file=stream)


if __name__ == "__main__":
    _main()
