"""Replay synthetic delivery tests through Weaver without an external collector."""

import json
import os
import re
import subprocess
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import closing, redirect_stderr, redirect_stdout
from http.client import HTTPConnection, HTTPException
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal, NotRequired, TypedDict

import pytest
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)

from scripts.weaver_diff import _REGISTRY, _RESOURCE_GROUP, _fields
from scripts.weaver_report import console_text, one_line, table_code

type Batches = list[tuple[str, bytes]]
type Finding = tuple[str, str, str]
type Findings = Counter[tuple[str, str, str, bool]]
type JsonObject = dict[str, Any]

_METRIC_NOTICES = {"not_stable", "conditionally_required_attribute_not_present"}
_TRACE_AND_LOG_NOTICES = _METRIC_NOTICES | {"opt_in_attribute_not_present"}
_HTTP = "renamarr.http.client"
_COMMAND = "renamarr.command.wait"
_HTTP_KEYS = {"http.method", "http.status_code"}
_STATUS_KEYS = {"http.status_code", "http.response.status_code"}
_APP_ERRORS = {
    "renamarr.item": {"ArrOperationError"},
    "renamarr.scan": {"ValueError"},
}
_METRIC_CONTROLS = {
    "unit_mismatch": ("renamarr.scan.duration", "unit"),
    "unexpected_instrument": ("renamarr.rename.files.planned", "instrument"),
    "type_mismatch": ("renamarr.media.discovered", "renamarr.dry_run"),
    "undefined_enum_variant": ("renamarr.scan.count", "renamarr.outcome"),
    "unexpected_attribute": ("renamarr.rename.files.verified", "renamarr.media.id"),
    "required_attribute_not_present": ("renamarr.scan.count", "renamarr.outcome"),
}
_METRIC_PROPERTIES = {"unit_mismatch": "unit", "unexpected_instrument": "instrument"}


class Measurement(TypedDict):
    """One synthetic metric observation before OTLP aggregation."""

    name: str
    unit: str
    value: float
    attributes: dict[str, str | bool | int]
    instrument: NotRequired[str]
    service: NotRequired[str]


def _sample(row: Measurement) -> dict[str, object]:
    """Build a Weaver metric sample from one synthetic measurement."""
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


def _policy_findings(node: object) -> Iterator[JsonObject]:
    """Yield policy findings from a decoded Weaver report fragment."""
    if isinstance(node, dict):
        if node.get("type") == "PolicyFinding":
            yield node
        else:
            for child in node.values():
                yield from _policy_findings(child)
    elif isinstance(node, list):
        for child in node:
            yield from _policy_findings(child)


def _finding(node: JsonObject) -> Finding:
    """Extract the signal, finding ID and field from a policy finding."""
    signal, reason = node["signal_type"], node["id"]
    key = node.get("context", {}).get("attribute_key") or _METRIC_PROPERTIES.get(
        reason, "—"
    )
    return signal, reason, key


def _metric_controls(
    cases: dict[str, list[Measurement]], samples: list[JsonObject]
) -> None:
    """Assert that each negative metric control produces its expected findings."""
    assert cases.keys() == _METRIC_CONTROLS.keys(), "Metric control names changed"
    assert len(samples) == len(cases), "Expected one sample per metric control"
    for reason, sample in zip(cases, samples, strict=True):
        metric, field = _METRIC_CONTROLS[reason]
        assert len(cases[reason]) == 1, "Expected one measurement per metric control"
        assert sample["metric"]["name"] == metric, f"Wrong metric for {reason}"
        expected = Counter({("metric", reason, field): 1})
        if reason == "unexpected_attribute":
            # The attribute is absent from Weaver's visible metric registry.
            expected["metric", "missing_attribute", field] = 1
            expected["metric", "extends_namespace", field] = 1
        actual = Counter(
            _finding(node)
            for node in _policy_findings(sample)
            if node["id"] not in _METRIC_NOTICES
        )
        assert actual == expected, (
            f"Unexpected findings for {reason} on {metric} / {field}"
        )


