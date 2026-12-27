from contextlib import nullcontext
from unittest.mock import Mock, call

import pytest
from opentelemetry.metrics import NoOpMeter
from pyconfigparser import configparser
from pytest_mock import MockerFixture

from config_schema import CONFIG_SCHEMA
from main import Main
from renamarr.exceptions import ArrOperationError
from renamarr.models.command import CommandStatus
from renamarr.models.media import (
    FileRenameBatch,
    FileRenameCandidate,
    FileRenamePreview,
    MediaItem,
)
from renamarr.protocols import ArrAdapter
from renamarr.renamarr import Renamarr
from renamarr.telemetry.metrics import ScanMetrics, WorkflowMetrics


@pytest.fixture
def instruments(mocker: MockerFixture) -> Mock:
    return mocker.Mock(spec=WorkflowMetrics(NoOpMeter("renamarr")))


@pytest.mark.parametrize(
    "failure", ["setup", "empty", "discovery", "interrupted", "cleanup"]
)
def test_failed_jobs_record_only_entered_phases(
    failure: str, instruments: Mock, mocker: MockerFixture, restore_default_logger: None
) -> None:
    config = configparser.get_config(
        CONFIG_SCHEMA, config_dir="tests/fixtures", file_name="disabled.yml"
    )
    settings = config.sonarr[0].renamarr
    settings.enabled = True
    settings.schedule.enabled = settings.analyze_files = settings.rename_folders = False
    mocker.patch("main.load_dotenv")
    mocker.patch("main.HealthReporter")
    mocker.patch("main.configparser.get_config", return_value=config)
    mocker.patch("main.WorkflowMetrics", return_value=instruments)
    mocker.patch("main.perf_counter", side_effect=[1, 4.5])
    adapter = mocker.Mock(spec=ArrAdapter)
    create = mocker.patch("main.create_arr_adapter", return_value=adapter)
    adapter.list_media_items.return_value = []
    if failure == "setup":
        create.side_effect = ValueError()
    elif failure == "discovery":
        adapter.list_media_items.side_effect = ArrOperationError("Unavailable")
    elif failure == "interrupted":
        adapter.list_media_items.side_effect = SystemExit(143)
    elif failure == "cleanup":
        adapter.list_media_items.return_value = [MediaItem(1, "A", "/media/A")]
        adapter.get_file_rename_candidate.return_value = None
        adapter.close.side_effect = ValueError()

    with (
        pytest.raises(SystemExit, match="143")
        if failure == "interrupted"
        else nullcontext()
    ):
        Main().start()

    scan = {
        "renamarr.service": "sonarr",
        "renamarr.instance": "sonarr",
        "renamarr.dry_run": False,
    }
    failed = {**scan, "renamarr.outcome": "failed"}
    instruments.scans.add.assert_called_once_with(1, failed)
    instruments.scan_duration.record.assert_called_once_with(3.5, failed)
    phases = [
        entry.args[1] for entry in instruments.phase_duration.record.call_args_list
    ]
    if failure == "cleanup":
        instruments.discovered.add.assert_called_once_with(1, scan)
        assert len(phases) == 4
    else:
        instruments.discovered.add.assert_not_called()
        instruments.renamed_items.add.assert_not_called()
        assert phases == (
            []
            if failure == "setup"
            else [
                {**scan, "renamarr.phase": "analysis", "renamarr.outcome": "skipped"},
                {**failed, "renamarr.phase": "discovery"},
            ]
        )


@pytest.mark.parametrize("dry_run", [True, False])
def test_mixed_renames_count_proposals_and_verified_files_separately(
    dry_run: bool, instruments: Mock, mocker: MockerFixture
) -> None:
    first, second = MediaItem(1, "A", "/media/A"), MediaItem(2, "B", "/media/B")
    files = tuple(FileRenamePreview(index) for index in (1, 1, 2))
    candidate = FileRenameCandidate(first, files, first.title)
    pending = FileRenameCandidate(second, (FileRenamePreview(3),), second.title)
    adapter = mocker.Mock(spec=ArrAdapter)
    adapter.list_media_items.return_value = [first, second]
    adapter.get_file_rename_candidate.side_effect = (
        [candidate, ArrOperationError("preview failed")]
        if dry_run
        else [candidate, pending, None, pending]
    )
    adapter.build_file_rename_batches.return_value = [
        FileRenameBatch((1, 2), (1, 2, 3), "batch")
    ]
    adapter.start_file_rename.return_value = 10
    adapter.get_command_status.return_value = CommandStatus(True, True)
    metrics = ScanMetrics(instruments, "sonarr", "example", dry_run)

    Renamarr("example", adapter, dry_run=dry_run, metrics=metrics).scan()

    identity = {"renamarr.service": "sonarr", "renamarr.instance": "example"}
    scan = {**identity, "renamarr.dry_run": dry_run}
    file_phase = {**scan, "renamarr.phase": "file_renames"}
    failed = {**file_phase, "renamarr.outcome": "failed"}
    skipped = {
        **scan,
        "renamarr.phase": "folder_renames",
        "renamarr.outcome": "skipped",
    }
    instruments.phase_duration.record.assert_any_call(mocker.ANY, failed)
    expected = [call(1, failed), call(2, skipped)]
    if dry_run:
        instruments.planned_files.add.assert_called_once_with(3, identity)
        instruments.verified_files.add.assert_not_called()
    else:
        expected.insert(0, call(1, {**file_phase, "renamarr.outcome": "success"}))
        instruments.planned_files.add.assert_not_called()
        instruments.verified_files.add.assert_called_once_with(2, identity)
    assert instruments.renamed_items.add.call_args_list == expected


