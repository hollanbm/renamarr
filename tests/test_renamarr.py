from collections.abc import Sequence
from unittest.mock import MagicMock, call

import pytest
from pytest_mock import MockerFixture
from structlog.typing import EventDict

from renamarr.exceptions import ArrOperationError
from renamarr.models.command import CommandPollingSettings, CommandStatus
from renamarr.models.media import (
    FileRenameBatch,
    FileRenameCandidate,
    FileRenamePreview,
    FolderRenameBatch,
    MediaItem,
)
from renamarr.models.scan import ScanFailure, ScanPhase, ScanResult, WorkSummary
from renamarr.protocols import ArrAdapter
from renamarr.renamarr import Renamarr


def configured_adapter(mocker: MockerFixture, items: list[MediaItem]) -> MagicMock:
    adapter = mocker.MagicMock(spec=ArrAdapter)
    adapter.list_media_items.return_value = items
    adapter.is_media_analysis_enabled.return_value = True
    adapter.start_media_analysis.return_value = 10
    adapter.get_command_status.return_value = CommandStatus(True, True)

    def preview(item: MediaItem) -> FileRenameCandidate | None:
        if any(
            item.id in call.args[0].item_ids
            for call in adapter.start_file_rename.call_args_list
        ):
            return None
        return FileRenameCandidate(item, (FileRenamePreview(item.id * 10),), item.title)

    adapter.get_file_rename_candidate.side_effect = preview

    def build_file_rename_batches(
        candidates: Sequence[FileRenameCandidate],
    ) -> list[FileRenameBatch]:
        return [
            FileRenameBatch(
                item_ids=tuple(candidate.item.id for candidate in candidates),
                file_ids=tuple(
                    file_id
                    for candidate in candidates
                    for file_id in candidate.file_ids
                ),
                description=", ".join(
                    candidate.description for candidate in candidates
                ),
            )
        ]

    adapter.build_file_rename_batches.side_effect = build_file_rename_batches
    adapter.start_file_rename.return_value = 20
    adapter.list_root_folders.return_value = ["/root", "/root/nested", "/root-other"]
    adapter.get_expected_folder_name.side_effect = lambda item: (
        f"new-{item.title.lower()}"
    )
    adapter.move_folder.return_value = None
    adapter.start_folder_rescan.side_effect = [30, 31]
    return adapter


def without_file_renames(adapter: MagicMock) -> None:
    adapter.get_file_rename_candidate.return_value = None
    adapter.get_file_rename_candidate.side_effect = None


def test_dry_run_previews_each_file_and_enabled_folder_without_commands(
    events: list[EventDict], mocker: MockerFixture
) -> None:
    item = MediaItem(1, "Example", "/root/nested/old")
    adapter = configured_adapter(mocker, [item])
    files = (
        FileRenamePreview(10, "/root/old.mkv", "/root/new.mkv"),
        FileRenamePreview(11, new_path=r"C:\private\second.mkv"),
        FileRenamePreview(12),
    )
    adapter.get_file_rename_candidate.side_effect = [
        FileRenameCandidate(item, files, item.title)
    ]

    result = Renamarr(
        "test", adapter, analyze_files=True, rename_folders=True, dry_run=True
    ).scan()

    assert result.successful and result.dry_run
    assert result.analysis == WorkSummary(skipped=1)
    assert result.file_renames == WorkSummary(planned=3)
    assert result.folder_renames == WorkSummary(planned=1)
    assert adapter.method_calls == [
        call.list_media_items(),
        call.get_file_rename_candidate(item),
        call.list_root_folders(),
        call.get_expected_folder_name(item),
    ]
    info = [event for event in events if event["log_level"] == "info"]
    assert "/root" not in str(info) and "private" not in str(info)
    assert info[0]["event"] == "Dry run enabled. No files or folders will be changed."
    assert [
        (event["item"], event["file_id"], event["from_name"], event["to_name"])
        for event in info
        if event["event"] == "Would rename file"
    ] == [
        ("Example", 10, "old.mkv", "new.mkv"),
        ("Example", 11, "unknown", "second.mkv"),
        ("Example", 12, "unknown", "unknown"),
    ]
    folder = info[-2]
    assert folder["event"] == "Would rename folder"
    assert (folder["from_name"], folder["to_name"]) == ("old", "new-example")
    assert [
        event["new_path"]
        for event in events
        if event["log_level"] == "debug" and "new_path" in event
    ] == ["/root/new.mkv", r"C:\private\second.mkv", None, "/root/nested/new-example"]
    assert info[-1]["event"] == "Dry run complete"
    assert info[-1]["dry_run"] is True
    assert info[-1]["file_renames_planned"] == 3
    assert info[-1]["folder_renames_planned"] == 1
    assert info[-1]["file_renames_success"] == info[-1]["folder_renames_success"] == 0


