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
from renamarr.models.media import FileRenameBatch, FileRenameCandidate, MediaItem
from renamarr.protocols import ArrAdapter
from renamarr.renamarr import Renamarr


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
        MediaItem(1, "private", "/private"),
        MediaItem(2, "other", "/other"),
    ]
    adapter.get_file_rename_candidate.return_value = None
    if scenario == "partial":
        adapter.get_file_rename_candidate.side_effect = [
            None,
            ArrOperationError("private"),
        ]
    elif scenario == "empty":
        adapter.list_media_items.return_value = []
    elif scenario == "unexpected":
        adapter.list_media_items.side_effect = ValueError("private")
    elif scenario == "close":
        adapter.close.side_effect = ValueError("private")
    app = Main()
    mocker.patch(
        "main.telemetry", return_value=nullcontext(provider.get_tracer("renamarr"))
    )
    app.start()
    *descendants, root = sink.get_finished_spans()
    children = [span for span in descendants if span.parent == root.context]
    items = [span for span in descendants if span.name == "renamarr.item"]
    if scenario not in {"empty", "unexpected"}:
        assert len(items) == 2
        assert all(item.parent == children[2].context for item in items)
        assert (
            items[0].attributes and items[0].attributes["renamarr.outcome"] == "skipped"
        )
        if scenario == "partial":
            assert items[1].status.status_code == StatusCode.ERROR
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
        FileRenameCandidate(item, (2,), "private"),
        None,
    ]
    adapter.build_file_rename_batches.return_value = [
        FileRenameBatch((1,), (2,), "private")
    ]
    adapter.get_command_status.return_value = CommandStatus(True, True)
    adapter.list_root_folders.return_value = ["/root"]
    adapter.get_expected_folder_name.return_value = "new"
    parents = []
    adapter.start_file_rename.side_effect = lambda _: (
        parents.append(get_current_span().get_span_context()) or 1
    )
    result = Renamarr(
        "test",
        adapter,
        rename_folders=True,
        tracer=provider.get_tracer("renamarr"),
        disabled_instrumentations=frozenset({"renamarr_items"})
        if disabled
        else frozenset(),
    ).scan()
    provider.shutdown()
    assert result.successful
    spans = sink.get_finished_spans()
    phases = {s.name: s.context for s in spans}
    assert parents == [phases["renamarr.file_renames"]]
    items = [s for s in spans if s.name == "renamarr.item"]
    if disabled:
        assert not items
        return
    assert [s.attributes for s in items] == [
        {"renamarr.operation": operation, "renamarr.outcome": "success"}
        for operation in ("file_preview", "file_verification", "folder_preview")
    ]
    assert [s.parent for s in items] == [
        phases["renamarr.file_renames"],
        phases["renamarr.file_renames"],
        phases["renamarr.folder_renames"],
    ]
