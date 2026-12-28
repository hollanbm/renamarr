import json
import os
import runpy
from pathlib import Path

import pytest
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from pytest_mock import MockerFixture

from scripts import weaver_live_check as live


def _report(
    *entries: tuple[str, str],
    matched: int = 1,
    resources_matched: int = 1,
    signal_type: str = "span",
    total: int = 1,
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
            ],
        }
    ).encode()


@pytest.mark.parametrize("ci", [True, False])
def test_reports_findings_separately_from_control(
    ci: bool, mocker: MockerFixture, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary"
    mocker.patch.dict(
        os.environ, {"GITHUB_STEP_SUMMARY": str(summary)} if ci else {}, clear=True
    )
    request = ExportLogsServiceRequest()
    record = request.resource_logs.add().scope_logs.add().log_records.add()
    record.attributes.add(key="renamarr.dry_run").value.bool_value = True
    body = request.SerializeToString()

    def delivery(args: list[str], plugins: list[live.Captures]) -> int:
        item = mocker.Mock(
            funcargs={
                "receiver": {
                    "/v1/logs": [body],
                    "/v1/traces": [b"trace"],
                    "/v1/metrics": [b"metrics"],
                    "/reject": [b"rejected"],
                }
            }
        )
        plugins[0].pytest_runtest_call(item)
        os.environ["RENAMARR_TRACE_EXCLUDE"] = "http"
        plugins[0].pytest_runtest_call(item)
        return 0

    mocker.patch("pytest.main", side_effect=delivery)
    mocker.patch.object(live, "_check_metrics")
    replay = mocker.patch.object(
        live,
        "_replay",
        side_effect=[
            _report(
                ("deprecated", "http.method"),
                ("not_stable", "renamarr.service"),
                ("illegal_namespace", "renamarr.command.id"),
                ("undefined_enum_variant", "error.type"),
                ("opt_in_attribute_not_present", "renamarr.instance"),
            )
            if ci
            else _report(),
            _report(),
            _report(("type_mismatch", "renamarr.dry_run"), signal_type="log"),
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
    live._main()
    expected = [("/v1/traces", b"trace"), ("/v1/logs", body)]
    assert replay.call_args_list[:2] == [mocker.call(expected)] * 2
    assert b"invalid" in replay.call_args_list[2].args[0][0][1]
    assert replay.call_args == mocker.call([("/v1/metrics", b"metrics")] * 2)
    output = capsys.readouterr().out
    assert "All synthetic resources, spans and logs matched" in output
    assert "Negative control detected `type_mismatch`" in output
    assert "OTLP exports covered every workflow metric" in output
    assert "| `type_mismatch` | `renamarr.dry_run`" not in output
    if ci:
        assert summary.read_text() == output
        assert "Exception | span | `deprecated` | `http.method`" in output
        assert (
            "Exception | span | `illegal_namespace` | `renamarr.command.id`" in output
        )
        assert "renamarr.failure_reason" in output
        assert "<details>" in output
    else:
        assert "| Exception |" not in output
        assert "<details>" not in output


def test_delivery_failure_stops_before_replay(mocker: MockerFixture) -> None:
    mocker.patch("pytest.main", return_value=1)
    with pytest.raises(SystemExit) as error:
        runpy.run_path(str(live.__file__), run_name="__main__")
    assert error.value.code == 1


def test_control_requires_a_dry_run_field() -> None:
    request = ExportLogsServiceRequest()
    request.resource_logs.add().scope_logs.add().log_records.add().attributes.add(
        key="renamarr.service"
    )
    with pytest.raises(AssertionError, match="renamarr.dry_run"):
        live._mismatch([("/v1/logs", request.SerializeToString())])


@pytest.mark.parametrize(
    ("signal", "finding", "field"),
    [
        ("span", "required_attribute_not_present", "renamarr.service"),
        ("span", "deprecated", "renamarr.instance"),
        ("log", "type_mismatch", "renamarr.dry_run"),
        ("log", "deprecated", "http.method"),
        ("resource", "missing_attribute", "service.name"),
        ("resource", "type_mismatch", "telemetry.sdk.version"),
        ("metric", "missing_attribute", "service.name"),
        ("metric", "unit_mismatch", ""),
    ],
)
def test_unexpected_findings_fail_after_writing_the_summary(
    signal: str,
    finding: str,
    field: str,
    mocker: MockerFixture,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    summary = tmp_path / "summary"
    mocker.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)})
    mocker.patch("pytest.main", return_value=0)
    mocker.patch.object(live, "_mismatch", return_value=[])
    mocker.patch.object(live, "_check_metrics")
    report = _report((finding, field), signal_type=signal)
    control = _report(("type_mismatch", "renamarr.dry_run"), signal_type="log")
    mocker.patch.object(
        live,
        "_replay",
        side_effect=[
            _report(),
            report if signal in {"span", "log"} else _report(),
            control,
            report if signal in {"resource", "metric"} else _report(),
        ],
    )
    with pytest.raises(SystemExit, match=f"{signal} {finding}"):
        live._main()
    output = capsys.readouterr().out
    assert summary.read_text() == output
    assert f"Failure | {signal} | `{finding}` | `{field or '—'}`" in output
    assert "All synthetic resources, spans and logs matched" not in output


def test_unmatched_metric_resource_fails(mocker: MockerFixture) -> None:
    mocker.patch.object(live, "_replay", return_value=_report(resources_matched=0))
    with pytest.raises(AssertionError, match=r"renamarr\.resource"):
        live._assess([], mode="metrics")


def test_unmatched_span_fails(mocker: MockerFixture) -> None:
    mocker.patch.object(live, "_replay", return_value=_report(matched=0))
    with pytest.raises(AssertionError, match=r"renamarr\.scan"):
        live._assess([])


@pytest.mark.parametrize("report", [_report(matched=0), _report(total=2)])
def test_metric_replay_rejects_missing_or_unmatched_metrics(
    report: bytes, mocker: MockerFixture
) -> None:
    mocker.patch.object(live, "_replay", return_value=report)
    with pytest.raises(AssertionError, match=r"renamarr\.scan\.count"):
        live._assess([], mode="metrics")


def test_replay_stops_before_reading_report(mocker: MockerFixture) -> None:
    process = mocker.patch("subprocess.Popen").return_value.__enter__.return_value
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
    connection = mocker.patch.object(live, "HTTPConnection").return_value
    response = connection.getresponse.return_value
    response.status = 200
    response.read.return_value = b"report"
    assert live._replay([("/v1/logs", b"body")]) == b"report"
    assert [call.args[1] for call in connection.request.call_args_list] == [
        "/health",
        "/v1/logs",
        "/stop",
        "/report",
        "/shutdown",
    ]
    process.kill.assert_not_called()


@pytest.mark.parametrize("failure", ["startup", "http", "exit"])
def test_replay_errors_stop_the_listener(failure: str, mocker: MockerFixture) -> None:
    process = mocker.patch("subprocess.Popen").return_value.__enter__.return_value
    process.poll.return_value = 1 if failure == "startup" else None
    process.wait.return_value = 1
    if failure != "startup":
        mocker.patch.object(live, "_ports", return_value=(10001, 10002))
        response = mocker.patch.object(
            live, "HTTPConnection"
        ).return_value.getresponse.return_value
        response.status = 500 if failure == "http" else 200
    with pytest.raises(RuntimeError):
        live._replay([])
    assert process.kill.called == (failure != "startup")