def test_dry_run_keeps_partial_file_plans_and_skips_folders_on_preview_failure(
    events: list[EventDict], mocker: MockerFixture
) -> None:
    items = [MediaItem(1, "A", "/root/A"), MediaItem(2, "B", "/root/B")]
    adapter = configured_adapter(mocker, items)
    adapter.get_file_rename_candidate.side_effect = [
        ArrOperationError("preview failed"),
        FileRenameCandidate(items[1], (FileRenamePreview(20),), "B"),
    ]

    result = Renamarr("test", adapter, dry_run=True, rename_folders=True).scan()

    assert not result.successful
    assert result.file_renames == WorkSummary(planned=1, failed=1)
    assert result.folder_renames == WorkSummary(skipped=2)
    adapter.list_root_folders.assert_not_called()
    adapter.start_file_rename.assert_not_called()
    assert events[-1]["log_level"] == "error"
    assert events[-1]["failure_count"] == 1


def test_scan_runs_shared_workflow_in_title_order(
    events: list[EventDict],
    mocker: MockerFixture,
) -> None:
    item_b = MediaItem(1, "B", "/root/nested/old-b")
    item_a = MediaItem(2, "A", "/root/old-a")
    adapter = configured_adapter(mocker, [item_b, item_a])
    candidate_a = FileRenameCandidate(item_a, (FileRenamePreview(20),), "A")
    candidate_b = FileRenameCandidate(item_b, (FileRenamePreview(10),), "B")
    file_batch = FileRenameBatch((2, 1), (20, 10), "A, B")
    folder_batch_a = FolderRenameBatch("/root", (item_a,))
    folder_batch_b = FolderRenameBatch("/root/nested", (item_b,))

    result = Renamarr(
        "test",
        adapter,
        analyze_files=True,
        rename_folders=True,
    ).scan()

    assert result == ScanResult(
        items_found=2,
        analysis=WorkSummary(success=2),
        file_renames=WorkSummary(success=2),
        folder_renames=WorkSummary(success=2),
        failures=(),
    )
    assert result.successful
    assert adapter.method_calls == [
        call.is_media_analysis_enabled(),
        call.start_media_analysis(),
        call.get_command_status(10),
        call.list_media_items(),
        call.get_file_rename_candidate(item_a),
        call.get_file_rename_candidate(item_b),
        call.build_file_rename_batches([candidate_a, candidate_b]),
        call.start_file_rename(file_batch),
        call.get_command_status(20),
        call.get_file_rename_candidate(item_a),
        call.get_file_rename_candidate(item_b),
        call.list_root_folders(),
        call.get_expected_folder_name(item_a),
        call.get_expected_folder_name(item_b),
        call.move_folder(folder_batch_a),
        call.start_folder_rescan(folder_batch_a),
        call.get_command_status(30),
        call.move_folder(folder_batch_b),
        call.start_folder_rescan(folder_batch_b),
        call.get_command_status(31),
    ]
    [batch] = [event for event in events if event["event"] == "Renaming files"]
    assert batch["batch"] == "A, B"
    assert batch["file_count"] == 2
    assert [
        event["titles"] for event in events if event["event"] == "Renaming folders"
    ] == [("A",), ("B",)]
    assert events[-2]["event"] == "Media analysis results"
    assert events[-2]["analysis_failed"] == result.analysis.failed
    assert events[-1]["event"] == "Finished Renamarr successfully"
    assert events[-1]["file_renames_success"] == result.file_renames.success
    assert events[-1]["folder_renames_skipped"] == result.folder_renames.skipped


def test_scan_skips_disabled_analysis_and_folder_renames(
    events: list[EventDict], mocker: MockerFixture
) -> None:
    item = MediaItem(1, "Item", "/root/Item")
    adapter = configured_adapter(mocker, [item])
    without_file_renames(adapter)

    result = Renamarr("test", adapter).scan()

    assert result.analysis == WorkSummary(skipped=1)
    assert result.file_renames == WorkSummary(skipped=1)
    assert result.folder_renames == WorkSummary(skipped=1)
    assert result.successful
    adapter.is_media_analysis_enabled.assert_not_called()
    adapter.list_root_folders.assert_not_called()
    assert events[-1]["event"] == "Finished Renamarr successfully"
    assert events[-1]["file_renames_success"] == result.file_renames.success
    assert events[-1]["folder_renames_skipped"] == result.folder_renames.skipped


def test_scan_skips_analysis_disabled_by_service(mocker: MockerFixture) -> None:
    items = [
        MediaItem(2, "Item B", "/root/Item B"),
        MediaItem(1, "Item A", "/root/Item A"),
    ]
    adapter = configured_adapter(mocker, items)
    adapter.is_media_analysis_enabled.return_value = False
    without_file_renames(adapter)

    result = Renamarr("test", adapter, analyze_files=True).scan()

    assert result.analysis == WorkSummary(skipped=2)
    assert result.successful
    adapter.start_media_analysis.assert_not_called()


