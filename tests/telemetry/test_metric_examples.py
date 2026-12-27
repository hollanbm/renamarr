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
            json.dumps(
                {"advice_type_counts": dict.fromkeys(EXAMPLES["negative"], 1)}
            ).encode(),
        ],
    )
    live._check_metrics()
    valid, invalid = [json.loads(call.kwargs["input"]) for call in check.call_args_list]
    assert len({sample["metric"]["name"] for sample in valid}) == 10
    assert len(invalid) == 6
