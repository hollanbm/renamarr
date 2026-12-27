import os
from contextlib import nullcontext

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode, get_current_span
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
from renamarr.telemetry.configuration import Telemetry


@pytest.mark.parametrize(
    "scenario", ["success", "partial", "empty", "unexpected", "close"]
)
def test_instance_trace(
    scenario: str, mocker: MockerFixture, restore_default_logger: None
) -> None:
    provider = TracerProvider(shutdown_on_exit=False)
    sink = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(sink))
    config = configparser.get_config(
        CONFIG_SCHEMA, config_dir="tests/fixtures", file_name="disabled.yml"
    )
    instance = config.sonarr[0].renamarr
    instance.enabled = True
    instance.schedule.enabled = False
    instance.analyze_files = False
    instance.rename_folders = False
    instance.log_to_file = False
    mocker.patch("main.HealthReporter")
    mocker.patch("main.configparser.get_config", return_value=config)
    adapter = mocker.Mock(spec=ArrAdapter)
    mocker.patch("main.create_arr_adapter", return_value=adapter)
    adapter.list_media_items.return_value = [
        MediaItem(1, "Sample", "/media/sample"),
        MediaItem(2, "other", "/other"),
    ]
    adapter.get_file_rename_candidate.return_value = None
    if scenario == "partial":
        adapter.get_file_rename_candidate.side_effect = [
            None,
            ArrOperationError("lookup error"),
        ]
    elif scenario == "empty":
        adapter.list_media_items.return_value = []
    elif scenario == "unexpected":
        adapter.list_media_items.side_effect = ValueError("unexpected error")
    elif scenario == "close":
        adapter.close.side_effect = ValueError()
    mocker.patch.dict(
        os.environ,
        OTEL_EXPORTER_OTLP_ENDPOINT="http://collector.test",
        RENAMARR_TRACE_DETAIL="full",
    )
    app = Main()
    mocker.patch(
        "main.telemetry",
        return_value=nullcontext(Telemetry(provider.get_tracer("renamarr"))),
    )
    app.start()
    *descendants, root = sink.get_finished_spans()
    children = [span for span in descendants if span.parent == root.context]
    items = [span for span in descendants if span.name == "renamarr.item"]
    if scenario not in {"empty", "unexpected"}:
        assert len(items) == 2
        assert all(item.parent == children[2].context for item in items)
        assert [
            (s.attributes["renamarr.media.title"], s.attributes["renamarr.media.path"])
            for s in items
            if s.attributes
        ] == [("Sample", "/media/sample"), ("other", "/other")]
        assert (
            items[0].attributes and items[0].attributes["renamarr.outcome"] == "skipped"
        )
        if scenario == "partial":
            assert items[1].status.status_code == StatusCode.ERROR
            assert (
                items[1].attributes
                and items[1].attributes["exception.message"] == "lookup error"
            )
            assert (
                items[1].attributes
                and items[1].attributes["error.type"] == "ArrOperationError"
            )
    else:
        assert not items
    assert root.name == "renamarr.scan"
    assert root.parent is None and root.context
    assert root.attributes and root.attributes["renamarr.service"] == "sonarr"
    assert root.attributes["renamarr.instance"] == config.sonarr[0].name
    assert root.status.status_code == (
        StatusCode.UNSET if scenario == "success" else StatusCode.ERROR
    )
    assert not root.events
    assert not get_current_span().get_span_context().is_valid
    phases = ["renamarr.analysis", "renamarr.discovery"]
    if scenario not in {"empty", "unexpected"}:
        phases.extend(["renamarr.file_renames", "renamarr.folder_renames"])
    assert [child.name for child in children] == phases
    for child in descendants:
        assert not child.events
        assert "private" not in str(child.attributes)
    assert (
        children[0].attributes
        and children[0].attributes["renamarr.outcome"] == "skipped"
    )
    if scenario == "partial":
        assert children[2].status.status_code == StatusCode.ERROR
        assert root.attributes["renamarr.file_renames.failed"] == 1
        assert root.attributes["renamarr.failure_count"] == 1
    if scenario in {"unexpected", "empty"}:
        assert children[1].status.status_code == StatusCode.ERROR
    if scenario in {"unexpected", "close"}:
        assert root.attributes["error.type"] == "ValueError"
        assert root.attributes.get("exception.message") == (
            "unexpected error" if scenario == "unexpected" else None
        )
    provider.shutdown()