@pytest.mark.parametrize(
    ("library", "message"),
    [
        pytest.param(
            ArrOperationError("discovery failed"), "discovery failed", id="error"
        ),
        pytest.param([], "Media library is empty", id="empty"),
    ],
)
def test_scan_ends_after_library_discovery_failure(
    library: list[MediaItem] | ArrOperationError,
    message: str,
    events: list[EventDict],
    mocker: MockerFixture,
) -> None:
    adapter = configured_adapter(mocker, [])
    if isinstance(library, ArrOperationError):
        adapter.list_media_items.side_effect = library
    else:
        adapter.list_media_items.return_value = library

    result = Renamarr("test", adapter).scan()

    assert result.items_found == 0
    assert result.failures == (ScanFailure(ScanPhase.DISCOVERY, (), message),)
    assert not result.successful
    adapter.get_file_rename_candidate.assert_not_called()
    adapter.list_root_folders.assert_not_called()
    errors = [event for event in events if event["log_level"] == "error"]
    assert [error["event"] for error in errors] == [
        "Arr operation failed",
        "Finished Renamarr with failures",
    ]
    assert errors[0]["error"] == message
    assert errors[-1]["failure_count"] == 1


@pytest.mark.parametrize(
    ("operation", "analyze_files", "rename_folders", "skip_file_renames"),
    [
        pytest.param("is_media_analysis_enabled", True, False, False, id="analysis"),
        pytest.param("list_media_items", False, False, False, id="discovery"),
        pytest.param(
            "get_file_rename_candidate", False, False, False, id="file-preview"
        ),
        pytest.param(
            "build_file_rename_batches", False, False, False, id="file-planning"
        ),
        pytest.param("start_file_rename", False, False, False, id="file-execution"),
        pytest.param("list_root_folders", False, True, True, id="folder-roots"),
        pytest.param(
            "get_expected_folder_name", False, True, True, id="folder-planning"
        ),
        pytest.param("move_folder", False, True, True, id="folder-execution"),
    ],
)
def test_scan_propagates_unexpected_adapter_errors(
    operation: str,
    analyze_files: bool,
    rename_folders: bool,
    skip_file_renames: bool,
    mocker: MockerFixture,
) -> None:
    item = MediaItem(1, "Item", "/root/old-item")
    adapter = configured_adapter(mocker, [item])
    if skip_file_renames:
        without_file_renames(adapter)
    getattr(adapter, operation).side_effect = RuntimeError("programming error")

    with pytest.raises(RuntimeError, match="programming error"):
        Renamarr(
            "test",
            adapter,
            analyze_files=analyze_files,
            rename_folders=rename_folders,
        ).scan()


def test_analysis_failure_is_recorded_and_file_renames_continue(
    events: list[EventDict],
    mocker: MockerFixture,
) -> None:
    items = [
        MediaItem(2, "Item B", "/root/Item B"),
        MediaItem(1, "Item A", "/root/Item A"),
    ]
    adapter = configured_adapter(mocker, items)
    adapter.is_media_analysis_enabled.side_effect = ArrOperationError("analysis failed")

    result = Renamarr("test", adapter, analyze_files=True).scan()

    assert result.items_found == 2
    assert result.analysis == WorkSummary(failed=2)
    assert result.file_renames == WorkSummary(success=2)
    adapter.start_file_rename.assert_called_once_with(
        FileRenameBatch((1, 2), (10, 20), "Item A, Item B")
    )
    assert result.failures == (
        ScanFailure(ScanPhase.ANALYSIS, (1, 2), "analysis failed"),
    )
    assert not result.successful
    assert events[-2]["event"] == "Media analysis results"
    assert events[-2]["analysis_failed"] == result.analysis.failed
    errors = [event for event in events if event["log_level"] == "error"]
    assert [error["event"] for error in errors] == [
        "Arr operation failed",
        "Finished Renamarr with failures",
    ]
    assert errors[0]["error"] == "analysis failed"
    assert errors[-1]["failure_count"] == 1


@pytest.mark.parametrize("discovery_error", [False, True], ids=["empty", "error"])
def test_discovery_failure_preserves_prior_analysis_failure(
    mocker: MockerFixture, discovery_error: bool
) -> None:
    adapter = configured_adapter(mocker, [])
    adapter.start_media_analysis.side_effect = ArrOperationError("analysis failed")
    if discovery_error:
        adapter.list_media_items.side_effect = ArrOperationError("discovery failed")

    result = Renamarr("test", adapter, analyze_files=True).scan()

    assert result.failures == (
        ScanFailure(ScanPhase.ANALYSIS, (), "analysis failed"),
        ScanFailure(
            ScanPhase.DISCOVERY,
            (),
            "discovery failed" if discovery_error else "Media library is empty",
        ),
    )


