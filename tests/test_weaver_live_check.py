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
    signal_type: str = "span",
    total: int = 1,
) -> bytes:
    return json.dumps(
        {
            "statistics": {
                "total_entities_by_type": {"span": 1, "log": 1, "metric": total},
                "seen_registry_spans": {"renamarr.scan": matched},
                "seen_registry_metrics": {"renamarr.scan.count": matched},
                "matchers": [{"id": "renamarr.log", "matched": 1, "errors": 0}],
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
                ("type_mismatch", "renamarr.instance"),
            )
            if ci
            else _report(),
            _report(),
            _report(("type_mismatch", "renamarr.dry_run")),
            _report(
                (
                    "conditionally_required_attribute_not_present",
                    "renamarr.failure_reason",
                ),
                signal_type="metric",
            )
            if ci
            else _report(("missing_attribute", "service.name"), signal_type="resource"),
        ],
    )
    live._main()
    expected = [("/v1/traces", b"trace"), ("/v1/logs", body)]
    assert replay.call_args_list[:2] == [mocker.call(expected)] * 2
    assert b"invalid" in replay.call_args_list[2].args[0][0][1]
    assert replay.call_args == mocker.call([("/v1/metrics", b"metrics")] * 2)
    output = capsys.readouterr().out
    assert "Negative control detected `type_mismatch`" in output
    assert "OTLP exports covered every workflow metric" in output
    assert "| `type_mismatch` | `renamarr.dry_run`" not in output
    if ci:
        assert summary.read_text() == output
        assert "Known HTTP | `deprecated` | `http.method`" in output
        assert "Review | `type_mismatch` | `renamarr.instance`" in output
        assert "renamarr.failure_reason" in output
        assert "<details>" in output
    else:
        assert "Review | `missing_attribute` | `service.name`" in output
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
    ("report", "expected"),
    [
        (_report(matched=0), r"renamarr\.scan"),
        (
            _report(("required_attribute_not_present", "renamarr.service")),
            "required_attribute_not_present",
        ),
    ],
)
def test_missing_matches_or_required_exclusion_fields_fail(
    report: bytes, expected: str, mocker: MockerFixture
) -> None:
    mocker.patch("pytest.main", return_value=0)
    mocker.patch.object(live, "_replay", side_effect=[_report(), report])
    with pytest.raises(AssertionError, match=expected):
        live._main()


@pytest.mark.parametrize(
    ("report", "expected"),
    [
        (_report(matched=0), r"renamarr\.scan\.count"),
        (_report(total=2), r"renamarr\.scan\.count"),
        (
            _report(("missing_attribute", "renamarr.media.id"), signal_type="metric"),
            "missing_attribute",
        ),
        (_report(("unit_mismatch", "metric"), signal_type="metric"), "unit_mismatch"),
    ],
)
def test_metric_replay_rejects_missing_or_unmatched_metrics_and_invalid_fields(
    report: bytes, expected: str, mocker: MockerFixture
) -> None:
    mocker.patch.object(live, "_replay", return_value=report)
    with pytest.raises(AssertionError, match=expected):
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
