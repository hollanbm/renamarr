import json
import os
import subprocess
import sys
from html import unescape
from pathlib import Path

import pytest
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from pytest_mock import MockerFixture

from scripts import weaver_live_check as live


@pytest.fixture(autouse=True)
def resource_requirements(mocker: MockerFixture) -> None:
    mocker.patch.object(
        live,
        "_fields",
        return_value={
            "group renamarr.resource": {
                "requirement service.name": "required",
                "requirement service.namespace": "recommended",
            }
        },
    )


def _captures() -> live.Captures:
    batch = [("/v1/logs", b"synthetic")]
    return live.Captures(batch, batch, [("/v1/metrics", b"metrics")], batch)


def _report(
    *entries: tuple[str, str],
    matched: int = 1,
    resources_matched: int = 1,
    signal_type: str = "span",
    total: int = 1,
    samples: tuple[live.JsonObject, ...] = (),
) -> bytes:
    return json.dumps(
        {
            "statistics": {
                "total_entities_by_type": {
                    "resource": 1,
                    "span": 1,
                    "log": 1,
                    "metric": total,
                },
                "seen_registry_spans": {"renamarr.scan": matched},
                "seen_registry_metrics": {"renamarr.scan.count": matched},
                "matchers": [
                    {
                        "id": "renamarr.resource",
                        "matched": resources_matched,
                        "errors": 0,
                    },
                    {"id": "renamarr.log", "matched": 1, "errors": 0},
                ],
            },
            "samples": [
                {
                    "type": "PolicyFinding",
                    "id": finding,
                    "signal_type": signal_type,
                    "context": {"attribute_key": field},
                }
                for finding, field in entries
            ]
            + list(samples),
        }
    ).encode()