def test_completed_unsuccessful_analysis_command_is_recorded(
    mocker: MockerFixture,
) -> None:
    item = MediaItem(1, "Item", "/root/Item")
    adapter = configured_adapter(mocker, [item])
    adapter.get_command_status.return_value = CommandStatus(True, False)
    without_file_renames(adapter)

    result = Renamarr("test", adapter, analyze_files=True).scan()

    assert result.analysis == WorkSummary(failed=1)
    assert result.failures[0] == ScanFailure(
        ScanPhase.ANALYSIS,
        (1,),
        "Media analysis command 10 completed unsuccessfully",
    )


def test_command_polling_checks_immediately_then_sleeps(
    mocker: MockerFixture,
) -> None:
    item = MediaItem(1, "Item", "/root/Item")
    adapter = configured_adapter(mocker, [item])
    adapter.get_command_status.side_effect = [
        CommandStatus(False, False),
        CommandStatus(True, True),
    ]
    without_file_renames(adapter)
    mocker.patch("renamarr.renamarr.time.monotonic", return_value=1000.0)
    polling = mocker.Mock()
    polling.attach_mock(adapter.get_command_status, "check")
    polling.attach_mock(mocker.patch("renamarr.renamarr.time.sleep"), "sleep")

    result = Renamarr(
        "test",
        adapter,
        analyze_files=True,
        command_polling=CommandPollingSettings(10, 1),
    ).scan()

    assert result.analysis == WorkSummary(success=1)
    assert polling.mock_calls == [call.check(10), call.sleep(1), call.check(10)]


def test_command_polling_times_out_before_sleep(mocker: MockerFixture) -> None:
    item = MediaItem(1, "Item", "/root/Item")
    adapter = configured_adapter(mocker, [item])
    adapter.get_command_status.return_value = CommandStatus(False, False)
    without_file_renames(adapter)
    mocker.patch("renamarr.renamarr.time.monotonic", side_effect=[1000.0, 1010.0])
    sleep = mocker.patch("renamarr.renamarr.time.sleep")

    result = Renamarr(
        "test",
        adapter,
        analyze_files=True,
        command_polling=CommandPollingSettings(10, 9),
    ).scan()

    assert result.analysis == WorkSummary(failed=1)
    assert result.failures == (
        ScanFailure(
            ScanPhase.ANALYSIS,
            (1,),
            "Timed out waiting for media analysis command 10 after 10 seconds",
        ),
    )
    assert adapter.get_command_status.call_args_list == [call(10)]
    sleep.assert_not_called()


def test_command_polling_caps_sleep_at_remaining_timeout(
    mocker: MockerFixture,
) -> None:
    item = MediaItem(1, "Item", "/root/Item")
    adapter = configured_adapter(mocker, [item])
    adapter.get_command_status.side_effect = [
        CommandStatus(False, False),
        CommandStatus(False, False),
        CommandStatus(False, False),
    ]
    without_file_renames(adapter)
    mocker.patch(
        "renamarr.renamarr.time.monotonic",
        side_effect=[1000.0, 1000.0, 1009.0, 1009.0, 1010.0, 1010.0],
    )
    sleep = mocker.patch("renamarr.renamarr.time.sleep")

    result = Renamarr(
        "test",
        adapter,
        analyze_files=True,
        command_polling=CommandPollingSettings(10, 9),
    ).scan()

    assert result.analysis == WorkSummary(failed=1)
    assert adapter.get_command_status.call_args_list == [call(10), call(10), call(10)]
    assert sleep.call_args_list == [call(9), call(1)]


def test_command_polling_accepts_completion_on_final_deadline_check(
    mocker: MockerFixture,
) -> None:
    item = MediaItem(1, "Item", "/root/Item")
    adapter = configured_adapter(mocker, [item])
    adapter.get_command_status.side_effect = [
        CommandStatus(False, False),
        CommandStatus(True, True),
    ]
    without_file_renames(adapter)
    current_time = 1000

    def monotonic() -> int:
        return current_time

    def advance_time(seconds: int) -> None:
        nonlocal current_time
        current_time += seconds

    mocker.patch("renamarr.renamarr.time.monotonic", side_effect=monotonic)
    sleep = mocker.patch("renamarr.renamarr.time.sleep", side_effect=advance_time)

    result = Renamarr(
        "test",
        adapter,
        analyze_files=True,
        command_polling=CommandPollingSettings(10, 10),
    ).scan()

    assert result.analysis == WorkSummary(success=1)
    assert adapter.get_command_status.call_args_list == [call(10), call(10)]
    sleep.assert_called_once_with(10)