@pytest.mark.parametrize("disabled", [False, True])
def test_item_operations_and_batch_parentage(
    disabled: bool, mocker: MockerFixture
) -> None:
    provider = TracerProvider(shutdown_on_exit=False)
    sink = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(sink))
    adapter = mocker.Mock(spec=ArrAdapter)
    item = MediaItem(1, "private", "/root/private")
    adapter.list_media_items.return_value = [item]
    adapter.get_file_rename_candidate.side_effect = [
        FileRenameCandidate(item, (FileRenamePreview(2),), "private"),
        None,
    ]
    adapter.build_file_rename_batches.return_value = [
        FileRenameBatch((1,), (2,), "private")
    ]
    adapter.get_command_status.return_value = CommandStatus(True, True)
    adapter.list_root_folders.return_value = ["/root"]
    adapter.get_expected_folder_name.return_value = "new"
    adapter.start_file_rename.return_value = 1
    adapter.move_folder.return_value = 2
    adapter.start_folder_rescan.return_value = 3
    result = Renamarr(
        "test",
        adapter,
        rename_folders=True,
        tracer=provider.get_tracer("renamarr"),
        full_trace=True,
        disabled_instrumentations=frozenset({"renamarr_items"})
        if disabled
        else frozenset(),
    ).scan()
    provider.shutdown()
    assert result.successful
    spans = sink.get_finished_spans()
    phases = {s.name: s.context for s in spans}
    waits = [s for s in spans if s.name == "renamarr.command.wait"]
    assert [s.parent for s in waits] == [
        phases["renamarr.file_renames"],
        phases["renamarr.folder_renames"],
        phases["renamarr.folder_renames"],
    ]
    for command_id, (wait, command) in enumerate(
        zip(waits, ("file_rename", "folder_move", "folder_rescan"), strict=True), 1
    ):
        assert wait.attributes and wait.attributes["renamarr.command"] == command
        assert wait.attributes["renamarr.command.id"] == command_id
        assert wait.attributes["renamarr.poll_attempts"] == 1
        assert wait.attributes["renamarr.outcome"] == "success"
        assert wait.attributes["renamarr.batch.item_ids"] == (1,)
        assert wait.attributes["renamarr.batch.item_count"] == 1
        assert wait.attributes["renamarr.batch.description"] == item.title
        if command_id == 1:
            assert wait.attributes["renamarr.batch.file_ids"] == (2,)
            assert wait.attributes["renamarr.batch.file_count"] == 1
        else:
            assert wait.attributes["renamarr.batch.root"] == "/root"
    items = [s for s in spans if s.name == "renamarr.item"]
    if disabled:
        assert not items
        return
    assert [s.attributes for s in items] == [
        {
            "renamarr.operation": operation,
            "renamarr.outcome": "success",
            "renamarr.media.title": item.title,
            "renamarr.media.id": item.id,
            "renamarr.media.path": item.path,
        }
        for operation in ("file_preview", "file_verification", "folder_preview")
    ]
    assert [s.parent for s in items] == [
        phases["renamarr.file_renames"],
        phases["renamarr.file_renames"],
        phases["renamarr.folder_renames"],
    ]


@pytest.mark.parametrize(
    "scenario", ["success", "timeout", "unsuccessful", "lookup_failed", "disabled"]
)
def test_analysis_wait_includes_all_status_attempts(
    scenario: str, mocker: MockerFixture
) -> None:
    provider = TracerProvider(shutdown_on_exit=False)
    sink = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(sink))
    clock = mocker.patch("renamarr.renamarr.time")
    clock.monotonic.side_effect = [0, 120 if scenario == "timeout" else 0, 3]
    adapter = mocker.Mock(spec=ArrAdapter)
    adapter.list_media_items.return_value = [MediaItem(1, "private", "/private")]
    adapter.get_file_rename_candidate.return_value = None
    adapter.start_media_analysis.return_value = 42
    adapter.get_command_status.side_effect = [
        CommandStatus(False, False),
        ArrOperationError("lookup error")
        if scenario == "lookup_failed"
        else CommandStatus(True, scenario != "unsuccessful"),
    ]
    Renamarr(
        "test",
        adapter,
        analyze_files=True,
        tracer=provider.get_tracer("renamarr"),
        full_trace=True,
        disabled_instrumentations=frozenset({"renamarr_polling"})
        if scenario == "disabled"
        else frozenset(),
    ).scan()
    provider.shutdown()
    spans = sink.get_finished_spans()
    waits = [s for s in spans if s.name == "renamarr.command.wait"]
    assert adapter.get_command_status.call_count == (1 if scenario == "timeout" else 2)
    if scenario == "disabled":
        assert not waits
        assert any(s.name == "renamarr.item" for s in spans)
        return
    [wait] = waits
    [analysis] = [s for s in spans if s.name == "renamarr.analysis"]
    assert wait.parent == analysis.context
    assert analysis.attributes
    assert not wait.events and not wait.status.description
    assert wait.attributes and wait.attributes["renamarr.command"] == "analysis"
    assert wait.attributes["renamarr.command.id"] == 42
    assert (
        wait.attributes["renamarr.poll_attempts"]
        == adapter.get_command_status.call_count
    )
    if scenario == "success":
        assert analysis.attributes["renamarr.outcome"] == "success"
        assert wait.attributes["renamarr.outcome"] == "success"
        assert "renamarr.failure_reason" not in wait.attributes
    else:
        assert analysis.attributes["renamarr.outcome"] == "failed"
        assert wait.status.status_code == StatusCode.ERROR
        assert wait.attributes["renamarr.outcome"] == "failed"
        assert wait.attributes["renamarr.failure_reason"] == scenario
        assert "private" not in str(wait.attributes)