@pytest.mark.parametrize("ci", [True, False])
def test_delivery_findings_are_counted_once_across_replays(
    ci: bool, mocker: MockerFixture, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary"
    mocker.patch.dict(
        os.environ, {"GITHUB_STEP_SUMMARY": str(summary)} if ci else {}, clear=True
    )
    request = ExportLogsServiceRequest()
    resource = request.resource_logs.add()
    resource.resource.attributes.add(
        key="service.name"
    ).value.string_value = "synthetic"
    record = resource.scope_logs.add().log_records.add()
    record.attributes.add(key="renamarr.dry_run").value.bool_value = True
    body = request.SerializeToString()
    shared_notice = ("not_stable", "renamarr.service")
    shared_exception = _span(
        "renamarr.http.client",
        "undefined_enum_variant",
        "error.type",
        "400",
        attributes={"http.response.status_code": 400},
    )

    captures = live.Captures()
    receiver = {
        "/v1/logs": [body],
        "/v1/traces": [b"trace"],
        "/v1/metrics": [b"metrics"],
        "/reject": [b"rejected"],
    }
    captures.add(receiver)
    os.environ["RENAMARR_TRACE_EXCLUDE"] = "http"
    os.environ["OTEL_RESOURCE_ATTRIBUTES"] = "service.namespace=media"
    captures.add(receiver)
    mocker.patch.object(live, "_check_metrics")
    replay = mocker.patch.object(
        live,
        "_replay",
        side_effect=[
            _report(
                shared_notice,
                ("opt_in_attribute_not_present", "renamarr.instance"),
                samples=(shared_exception,),
            )
            if ci
            else _report(),
            _report(),
            _report(("type_mismatch", "renamarr.dry_run"), signal_type="log"),
            _report(shared_notice, samples=(shared_exception,)) if ci else _report(),
            _report(
                ("required_attribute_not_present", "service.name"),
                signal_type="resource",
            ),
            _report(
                (
                    "conditionally_required_attribute_not_present",
                    "renamarr.failure_reason",
                ),
                signal_type="metric",
            )
            if ci
            else _report(),
        ],
    )
    live.check(captures)
    expected = [("/v1/traces", b"trace"), ("/v1/logs", body)]
    assert replay.call_args_list[:2] == [mocker.call(expected)] * 2
    assert b"invalid" in replay.call_args_list[2].args[0][0][1]
    assert replay.call_args_list[3] == mocker.call(
        expected + [("/v1/metrics", b"metrics")]
    )
    assert replay.call_args_list[-1] == mocker.call([("/v1/metrics", b"metrics")] * 2)
    resource_control = ExportLogsServiceRequest.FromString(
        replay.call_args_list[-2].args[0][0][1]
    )
    assert not resource_control.resource_logs[0].resource.attributes
    output = capsys.readouterr().out
    assert "All synthetic resources, spans and logs matched" in output
    assert "Negative control detected `type_mismatch`" in output
    assert "OTLP exports covered every workflow metric" in output
    assert "<code>type_mismatch</code> | <code>renamarr.dry_run</code>" not in unescape(
        output
    )
    assert "Namespace-free replay failures" not in output
    if ci:
        assert summary.read_text() == output
        assert [
            line
            for line in unescape(output).splitlines()
            if "<code>not_stable</code> | <code>renamarr.service</code>" in line
        ] == [
            "| <code>span</code> | <code>not_stable</code> | <code>renamarr.service</code> | 1 |"
        ]
        assert [
            line
            for line in unescape(output).splitlines()
            if "<code>undefined_enum_variant</code> | <code>error.type</code>" in line
        ] == [
            "| Exception | <code>span</code> | <code>undefined_enum_variant</code> | <code>error.type</code> | 1 |"
        ]
        assert "renamarr.failure_reason" in unescape(output)
        assert "<details>" in output
    else:
        assert "| Exception |" not in output
        assert "<details>" not in output


@pytest.mark.parametrize(
    "group", ["standard", "excluded", "metrics", "without_namespace"]
)
def test_missing_deliveries_stop_before_weaver(
    group: str, mocker: MockerFixture
) -> None:
    captures = _captures()
    setattr(captures, group, [])
    replay = mocker.patch.object(live, "_replay")
    with pytest.raises(SystemExit, match="Missing OTLP deliveries"):
        live.check(captures)
    replay.assert_not_called()


@pytest.mark.parametrize(
    ("hook", "outcome", "missing"),
    [
        pytest.param("", "passed", True, id="metric-only"),
        pytest.param("setup(): pytest.skip()", "skipped", True, id="skipped"),
        pytest.param("call(): pytest.fail()", "failed", False, id="failure"),
        pytest.param(
            "teardown(nextitem):\n    if nextitem is None: pytest.fail()",
            "error",
            False,
            id="last-teardown",
        ),
    ],
)
def test_live_session_requires_deliveries_only_after_success(
    hook: str, outcome: str, missing: bool, tmp_path: Path
) -> None:
    selection = "test_metric_examples"
    if hook:
        (tmp_path / "live_probe.py").write_text(
            f"import pytest\ndef pytest_runtest_{hook}\n"
        )
        selection = "test_http_response_and_transport_status -p live_probe"
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "--no-cov", "-qx", "tests/telemetry"],
        env={
            **os.environ,
            "PYTHONPATH": str(tmp_path),
            "PYTEST_ADDOPTS": f"-k {selection}",
            "RENAMARR_WEAVER_LIVE": "1",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert f" {outcome}" in run.stdout
    assert run.returncode == 1
    if missing:
        assert "Missing OTLP deliveries" in run.stderr
    else:
        assert not run.stderr
        assert "## Weaver live-check" not in run.stdout


def test_control_requires_a_dry_run_field() -> None:
    request = ExportLogsServiceRequest()
    request.resource_logs.add().scope_logs.add().log_records.add().attributes.add(
        key="renamarr.service"
    )
    with pytest.raises(AssertionError, match="renamarr.dry_run"):
        live._mismatch([("/v1/logs", request.SerializeToString())])


@pytest.mark.parametrize(
    ("signal", "finding", "field", "replay_index"),
    [
        ("span", "required_attribute_not_present", "renamarr.service", 1),
        ("span", "deprecated", "renamarr.instance", 1),
        ("log", "type_mismatch", "renamarr.dry_run", 1),
        ("log", "deprecated", "http.method", 1),
        ("resource", "missing_attribute", "service.name", 5),
        ("resource", "type_mismatch", "telemetry.sdk.version", 5),
        ("metric", "missing_attribute", "service.name", 5),
        ("metric", "unit_mismatch", "", 5),
        pytest.param(
            "resource",
            "type_mismatch",
            "telemetry.sdk.language",
            3,
            id="namespace-free-only",
        ),
    ],
)
def test_unexpected_findings_fail_after_writing_the_summary(
    signal: str,
    finding: str,
    field: str,
    replay_index: int,
    mocker: MockerFixture,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    summary = tmp_path / "summary"
    mocker.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)})
    mocker.patch.object(live, "_mismatch", return_value=[])
    mocker.patch.object(live, "_missing_service", return_value=[])
    mocker.patch.object(live, "_check_metrics")
    report = _report((finding, field), signal_type=signal)
    control = _report(("type_mismatch", "renamarr.dry_run"), signal_type="log")
    replays = [
        _report(),
        _report(),
        control,
        _report(),
        _report(
            ("required_attribute_not_present", "service.name"), signal_type="resource"
        ),
        _report(),
    ]
    replays[replay_index] = report
    mocker.patch.object(live, "_replay", side_effect=replays)
    with pytest.raises(SystemExit, match=f"{signal} {finding}") as failure:
        live.check(_captures())
    assert isinstance(failure.value.code, str)
    output = capsys.readouterr().out
    assert summary.read_text() == output
    row = f"<code>{signal}</code> | <code>{finding}</code> | <code>{field or live._METRIC_PROPERTIES[finding]}</code>"
    delivery, _, namespace = unescape(output).partition(
        "### Namespace-free replay failures"
    )
    if replay_index == 3:
        assert row not in delivery
        assert f"| {row} | 1 |" in namespace
        assert f"Namespace-free replay / {signal} {finding}" in failure.value.code
    else:
        assert f"| Failure | {row} | 1 |" in delivery
        assert not namespace
    assert "All synthetic resources, spans and logs matched" not in output