def _check_metrics() -> None:
    """Run the synthetic metric examples and assert coverage and expected findings."""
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
            stderr=subprocess.PIPE,
        )
        *observations, stats = map(json.loads, report.splitlines())
        if kind == "positive":
            metrics = stats["seen_registry_metrics"]
            assert metrics and all(metrics.values()), (
                "Metric examples missed registry coverage"
            )
            assert stats["advice_type_counts"].keys() <= _METRIC_NOTICES, (
                "Unexpected findings in positive metric examples"
            )
        else:
            _metric_controls(cases, observations)


class Captures:
    """Collect only successful OTLP routes from the delivery tests' loopback receiver."""

    def __init__(self) -> None:
        """Initialize empty batch lists for standard, excluded, metric and namespace-free replays."""
        self.standard: Batches = []
        self.excluded: Batches = []
        self.metrics: Batches = []
        self.without_namespace: Batches = []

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
        if "OTEL_RESOURCE_ATTRIBUTES" not in os.environ:
            for route in ("/v1/traces", "/v1/logs", "/v1/metrics"):
                self.without_namespace.extend(
                    (route, body) for body in receiver.get(route, [])
                )
        self.metrics.extend(
            ("/v1/metrics", body) for body in receiver.get("/v1/metrics", [])
        )


def _request(port: int, path: str, body: bytes | None = None) -> bytes:
    """Send a loopback request to Weaver and return the response body.

    Uses GET without a body and POST with a body.

    Raises:
        RuntimeError: Weaver returned a status other than HTTP 200.
    """
    with closing(HTTPConnection("127.0.0.1", port, timeout=15)) as connection:
        connection.request(
            "GET" if body is None else "POST",
            path,
            body,
            {"Content-Type": "application/x-protobuf"},
        )
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f"Weaver request returned HTTP {response.status}")
        return response.read()


def _ports(process: subprocess.Popen[bytes], log: Path) -> tuple[int, int]:
    """Read the OTLP HTTP and admin ports from the Weaver startup log.

    Raises:
        RuntimeError: Weaver exited or the listener announcements timed out.
    """
    deadline = time.monotonic() + 60
    while process.poll() is None and time.monotonic() < deadline:
        startup = log.read_text()
        http = re.search(r"OTLP HTTP listener started on 127\.0\.0\.1:(\d+)", startup)
        admin = re.search(r"http://127\.0\.0\.1:(\d+)/stop", startup)
        if http and admin:
            return int(http[1]), int(admin[1])
        time.sleep(0.05)
    raise RuntimeError("Weaver did not start its OTLP and admin listeners")


def _replay(batches: Batches) -> bytes:
    """Send the batches to a fresh Weaver process and return its finalized JSON report."""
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
                if status := process.wait(timeout=10):
                    raise RuntimeError(f"Weaver replay exited with status {status}")
                return report
            finally:
                if process.poll() is None:
                    process.kill()


def _mismatch(batches: Batches) -> Batches:
    """Return a single log batch with its first dry-run flag changed to a string."""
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


def _missing_service(batches: Batches) -> Batches:
    """Return a single log batch with service.name removed from its first resource."""
    for route, body in batches:
        if route == "/v1/logs":
            request = ExportLogsServiceRequest.FromString(body)
            fields = request.resource_logs[0].resource.attributes
            for index, field in enumerate(fields):
                if field.key == "service.name":
                    del fields[index]
                    return [(route, request.SerializeToString())]
    raise AssertionError("Expected service.name on a captured log resource")


def _http_error(attributes: JsonObject, value: object) -> bool:
    """Check whether the error type agrees with the span's HTTP status attributes."""
    statuses = [attributes[key] for key in _STATUS_KEYS & attributes.keys()]
    if any(type(status) is not int or not 100 <= status <= 599 for status in statuses):
        return False
    if len(set(statuses)) > 1:
        return False
    status = next(iter(statuses), 0)
    return value == (str(status) if status >= 400 else "transport_error")


