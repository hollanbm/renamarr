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
from renamarr.models.media import MediaItem
from renamarr.protocols import ArrAdapter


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
    *children, root = sink.get_finished_spans()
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
    for child in children:
        assert child.parent == root.context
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