def test_unmatched_metric_resource_fails(mocker: MockerFixture) -> None:
    mocker.patch.object(live, "_replay", return_value=_report(resources_matched=0))
    with pytest.raises(AssertionError, match=r"renamarr\.resource"):
        live._assess([], mode="metrics")


def test_unmatched_span_fails(mocker: MockerFixture) -> None:
    mocker.patch.object(live, "_replay", return_value=_report(matched=0))
    with pytest.raises(AssertionError, match="Incomplete registry span coverage"):
        live._assess([])


@pytest.mark.parametrize("report", [_report(matched=0), _report(total=2)])
def test_metric_replay_rejects_missing_or_unmatched_metrics(
    report: bytes, mocker: MockerFixture
) -> None:
    mocker.patch.object(live, "_replay", return_value=report)
    with pytest.raises(AssertionError, match="Incomplete registry metric coverage"):
        live._assess([], mode="metrics")


def test_replay_stops_before_reading_report(mocker: MockerFixture) -> None:
    popen = mocker.patch("subprocess.Popen")
    process = popen.return_value.__enter__.return_value
    process.poll.side_effect = [None, None, 0]
    process.wait.return_value = 0
    mocker.patch.object(
        Path,
        "read_text",
        side_effect=[
            "",
            "OTLP HTTP listener started on 127.0.0.1:10001\nPOST to http://127.0.0.1:10002/stop",
        ],
    )
    request = mocker.patch("urllib3.request")
    request.return_value.status = 200
    request.return_value.data = b"report"
    assert live._replay([("/v1/logs", b"body")]) == b"report"
    assert popen.call_args.args[0][-2:] == ["--config", Path("otel/live-check.toml")]
    assert [call.args for call in request.call_args_list] == [
        ("GET", "http://127.0.0.1:10002/health"),
        ("POST", "http://127.0.0.1:10001/v1/logs"),
        ("POST", "http://127.0.0.1:10002/stop"),
        ("GET", "http://127.0.0.1:10002/report"),
        ("POST", "http://127.0.0.1:10002/shutdown"),
    ]
    assert request.call_args_list[1].kwargs["body"] == b"body"
    process.kill.assert_not_called()