def test_command_polling_rejects_check_after_deadline(
    mocker: MockerFixture,
) -> None:
    item = MediaItem(1, "Item", "/root/Item")
    adapter = configured_adapter(mocker, [item])
    adapter.get_command_status.return_value = CommandStatus(False, False)
    without_file_renames(adapter)
    mocker.patch(
        "renamarr.renamarr.time.monotonic", side_effect=[1000.0, 1000.0, 1010.1]
    )
    sleep = mocker.patch("renamarr.renamarr.time.sleep")

    result = Renamarr(
        "test",
        adapter,
        analyze_files=True,
        command_polling=CommandPollingSettings(10, 10),
    ).scan()

    assert result.analysis == WorkSummary(failed=1)
    assert result.failures == (
        ScanFailure(
            ScanPhase.ANALYSIS,
            (1,),
            "Timed out waiting for media analysis command 10 after 10 seconds",
        ),
    )
    assert adapter.get_command_status.call_args_list == [call(10)]
    sleep.assert_called_once_with(10)


def test_command_status_check_error_is_recorded(mocker: MockerFixture) -> None:
    item = MediaItem(1, "Item", "/root/Item")
    adapter = configured_adapter(mocker, [item])
    adapter.get_command_status.side_effect = ArrOperationError("status check failed")
    without_file_renames(adapter)

    result = Renamarr("test", adapter, analyze_files=True).scan()

    assert result.analysis == WorkSummary(failed=1)
    assert result.failures[0].message == "status check failed"


def test_file_preview_failures_and_noops_do_not_block_other_items(
    events: list[EventDict], mocker: MockerFixture
) -> None:
    failed = MediaItem(1, "A", "/root/A")
    skipped = MediaItem(2, "B", "/root/B")
    renamed = MediaItem(3, "C", "/root/C")
    adapter = configured_adapter(mocker, [renamed, skipped, failed])

    def preview(item: MediaItem) -> FileRenameCandidate | None:
        if item == failed:
            raise ArrOperationError("preview failed")
        if item == skipped:
            return None
        if adapter.start_file_rename.called:
            return None
        return FileRenameCandidate(item, (FileRenamePreview(30),), item.title)

    adapter.get_file_rename_candidate.side_effect = preview

    result = Renamarr("test", adapter).scan()

    assert result.file_renames == WorkSummary(success=1, failed=1, skipped=1)
    assert result.failures == (
        ScanFailure(ScanPhase.FILE_RENAMES, (1,), "preview failed"),
    )
    adapter.start_file_rename.assert_called_once()
    errors = [event for event in events if event["log_level"] == "error"]
    assert [error["event"] for error in errors] == [
        "Arr operation failed",
        "Finished Renamarr with failures",
    ]
    assert errors[0]["error"] == "preview failed"
    assert errors[-1]["failure_count"] == 1


def test_file_batch_planning_failure_marks_all_candidates_failed(
    mocker: MockerFixture,
) -> None:
    items = [MediaItem(1, "A", "/root/A"), MediaItem(2, "B", "/root/B")]
    adapter = configured_adapter(mocker, items)
    adapter.build_file_rename_batches.side_effect = ArrOperationError("batch failed")

    result = Renamarr("test", adapter).scan()

    assert result.file_renames == WorkSummary(failed=2)
    assert result.failures == (
        ScanFailure(ScanPhase.FILE_RENAMES, (1, 2), "batch failed"),
    )
    adapter.start_file_rename.assert_not_called()


@pytest.mark.parametrize(
    ("verification_error", "file_ids", "expected_message"),
    [
        pytest.param(False, (11,), "ID [11] still needs renaming", id="single-file"),
        pytest.param(
            False, (11, 12), "IDs [11, 12] still need renaming", id="multiple-files"
        ),
        pytest.param(True, (11,), "", id="verification-error"),
    ],
)
def test_completed_file_batch_verifies_each_item_and_preserves_partial_success(
    verification_error: bool,
    file_ids: tuple[int, ...],
    expected_message: str,
    events: list[EventDict],
    mocker: MockerFixture,
) -> None:
    item_a = MediaItem(1, "A", "/root/A")
    item_b = MediaItem(2, "B", "/root/B")
    candidate_a = FileRenameCandidate(
        item_a,
        (
            FileRenamePreview(10),
            FileRenamePreview(11),
            FileRenamePreview(12),
        ),
        "A",
    )
    candidate_b = FileRenameCandidate(
        item_b,
        (
            FileRenamePreview(20),
            FileRenamePreview(21),
        ),
        "B",
    )
    remaining = FileRenameCandidate(
        item_a, tuple(FileRenamePreview(i) for i in file_ids), "A"
    )
    adapter = configured_adapter(mocker, [item_a, item_b])
    adapter.get_file_rename_candidate.side_effect = [
        candidate_a,
        candidate_b,
        ArrOperationError("verification failed") if verification_error else remaining,
        None,
    ]

    result = Renamarr("test", adapter).scan()

    assert result.file_renames == WorkSummary(success=1, failed=1)
    assert not result.successful
    assert result.failures == (
        ScanFailure(
            ScanPhase.FILE_RENAMES,
            (1,),
            "verification failed"
            if verification_error
            else f"File rename incomplete for A: file {expected_message} "
            "after command 20; check the Arr service logs for filename collisions "
            "or file access errors",
        ),
    )
    adapter.start_file_rename.assert_called_once_with(
        FileRenameBatch((1, 2), (10, 11, 12, 20, 21), "A, B")
    )
    assert [
        event["item"]
        for event in events
        if event["event"] == "File rename completed successfully"
    ] == ["B"]


