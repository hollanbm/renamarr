import json
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from scripts import weaver_live_check as live

EXAMPLES: dict[str, dict[str, list[live.Measurement]]] = json.loads(
    Path("otel/metric-examples.json").read_text()
)


@pytest.mark.parametrize(
    ("case", "files", "outcomes"),
    [
        ("preview", {"rename.files.planned": 8, "rename.folders.planned": 1}, []),
        ("verified", {"rename.files.verified": 8}, [("file_renames", "success", 1)]),
        (
            "incomplete",
            {},
            [("file_renames", "failed", 1), ("folder_renames", "skipped", 1)],
        ),
    ],
)
def test_one_series_with_eight_pending_files(
    case: str, files: dict[str, int], outcomes: list[tuple[str, str, int]]
) -> None:
    rows = EXAMPLES["positive"][case]
    assert [r["value"] for r in rows if r["name"] == "media.discovered"] == [1]
    assert [
        (r["name"], r["value"])
        for r in rows
        if r["name"].startswith(("rename.files.", "rename.folders."))
    ] == list(files.items())
    assert [
        (r["attributes"]["phase"], r["attributes"]["outcome"], r["value"])
        for r in rows
        if r["name"] == "rename.items"
    ] == outcomes
    for row in rows:
        if "dry_run" in row["attributes"]:
            assert row["attributes"]["dry_run"] is (case == "preview")
        if case == "preview":
            assert not row["name"].startswith("command.")


def test_measurements_use_only_dimensions_valid_for_the_operation() -> None:
    for rows in EXAMPLES["positive"].values():
        for row in rows:
            attrs = row["attributes"]
            match row["name"]:
                case "scan.count" | "scan.duration":
                    assert set(attrs) == {"dry_run", "outcome"}
                    assert attrs["outcome"] in {"success", "failed"}
                case "phase.duration":
                    assert set(attrs) == {"dry_run", "phase", "outcome"}
                    if attrs["outcome"] == "planned":
                        assert attrs["dry_run"] is True
                        assert attrs["phase"] in {"file_renames", "folder_renames"}
                case "media.discovered":
                    assert set(attrs) == {"dry_run"}
                case "rename.items":
                    assert set(attrs) == {"dry_run", "phase", "outcome"}
                    assert attrs["phase"] in {"file_renames", "folder_renames"}
                    assert attrs["outcome"] in {"success", "failed", "skipped"}
                    assert not attrs["dry_run"] or attrs["outcome"] != "success"
                case "command.polls" | "command.wait.duration":
                    assert attrs["outcome"] in {"success", "failed"}
                    required = {"command", "outcome"}
                    if attrs["outcome"] == "failed":
                        required.add("failure_reason")
                    assert set(attrs) == required
                case _:
                    assert not attrs


def test_checks_all_metric_examples_and_control_findings(mocker: MockerFixture) -> None:
    check = mocker.patch(
        "subprocess.check_output",
        side_effect=[
            b'{"seen_registry_metrics":{"renamarr.scan.count":1},"advice_type_counts":{"not_stable":1}}',
            "\n".join(map(json.dumps, [*_negative_observations(), {}])).encode(),
        ],
    )
    live._check_metrics()
    valid, invalid = [json.loads(call.kwargs["input"]) for call in check.call_args_list]
    assert len({sample["metric"]["name"] for sample in valid}) == 10
    assert len(invalid) == 6


def _negative_observations() -> list[live.JsonObject]:
    def sample(name: str, reason: str, key: str | None = None) -> live.JsonObject:
        findings = [
            {
                "type": "PolicyFinding",
                "signal_type": "metric",
                "id": reason,
                "level": "information"
                if reason == "undefined_enum_variant"
                else "improvement",
                "context": {"attribute_key": key},
            }
        ]
        if reason == "unexpected_attribute":
            findings.extend(
                [
                    {**findings[0], "id": "missing_attribute", "level": "violation"},
                    {**findings[0], "id": "extends_namespace", "level": "information"},
                ]
            )
        return {"metric": {"name": "renamarr." + name, "advice": findings}}

    return [
        sample("scan.duration", "unit_mismatch"),
        sample("rename.files.planned", "unexpected_instrument"),
        sample("media.discovered", "type_mismatch", "renamarr.dry_run"),
        sample("scan.count", "undefined_enum_variant", "renamarr.outcome"),
        sample("rename.files.verified", "unexpected_attribute", "renamarr.media.id"),
        sample("scan.count", "required_attribute_not_present", "renamarr.outcome"),
    ]


@pytest.mark.parametrize(
    ("mismatch", "message"),
    [
        ("swap-metric", "Wrong metric for unit_mismatch"),
        ("swap-same-metric", "Unexpected findings for undefined_enum_variant"),
        ("wrong-field", "Unexpected findings for type_mismatch"),
        ("extra", "Unexpected findings for type_mismatch"),
        ("extra-informational", "Unexpected findings for undefined_enum_variant"),
        ("missing", "Expected one sample per metric control"),
        ("extra-measurement", "Expected one measurement per metric control"),
        ("missing-case", "Metric control names changed"),
    ],
)
def test_rejects_controls_without_the_exact_sample_findings(
    mismatch: str, message: str
) -> None:
    cases = EXAMPLES["negative"].copy()
    samples = _negative_observations()
    match mismatch:
        case "swap-metric":
            samples[0], samples[1] = samples[1], samples[0]
        case "swap-same-metric":
            samples[3], samples[5] = samples[5], samples[3]
        case "wrong-field":
            samples[2]["metric"]["advice"][0]["context"]["attribute_key"] = (
                "renamarr.outcome"
            )
        case "extra":
            samples[2]["metric"]["advice"].append(samples[0]["metric"]["advice"][0])
        case "extra-informational":
            findings = samples[3]["metric"]["advice"]
            findings.append({**findings[0], "id": "extends_namespace"})
        case "missing":
            samples.pop()
        case "extra-measurement":
            cases["unit_mismatch"] = cases["unit_mismatch"] * 2
            assert len(EXAMPLES["negative"]["unit_mismatch"]) == 1
        case _:
            del cases["unit_mismatch"]
    with pytest.raises(AssertionError, match=message):
        live._metric_controls(cases, samples)


@pytest.mark.parametrize(
    ("metrics", "findings", "message"),
    [
        ({}, {}, "missed registry coverage"),
        ({"renamarr.scan.count": 0}, {}, "missed registry coverage"),
        ({"renamarr.scan.count": 1}, {"type_mismatch": 1}, "Unexpected findings"),
    ],
)
def test_positive_metric_examples_require_coverage_and_no_failures(
    metrics: dict[str, int],
    findings: dict[str, int],
    message: str,
    mocker: MockerFixture,
) -> None:
    mocker.patch(
        "subprocess.check_output",
        return_value=json.dumps(
            {
                "seen_registry_metrics": metrics,
                "advice_type_counts": findings,
            }
        ).encode(),
    )
    with pytest.raises(AssertionError, match=message):
        live._check_metrics()