@pytest.mark.parametrize(
    ("scenario", "attempts", "reason"),
    [
        ("success", 2, None),
        ("unsuccessful", 2, "unsuccessful"),
        ("lookup_failed", 2, "lookup_failed"),
        ("timeout_before_sleep", 1, "timeout"),
        ("timeout_after_sleep", 1, "timeout"),
        ("submission_failed", 0, None),
        ("interrupted", 0, None),
    ],
)
def test_poll_metrics_without_wait_spans(
    scenario: str,
    attempts: int,
    reason: str | None,
    instruments: Mock,
    mocker: MockerFixture,
) -> None:
    adapter = mocker.Mock(spec=ArrAdapter)
    adapter.list_media_items.return_value = []
    adapter.is_media_analysis_enabled.return_value = True
    adapter.start_media_analysis.return_value = 1
    clock = mocker.patch("renamarr.renamarr.time")
    clock.monotonic.side_effect = [
        0,
        120 if scenario == "timeout_before_sleep" else 1,
        121 if scenario == "timeout_after_sleep" else 4,
    ]
    if scenario == "submission_failed":
        adapter.start_media_analysis.side_effect = ArrOperationError("not started")
    elif scenario == "interrupted":
        clock.sleep.side_effect = SystemExit(143)
    adapter.get_command_status.side_effect = [
        CommandStatus(False, False),
        ArrOperationError("lookup failed")
        if scenario == "lookup_failed"
        else CommandStatus(True, scenario == "success"),
    ]
    job = Renamarr(
        "example",
        adapter,
        analyze_files=True,
        metrics=ScanMetrics(instruments, "radarr", "example", False),
        disabled_instrumentations=frozenset({"renamarr_polling"}),
    )
    with (
        pytest.raises(SystemExit, match="143")
        if scenario == "interrupted"
        else nullcontext()
    ):
        job.scan()

    if not attempts:
        instruments.wait_duration.record.assert_not_called()
        instruments.polls.add.assert_not_called()
        return
    attributes = {
        "renamarr.service": "radarr",
        "renamarr.instance": "example",
        "renamarr.command": "analysis",
        "renamarr.outcome": "failed" if reason else "success",
    }
    if reason:
        attributes["renamarr.failure_reason"] = reason
    instruments.wait_duration.record.assert_called_once_with(mocker.ANY, attributes)
    instruments.polls.add.assert_called_once_with(attempts, attributes)


@pytest.mark.parametrize("move_id", [None, 12])
def test_count_only_folder_commands_with_a_wait(
    move_id: int | None, instruments: Mock, mocker: MockerFixture
) -> None:
    adapter = mocker.Mock(spec=ArrAdapter)
    adapter.list_media_items.return_value = [MediaItem(1, "A", "/media/A")]
    adapter.get_file_rename_candidate.return_value = None
    adapter.list_root_folders.return_value = ["/media"]
    adapter.get_expected_folder_name.return_value = "B"
    adapter.move_folder.return_value = move_id
    adapter.start_folder_rescan.return_value = 13
    adapter.get_command_status.return_value = CommandStatus(True, True)
    metrics = ScanMetrics(instruments, "sonarr", "example", False)

    Renamarr("example", adapter, rename_folders=True, metrics=metrics).scan()

    commands = ["folder_move", "folder_rescan"] if move_id else ["folder_rescan"]
    assert [
        entry.args[1]["renamarr.command"]
        for entry in instruments.polls.add.call_args_list
    ] == commands