def test_scan_retries_only_pending_files_then_skips_completed_item(
    mocker: MockerFixture,
) -> None:
    item = MediaItem(1, "Movie", "/root/Movie")
    adapter = configured_adapter(mocker, [item])
    pending = {10, 11, 12}

    def preview(item: MediaItem) -> FileRenameCandidate | None:
        if not pending:
            return None
        return FileRenameCandidate(
            item, tuple(FileRenamePreview(i) for i in sorted(pending)), item.title
        )

    def rename(batch: FileRenameBatch) -> int:
        pending.difference_update(batch.file_ids)
        if len(batch.file_ids) > 1:
            pending.add(11)
        return 20

    adapter.get_file_rename_candidate.side_effect = preview
    adapter.start_file_rename.side_effect = rename
    renamarr = Renamarr("test", adapter)

    first = renamarr.scan()
    assert first.file_renames == WorkSummary(failed=1)
    assert first.failures[0].item_ids == (1,)
    assert "file ID [11] still needs renaming" in first.failures[0].message

    retry = renamarr.scan()
    assert retry.successful
    assert retry.file_renames == WorkSummary(success=1)

    final = renamarr.scan()
    assert final.successful
    assert final.file_renames == WorkSummary(skipped=1)
    assert adapter.start_file_rename.call_args_list == [
        call(FileRenameBatch((1,), (10, 11, 12), "Movie")),
        call(FileRenameBatch((1,), (11,), "Movie")),
    ]


@pytest.mark.parametrize(
    "batches",
    [
        pytest.param([FileRenameBatch((1,), (10,), "missing item")], id="missing-item"),
        pytest.param(
            [FileRenameBatch((1, 1, 2), (10, 10, 20), "duplicate item")],
            id="duplicate-item",
        ),
        pytest.param(
            [FileRenameBatch((1, 2, 3), (10, 20, 30), "extra item")],
            id="extra-item",
        ),
    ],
)
def test_invalid_file_batches_fail_before_starting_commands(
    batches: list[FileRenameBatch],
    mocker: MockerFixture,
) -> None:
    items = [MediaItem(1, "A", "/root/A"), MediaItem(2, "B", "/root/B")]
    adapter = configured_adapter(mocker, items)
    adapter.build_file_rename_batches.return_value = batches
    adapter.build_file_rename_batches.side_effect = None

    with pytest.raises(
        ValueError,
        match="^File rename batches must contain every candidate exactly once$",
    ):
        Renamarr("test", adapter).scan()

    adapter.start_file_rename.assert_not_called()
    adapter.get_command_status.assert_not_called()


def test_file_batch_failure_allows_later_file_batches_but_skips_folders(
    mocker: MockerFixture,
) -> None:
    item_a = MediaItem(1, "A", "/root/old-a")
    item_b = MediaItem(2, "B", "/root/old-b")
    adapter = configured_adapter(mocker, [item_a, item_b])
    file_batch_a = FileRenameBatch((1,), (10,), "A")
    file_batch_b = FileRenameBatch((2,), (20,), "B")
    adapter.build_file_rename_batches.side_effect = None
    adapter.build_file_rename_batches.return_value = [file_batch_a, file_batch_b]
    adapter.start_file_rename.side_effect = [
        ArrOperationError("rename failed"),
        21,
    ]
    adapter.start_folder_rescan.side_effect = [30]

    result = Renamarr("test", adapter, rename_folders=True).scan()

    assert result.file_renames == WorkSummary(success=1, failed=1)
    assert result.folder_renames == WorkSummary(skipped=2)
    assert result.failures == (
        ScanFailure(ScanPhase.FILE_RENAMES, (1,), "rename failed"),
    )
    assert adapter.start_file_rename.call_args_list == [
        call(file_batch_a),
        call(file_batch_b),
    ]
    adapter.list_root_folders.assert_not_called()
    adapter.move_folder.assert_not_called()
    adapter.start_folder_rescan.assert_not_called()
    assert adapter.get_command_status.call_args_list == [call(21)]