def _span_exception(
    span: JsonObject, owner: str, attributes: JsonObject, node: JsonObject
) -> bool:
    """Check whether a policy finding meets a documented span exception."""
    signal, reason, field = _finding(node)
    if signal != "span":
        return False
    http = owner == _HTTP and span["kind"] == "client"
    if reason == "deprecated" and field in _HTTP_KEYS:
        return http
    if reason == "illegal_namespace" and field == "renamarr.command.id":
        return type(attributes[field]) is int and (
            owner == _COMMAND
            or (
                http
                and attributes.get("renamarr.operation") == "command_status"
                and attributes.get("url.template") == "/api/v3/command/{id}"
            )
        )
    if reason != "undefined_enum_variant" or field != "error.type":
        return False
    value = node["context"].get("attribute_value")
    if (
        not isinstance(value, str)
        or value != attributes[field]
        or span["status"]["code"] != "error"
    ):
        return False
    if http:
        return _http_error(attributes, value)
    return (
        value in _APP_ERRORS.get(owner, set())
        and span["kind"] == "internal"
        and attributes.get("renamarr.outcome") == "failed"
    )


def _span_exceptions(span: JsonObject) -> set[int]:
    """Return the object IDs of excepted findings on an unambiguously matched span."""
    match = span["live_check_result"].get("match_info") or {}
    owner = match.get("signal")
    if (
        not owner
        or match.get("unmatched") is not False
        or match.get("signal_matcher") != owner
        or match.get("entries") != [{"matcher": owner, "signal": owner}]
    ):
        return set()
    entries = span["attributes"]
    attributes = {entry["name"]: entry["value"] for entry in entries}
    if len(entries) != len(attributes):
        return set()
    return {
        id(node)
        for entry in entries
        for node in _policy_findings(entry["live_check_result"])
        if _finding(node)[2] == entry["name"]
        and _span_exception(span, owner, attributes, node)
    }


def _resource_findings(resource: JsonObject, required: set[str]) -> Findings:
    """Count missing required attributes after confirming the resource group match."""
    match = resource["live_check_result"].get("match_info") or {}
    assert {
        "matcher": _RESOURCE_GROUP,
        "attribute_groups": [_RESOURCE_GROUP],
    } in match.get("entries", []), "Missing Weaver resource match evidence"
    # Weaver 0.30 reports the matched resource group without checking absent fields.
    present = {entry["name"] for entry in resource["attributes"]}
    return Counter(
        ("resource", "required_attribute_not_present", field, False)
        for field in required - present
    )


def _assess(
    batches: Batches,
    *,
    mode: Literal["standard", "control", "metrics", "resources"] = "standard",
    required_resources: set[str] | None = None,
) -> Findings:
    """Replay batches, assert coverage for the chosen mode and count policy findings.

    Also count missing required resource attributes when a set is supplied.
    Finding keys include whether the finding qualifies for a span exception.
    """
    report = json.loads(_replay(batches))
    stats = report["statistics"]
    totals = stats["total_entities_by_type"]
    matchers = stats["matchers"]
    assert all(not item["errors"] for item in matchers), "Weaver matcher errors"
    matches = {item["id"]: item["matched"] for item in matchers}
    assert matches.get(_RESOURCE_GROUP) == totals.get("resource", 0) > 0, (
        "Incomplete matcher coverage for renamarr.resource"
    )

    if mode == "metrics":
        metrics = stats["seen_registry_metrics"]
        assert (
            all(metrics.values())
            and sum(metrics.values()) == totals.get("metric", 0) > 0
        ), "Incomplete registry metric coverage"
    if mode in ("standard", "control"):
        assert matches.get("renamarr.log") == totals.get("log", 0) > 0, (
            "Incomplete matcher coverage for renamarr.log"
        )
    if mode == "standard":
        spans = stats["seen_registry_spans"]
        assert (
            all(spans.values()) and sum(spans.values()) == totals.get("span", 0) > 0
        ), "Incomplete registry span coverage"

    findings: Findings = Counter()
    for sample in report["samples"]:
        if required_resources is not None and "resource" in sample:
            findings.update(_resource_findings(sample["resource"], required_resources))
        exceptions = _span_exceptions(sample["span"]) if "span" in sample else set()
        for node in _policy_findings(sample):
            findings[*_finding(node), id(node) in exceptions] += 1
    return findings