@pytest.mark.parametrize("failure", ["startup", "http", "exit"])
def test_replay_errors_stop_the_listener(failure: str, mocker: MockerFixture) -> None:
    process = mocker.patch("subprocess.Popen").return_value.__enter__.return_value
    process.poll.return_value = 1 if failure == "startup" else None
    process.wait.return_value = 1
    if failure != "startup":
        mocker.patch.object(live, "_ports", return_value=(10001, 10002))
        response = mocker.patch("urllib3.request").return_value
        response.status = 500 if failure == "http" else 200
    with pytest.raises(RuntimeError):
        live._replay([])
    assert process.kill.called == (failure != "startup")


def _span(
    owner: str,
    reason: str,
    field: str,
    value: str | int,
    *,
    attributes: dict[str, object] | None = None,
    status: str = "error",
) -> live.JsonObject:
    fields = [
        {"name": name, "value": entry_value, "live_check_result": {}}
        for name, entry_value in (attributes or {}).items()
    ]
    fields.append(
        {
            "name": field,
            "value": value,
            "live_check_result": {
                "all_advice": [
                    {
                        "type": "PolicyFinding",
                        "id": reason,
                        "signal_type": "span",
                        "context": {"attribute_key": field, "attribute_value": value},
                    }
                ]
            },
        }
    )
    return {
        "span": {
            "kind": "client" if owner == "renamarr.http.client" else "internal",
            "status": {"code": status},
            "attributes": fields,
            "live_check_result": {
                "match_info": {
                    "signal": owner,
                    "signal_matcher": owner,
                    "entries": [{"matcher": owner, "signal": owner}],
                    "unmatched": False,
                }
            },
        },
    }