def test_root_folder_listing_failure_marks_every_item_failed(
    mocker: MockerFixture,
) -> None:
    items = [MediaItem(1, "A", "/root/A"), MediaItem(2, "B", "/root/B")]
    adapter = configured_adapter(mocker, items)
    without_file_renames(adapter)
    adapter.list_root_folders.side_effect = ArrOperationError("roots failed")

    result = Renamarr("test", adapter, rename_folders=True).scan()

    assert result.folder_renames == WorkSummary(failed=2)
    assert result.failures == (
        ScanFailure(ScanPhase.FOLDER_RENAMES, (1, 2), "roots failed"),
    )


def test_folder_planning_isolated_failures_and_noops_continue(
    mocker: MockerFixture,
) -> None:
    unmatched = MediaItem(1, "A", "/missing/A")
    lookup_failed = MediaItem(2, "B", "/root/B")
    correct = MediaItem(3, "C", "/root/C (2026)")
    renamed_a = MediaItem(4, "D", "/root/old-d")
    renamed_b = MediaItem(5, "E", "/root/old-e")
    items = [renamed_b, correct, unmatched, renamed_a, lookup_failed]
    adapter = configured_adapter(mocker, items)
    without_file_renames(adapter)
    adapter.list_root_folders.return_value = ["/root"]

    def expected_folder(item: MediaItem) -> str:
        if item == lookup_failed:
            raise ArrOperationError("folder lookup failed")
        if item == correct:
            return "C (2026)"
        return f"new-{item.title.lower()}"

    adapter.get_expected_folder_name.side_effect = expected_folder
    adapter.start_folder_rescan.side_effect = None
    adapter.start_folder_rescan.return_value = 30

    result = Renamarr("test", adapter, rename_folders=True).scan()

    assert result.folder_renames == WorkSummary(success=2, failed=2, skipped=1)
    assert result.failures == (
        ScanFailure(
            ScanPhase.FOLDER_RENAMES,
            (1,),
            "No root folder matches media item 1",
        ),
        ScanFailure(ScanPhase.FOLDER_RENAMES, (2,), "folder lookup failed"),
    )
    adapter.move_folder.assert_called_once_with(
        FolderRenameBatch("/root", (renamed_a, renamed_b))
    )


def test_failed_folder_operations_continue_across_roots(
    mocker: MockerFixture,
) -> None:
    move_failed = MediaItem(1, "A", "/one/old-a")
    rescan_start_failed = MediaItem(2, "B", "/two/old-b")
    rescan_command_failed = MediaItem(3, "NASA", "/three/old-nasa")
    adapter = configured_adapter(
        mocker, [rescan_command_failed, rescan_start_failed, move_failed]
    )
    without_file_renames(adapter)
    adapter.list_root_folders.return_value = ["/one", "/two", "/three"]
    adapter.get_expected_folder_name.side_effect = lambda item: f"new-{item.title}"

    def move_folder(batch: FolderRenameBatch) -> None:
        if batch.root_folder_path == "/one":
            raise ArrOperationError("move failed")

    def start_rescan(batch: FolderRenameBatch) -> int:
        if batch.root_folder_path == "/two":
            raise ArrOperationError("rescan start failed")
        return 33

    adapter.move_folder.side_effect = move_folder
    adapter.start_folder_rescan.side_effect = start_rescan
    adapter.get_command_status.return_value = CommandStatus(True, False)

    result = Renamarr("test", adapter, rename_folders=True).scan()

    assert result.folder_renames == WorkSummary(failed=3)
    batch_one = FolderRenameBatch("/one", (move_failed,))
    batch_two = FolderRenameBatch("/two", (rescan_start_failed,))
    batch_three = FolderRenameBatch("/three", (rescan_command_failed,))
    assert result.failures == (
        ScanFailure(ScanPhase.FOLDER_RENAMES, (1,), "move failed"),
        ScanFailure(ScanPhase.FOLDER_RENAMES, (2,), "rescan start failed"),
        ScanFailure(
            ScanPhase.FOLDER_RENAMES,
            (3,),
            "Folder rescan: NASA command 33 completed unsuccessfully",
        ),
    )
    assert adapter.move_folder.call_args_list == [
        call(batch_one),
        call(batch_two),
        call(batch_three),
    ]
    assert adapter.start_folder_rescan.call_args_list == [
        call(batch_two),
        call(batch_three),
    ]
    assert adapter.get_command_status.call_args_list == [call(33)]