def _report(findings: Findings, *, namespace_free: Findings | None = None) -> None:
    """Print the report and append it to the configured GitHub summary.

    Keep failures from the repeated namespace-free replay out of delivery counts.

    Raises:
        SystemExit: Either replay reports unexpected findings.
    """
    success = [
        "All synthetic resources, spans and logs matched, including runs with exclusions.",
        "Negative control detected `type_mismatch` on `renamarr.dry_run`.",
        "OTLP exports covered every workflow metric in the registry.",
        "Metric examples matched the registry and the negative controls produced the expected findings.",
        "",
    ]
    lines = [
        "Unexpected findings fail the check. Documented exceptions and notices are advisory.",
        "",
        "| Category | Signal | Finding | Field | Count |",
        "| --- | --- | --- | --- | ---: |",
    ]
    details = []
    namespace_rows = []
    failures = []
    for results, independent in (
        (findings, False),
        (namespace_free or Counter(), True),
    ):
        for (signal, finding, field, exception), count in sorted(results.items()):
            notices = (
                _TRACE_AND_LOG_NOTICES if signal in {"span", "log"} else _METRIC_NOTICES
            )
            advisory = finding in notices
            if independent and (advisory or exception):
                continue
            row = f"{table_code(signal)} | {table_code(finding)} | {table_code(field)} | {count} |"
            if advisory:
                details.append(f"| {row}")
            elif exception:
                lines.append(f"| Exception | {row}")
            else:
                if independent:
                    namespace_rows.append(f"| {row}")
                else:
                    lines.append(f"| Failure | {row}")
                source = "Namespace-free replay / " if independent else ""
                failures.append(one_line(f"- {source}{signal} {finding} on {field}"))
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
    if namespace_rows:
        lines.extend(
            [
                "",
                "### Namespace-free replay failures",
                "",
                "| Signal | Finding | Field | Replay count |",
                "| --- | --- | --- | ---: |",
                *namespace_rows,
            ]
        )
    header = ["## Weaver live-check", ""]
    if not failures:
        header.extend(success)
    summary = "\n".join(header + lines)
    print(summary)
    if output := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(output).open("a") as stream:
            print(summary, file=stream)
    if failures:
        raise SystemExit(
            "Unexpected Weaver findings:\n" + console_text("\n".join(failures))
        )


def _main() -> None:
    """Capture synthetic OTLP exports and validate them with Weaver and negative controls."""
    captures = Captures()
    with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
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
    required = {
        field.removeprefix("requirement ")
        for field, level in _fields(_REGISTRY)[f"group {_RESOURCE_GROUP}"].items()
        if level == "required"
    }
    standard = _assess(captures.standard, required_resources=required)
    excluded = _assess(captures.excluded, required_resources=required)
    # Replay the corrupted log separately so its expected failure never masks
    # a real type mismatch in the captured exports.
    control = _assess(
        _mismatch(captures.standard), mode="control", required_resources=required
    )
    assert control["log", "type_mismatch", "renamarr.dry_run", False] == 1, (
        "Expected type_mismatch on the corrupted scan log"
    )
    without_namespace = _assess(
        captures.without_namespace, mode="resources", required_resources=required
    )
    missing = _assess(
        _missing_service(captures.without_namespace),
        mode="resources",
        required_resources=required,
    )
    assert (
        missing["resource", "required_attribute_not_present", "service.name", False]
        == 1
    ), "Expected missing service.name on the resource control"
    metrics = _assess(captures.metrics, mode="metrics", required_resources=required)
    _check_metrics()
    _report(standard + excluded + metrics, namespace_free=without_namespace)


if __name__ == "__main__":
    try:
        _main()
    except OSError, ValueError, KeyError, HTTPException, subprocess.SubprocessError:
        raise SystemExit("Could not complete the Weaver replay.") from None