@pytest.mark.parametrize(
    ("owner", "reason", "field", "value", "attrs", "expected"),
    [
        ("renamarr.http.client", "deprecated", "http.status_code", 200, {}, False),
        ("renamarr.http.client", "deprecated", "http.method", "GET", {}, False),
        ("renamarr.item", "deprecated", "http.method", "GET", {}, False),
        (
            "renamarr.http.client",
            "illegal_namespace",
            "renamarr.command.id",
            17,
            {
                "url.template": "/api/v3/command/{id}",
                "renamarr.operation": "command_status",
            },
            False,
        ),
        (
            "renamarr.http.client",
            "illegal_namespace",
            "renamarr.command.id",
            17,
            {"url.template": "/api/v3/rename", "renamarr.operation": "file_preview"},
            False,
        ),
        (
            "renamarr.http.client",
            "illegal_namespace",
            "renamarr.command.id",
            17,
            {"url.template": "/api/v3/rename", "renamarr.operation": "command_status"},
            False,
        ),
        (
            "renamarr.command.wait",
            "illegal_namespace",
            "renamarr.command.id",
            17,
            {},
            False,
        ),
        (
            "renamarr.command.wait",
            "illegal_namespace",
            "renamarr.command.id",
            "17",
            {},
            False,
        ),
        (
            "renamarr.http.client",
            "undefined_enum_variant",
            "error.type",
            "400",
            {"http.response.status_code": 400},
            True,
        ),
        (
            "renamarr.http.client",
            "undefined_enum_variant",
            "error.type",
            "500",
            {},
            False,
        ),
        (
            "renamarr.http.client",
            "undefined_enum_variant",
            "error.type",
            "transport_error",
            {},
            True,
        ),
        (
            "renamarr.http.client",
            "undefined_enum_variant",
            "error.type",
            "transport_error",
            {"http.response.status_code": 200},
            True,
        ),
        (
            "renamarr.http.client",
            "undefined_enum_variant",
            "error.type",
            "400",
            {"http.status_code": 500, "http.response.status_code": 400},
            False,
        ),
        (
            "renamarr.http.client",
            "undefined_enum_variant",
            "error.type",
            "400",
            {"http.response.status_code": "400"},
            False,
        ),
        (
            "renamarr.http.client",
            "undefined_enum_variant",
            "error.type",
            "600",
            {"http.response.status_code": 600},
            False,
        ),
        (
            "renamarr.item",
            "undefined_enum_variant",
            "error.type",
            "ArrOperationError",
            {"renamarr.outcome": "failed"},
            True,
        ),
        (
            "renamarr.scan",
            "undefined_enum_variant",
            "error.type",
            "ValueError",
            {"renamarr.outcome": "failed"},
            True,
        ),
        (
            "renamarr.item",
            "undefined_enum_variant",
            "error.type",
            "ValueError",
            {"renamarr.outcome": "failed"},
            False,
        ),
        (
            "renamarr.scan",
            "undefined_enum_variant",
            "error.type",
            "ValueError",
            {},
            False,
        ),
    ],
)
def test_span_exceptions_require_the_evidenced_owner_and_value(
    owner: str,
    reason: str,
    field: str,
    value: str | int,
    attrs: dict[str, object],
    expected: bool,
    mocker: MockerFixture,
) -> None:
    sample = _span(owner, reason, field, value, attributes=attrs)
    mocker.patch.object(live, "_replay", return_value=_report(samples=(sample,)))
    assert live._assess([]) == {("span", reason, field, expected): 1}


@pytest.mark.parametrize(
    "change",
    [
        "no-match",
        "wrong-winner",
        "ambiguous-match",
        "unmatched",
        "duplicate-field",
        "wrong-owner-field",
        "unknown-reason",
        "wrong-signal",
        "no-value",
        "wrong-value",
        "no-error-status",
        "wrong-http-kind",
        "wrong-app-kind",
    ],
)
def test_incomplete_or_ambiguous_span_evidence_fails(
    change: str, mocker: MockerFixture
) -> None:
    sample = _span(
        "renamarr.http.client" if change != "wrong-app-kind" else "renamarr.scan",
        "undefined_enum_variant",
        "error.type",
        "400" if change != "wrong-app-kind" else "ValueError",
        attributes={"http.response.status_code": 400, "renamarr.outcome": "failed"},
    )
    span = sample["span"]
    match_info = span["live_check_result"]["match_info"]
    entry = span["attributes"][-1]
    node = entry["live_check_result"]["all_advice"][0]
    match change:
        case "no-match":
            del span["live_check_result"]["match_info"]
        case "wrong-winner":
            match_info["signal_matcher"] = "fixture"
        case "ambiguous-match":
            match_info["entries"].append({"matcher": "fixture", "signal": "fixture"})
        case "unmatched":
            match_info["unmatched"] = True
        case "duplicate-field":
            span["attributes"].append(entry)
        case "wrong-owner-field":
            node["context"]["attribute_key"] = "http.response.status_code"
        case "unknown-reason":
            node["id"] = "not_deprecated"
        case "wrong-signal":
            node["signal_type"] = "log"
        case "no-value":
            del node["context"]["attribute_value"]
        case "wrong-value":
            node["context"]["attribute_value"] = "500"
        case "no-error-status":
            span["status"]["code"] = "unset"
        case "wrong-http-kind":
            span["kind"] = "internal"
        case _:
            span["kind"] = "client"
    mocker.patch.object(live, "_replay", return_value=_report(samples=(sample,)))
    finding = (node["signal_type"], node["id"], node["context"]["attribute_key"], False)
    assert live._assess([]) == {finding: 2 if change == "duplicate-field" else 1}