def test_root_folder_matching_uses_components_and_deepest_match() -> None:
    nested_item = MediaItem(1, "Nested", "/data/media/tv/show")
    exact_item = MediaItem(2, "Exact", "/data/media/tv")
    overlapping_item = MediaItem(3, "Anime", "/data/media/tv-anime/show")
    roots = ["/data/media", "/data/media/tv", "/data/media/tv-anime"]

    assert Renamarr._find_root_folder(nested_item, roots) == "/data/media/tv"
    assert Renamarr._find_root_folder(exact_item, roots) == "/data/media/tv"
    assert Renamarr._find_root_folder(overlapping_item, roots) == "/data/media/tv-anime"
    assert Renamarr._find_root_folder(MediaItem(4, "None", "/other/x"), roots) is None


def test_queued_renames_and_moves_finish_before_dependent_requests(
    mocker: MockerFixture,
) -> None:
    item = MediaItem(1, "A", "/root/old-a")
    adapter = configured_adapter(mocker, [item])
    adapter.move_folder.return_value = 25
    adapter.get_command_status.side_effect = [
        CommandStatus(False, False),
        CommandStatus(False, False),
        CommandStatus(True, True),
        CommandStatus(False, False),
        CommandStatus(False, False),
        CommandStatus(True, True),
        CommandStatus(True, True),
    ]
    sleep = mocker.patch("renamarr.renamarr.time.sleep")

    result = Renamarr("test", adapter, rename_folders=True).scan()

    assert result.successful
    batch = FolderRenameBatch("/root", (item,))
    assert adapter.method_calls[4:] == [
        call.get_command_status(20),
        call.get_command_status(20),
        call.get_command_status(20),
        call.get_file_rename_candidate(item),
        call.list_root_folders(),
        call.get_expected_folder_name(item),
        call.move_folder(batch),
        call.get_command_status(25),
        call.get_command_status(25),
        call.get_command_status(25),
        call.start_folder_rescan(batch),
        call.get_command_status(30),
    ]
    assert sleep.call_count == 4


@pytest.mark.parametrize("phase", ["rename", "move"])
@pytest.mark.parametrize("failure", ["unsuccessful", "timeout", "status-error"])
def test_failed_command_blocks_dependent_folder_work(
    mocker: MockerFixture, phase: str, failure: str
) -> None:
    items = [MediaItem(1, "A", "/root/old-a"), MediaItem(2, "B", "/root/old-b")]
    adapter = configured_adapter(mocker, items)
    adapter.move_folder.return_value = 25
    command_id = 20 if phase == "rename" else 25

    def status(requested_id: int) -> CommandStatus:
        if requested_id != command_id:
            return CommandStatus(True, True)
        if failure == "status-error":
            raise ArrOperationError("status failed")
        return CommandStatus(failure == "unsuccessful", False)

    adapter.get_command_status.side_effect = status
    mocker.patch(
        "renamarr.renamarr.time.monotonic",
        side_effect=[0, 10] if phase == "rename" else [0, 0, 10],
    )

    result = Renamarr(
        "test",
        adapter,
        rename_folders=True,
        command_polling=CommandPollingSettings(10, 3),
    ).scan()

    assert not result.successful
    adapter.start_folder_rescan.assert_not_called()
    if phase == "rename":
        assert result.file_renames == WorkSummary(failed=2)
        assert result.folder_renames == WorkSummary(skipped=2)
        adapter.list_root_folders.assert_not_called()
        adapter.get_expected_folder_name.assert_not_called()
        adapter.move_folder.assert_not_called()
        assert result.failures[0].phase == ScanPhase.FILE_RENAMES
    else:
        assert result.file_renames == WorkSummary(success=2)
        assert result.folder_renames == WorkSummary(failed=2)
        assert result.failures[0].phase == ScanPhase.FOLDER_RENAMES
    assert result.failures[0].item_ids == (1, 2)


def test_failed_move_completion_allows_other_root_batches(
    mocker: MockerFixture,
) -> None:
    items = [MediaItem(1, "A", "/root/old-a"), MediaItem(2, "B", "/root-other/old-b")]
    adapter = configured_adapter(mocker, items)
    without_file_renames(adapter)
    adapter.move_folder.side_effect = [25, 26]
    adapter.get_command_status.side_effect = [
        CommandStatus(True, False),
        CommandStatus(True, True),
        CommandStatus(True, True),
    ]

    result = Renamarr("test", adapter, rename_folders=True).scan()

    assert result.folder_renames == WorkSummary(success=1, failed=1)
    assert result.failures == (
        ScanFailure(
            ScanPhase.FOLDER_RENAMES,
            (1,),
            "Folder move: A command 25 completed unsuccessfully",
        ),
    )
    adapter.start_folder_rescan.assert_called_once_with(
        FolderRenameBatch("/root-other", (items[1],))
    )