def test_control_requires_service_name_on_the_resource() -> None:
    request = ExportLogsServiceRequest()
    request.resource_logs.add().resource.attributes.add(key="test.attribute")
    with pytest.raises(AssertionError, match="Expected service.name"):
        live._missing_service(
            [("/v1/traces", b"trace"), ("/v1/logs", request.SerializeToString())]
        )


@pytest.mark.parametrize(
    "namespace_free", [False, True], ids=["delivery", "namespace-free"]
)
def test_live_report_keeps_dynamic_labels_in_cells_and_on_one_stderr_line(
    tmp_path: Path,
    namespace_free: bool,
) -> None:
    summary = tmp_path / "summary"
    summary.write_text("Previous step\n")
    finding = ("span", "pipe | tick `\nnext\x1b", "[field]: * |", False)
    payload = repr({finding: 1})
    arguments = f"{{}}, namespace_free={payload}" if namespace_free else payload
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            f"from scripts.weaver_live_check import _report; _report({arguments})",
        ],
        env={**os.environ, "GITHUB_STEP_SUMMARY": str(summary)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    category = "" if namespace_free else "Failure | "
    expected = f"| {category}<code>span</code> | <code>pipe &#124; tick &#96;&#92;nnext&#92;x1b</code> | <code>&#91;field&#93;&#58; &#42; &#124;</code> | 1 |"
    assert expected in result.stdout.splitlines()
    assert ("### Namespace-free replay failures" in result.stdout) is namespace_free
    source = "Namespace-free replay / " if namespace_free else ""
    assert result.stderr.splitlines() == [
        "Unexpected Weaver findings:",
        rf"- {source}span pipe | tick `\nnext\x1b on \x5bfield]\x3a * |",
    ]
    assert summary.read_text().startswith("Previous step\n")
    assert expected in summary.read_text().splitlines()


@pytest.mark.parametrize(
    ("attributes", "expected"),
    [
        (["service.name"], {}),
        (["service.name", "service.namespace"], {}),
        (
            [],
            {("resource", "required_attribute_not_present", "service.name", False): 1},
        ),
    ],
)
def test_resource_presence_is_checked_on_the_matched_sample(
    attributes: list[str],
    expected: dict[tuple[str, str, str, bool], int],
    mocker: MockerFixture,
) -> None:
    resource = {
        "attributes": [{"name": name} for name in attributes],
        "live_check_result": {
            "match_info": {
                "entries": [
                    {
                        "matcher": "renamarr.resource",
                        "attribute_groups": ["renamarr.resource"],
                    }
                ]
            }
        },
    }
    mocker.patch.object(
        live, "_replay", return_value=_report(samples=({"resource": resource},))
    )
    assert (
        live._assess([], mode="resources", required_resources={"service.name"})
        == expected
    )


def test_resource_sample_requires_match_evidence(mocker: MockerFixture) -> None:
    sample = {"resource": {"attributes": [], "live_check_result": {}}}
    mocker.patch.object(live, "_replay", return_value=_report(samples=(sample,)))
    with pytest.raises(AssertionError, match="Missing Weaver resource match evidence"):
        live._assess([], mode="resources", required_resources={"service.name"})


def test_live_startup_error_omits_subprocess_payload(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    mocker.patch.object(
        live,
        "_fields",
        side_effect=subprocess.CalledProcessError(
            1, "synthetic", stderr=b"private diagnostics"
        ),
    )
    with pytest.raises(SystemExit) as error:
        live.check(_captures())
    assert error.value.code == "Could not complete the Weaver replay."
    assert not capsys.readouterr().out
