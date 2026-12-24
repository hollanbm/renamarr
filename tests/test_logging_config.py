import json
import logging
import os
import re
import time
from datetime import UTC, datetime
from io import StringIO
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

import pytest
from pytest_mock import MockerFixture
from structlog.contextvars import bound_contextvars
from structlog.stdlib import get_logger

from renamarr.logging_config import LogFormat, LoggingConfigurator
from renamarr.models.scan import ScanFailure, ScanPhase, WorkSummary
from renamarr.renamarr import Renamarr

ANSI_COLOR = re.compile(r"\x1b\[[0-9;]*m")
logger = get_logger("renamarr.test")


@pytest.mark.parametrize("variable", ["LOG_FORMAT", "LOG_FILE_FORMAT"])
def test_invalid_format_stops_startup(variable: str, mocker: MockerFixture) -> None:
    mocker.patch.dict(os.environ, {variable: "invalid"}, clear=True)
    with pytest.raises(
        SystemExit, match=f"{variable} must be one of plaintext, json, logfmt"
    ):
        LoggingConfigurator()


def _assert_format(line: str, output: LogFormat) -> None:
    if output == LogFormat.JSON:
        fields = json.loads(line)
        assert fields.pop("timestamp").endswith("Z")
        assert fields == {
            "level": "info",
            "service": "sonarr",
            "instance": "shows",
            "item": "Example",
            "message": "Starting scan",
        }
    else:
        text = ANSI_COLOR.sub("", line)
        assert "Starting scan" in text
        assert all(
            field in text
            for field in ("service=sonarr", "instance=shows", "item=Example")
        )
        if output == LogFormat.LOGFMT:
            assert 'message="Starting scan"' in text
            assert "event=" not in text
            assert "level=info" in text
        else:
            assert re.search(r"\[info\] Starting scan \S", text)
            assert "message=" not in text


@pytest.mark.parametrize("stdout_format", list(LogFormat))
@pytest.mark.parametrize("file_format", [None, *LogFormat])
def test_sink_formats_and_instance_filter(
    stdout_format: LogFormat,
    file_format: LogFormat | None,
    tmp_path: Path,
    restore_default_logger: None,
    mocker: MockerFixture,
) -> None:
    output = StringIO()
    mocker.patch("renamarr.logging_config.stdout", output)
    env = {"LOG_FORMAT": f" {stdout_format.upper()} ", "LOG_DIR": str(tmp_path)}
    if file_format:
        env["LOG_FILE_FORMAT"] = f" {file_format.upper()} "
    mocker.patch.dict(os.environ, env, clear=True)
    config = LoggingConfigurator()
    config.configure_stdout()
    assert config.configure_instance_file("sonarr", "shows")

    with bound_contextvars(service="radarr", instance="shows"):
        logger.info("Wrong service")
    with bound_contextvars(service="sonarr", instance="shows", item="Example"):
        logger.info("Starting scan")

    other, line = output.getvalue().splitlines()
    assert "Wrong service" in other
    assert bool(ANSI_COLOR.search(line)) is (stdout_format == LogFormat.PLAINTEXT)
    _assert_format(line, stdout_format)
    [file_line] = (tmp_path / "sonarr" / "shows.log").read_text().splitlines()
    assert not ANSI_COLOR.search(file_line)
    _assert_format(file_line, file_format or stdout_format)


@pytest.mark.parametrize("file_format", ["logfmt", "json"])
def test_logfmt_escapes_whitespace_without_changing_other_handlers(
    file_format: str,
    tmp_path: Path,
    restore_default_logger: None,
    mocker: MockerFixture,
) -> None:
    output = StringIO()
    mocker.patch("renamarr.logging_config.stdout", output)
    env = {
        "LOG_DIR": str(tmp_path),
        "LOG_FORMAT": "logfmt",
        "LOG_FILE_FORMAT": file_format,
    }
    mocker.patch.dict(os.environ, env, clear=True)
    config = LoggingConfigurator()
    config.configure_stdout()
    assert config.configure_instance_file("sonarr", "shows")
    message = "First line\r\nsecond\tpart"
    item = "A\tB\rC\u2028D"
    with bound_contextvars(service="sonarr", instance="shows", item=item):
        logger.info(message)

    [line] = output.getvalue().splitlines()
    assert r'message="First line\r\nsecond\tpart"' in line
    assert r"item=A\tB\rC\u2028D" in line
    file_output = (tmp_path / "sonarr" / "shows.log").read_text()
    if file_format == "logfmt":
        assert file_output == output.getvalue()
    else:
        fields = json.loads(file_output)
        assert fields["message"] == message
        assert fields["item"] == item


@pytest.mark.parametrize("output_format", ["json", "logfmt"])
def test_structured_exceptions_and_debug_context(
    output_format: str, restore_default_logger: None, mocker: MockerFixture
) -> None:
    output = StringIO()
    mocker.patch("renamarr.logging_config.stdout", output)
    mocker.patch.dict(
        os.environ, {"LOG_FORMAT": output_format, "LOG_LEVEL": "debug"}, clear=True
    )
    LoggingConfigurator().configure_stdout()
    message = 'Show "雪" = {title} <red>\\path\nnext\tline'
    local_marker = "unrelated-local"
    try:
        raise RuntimeError("first\nsecond")
    except RuntimeError:
        logger.exception(message)

    [line] = output.getvalue().splitlines()
    assert local_marker not in line
    assert "\x1b" not in line
    if output_format == "json":
        fields = json.loads(line)
        assert fields["module"] == "test_logging_config"
        assert fields["func_name"] == "test_structured_exceptions_and_debug_context"
        assert fields["lineno"] > 0
        assert fields["message"] == message
        assert "RuntimeError: first\nsecond" in fields["exception"]
        assert "test_logging_config.py" in fields["exception"]
        assert fields.keys().isdisjoint({"instance", "service", "item"})
    else:
        assert "module=test_logging_config" in line
        assert "func_name=test_structured_exceptions_and_debug_context" in line
        assert r'message="Show \"雪\" = {title} <red>\\path\nnext' in line
        assert r"RuntimeError: first\nsecond" in line


def test_plaintext_dry_run_shows_names_and_totals_without_live_phase_counters(
    restore_default_logger: None, mocker: MockerFixture
) -> None:
    output = StringIO()
    mocker.patch("renamarr.logging_config.stdout", output)
    mocker.patch.dict(os.environ, {}, clear=True)
    LoggingConfigurator().configure_stdout()
    logger.info(
        "Would rename file", dry_run=True, from_name="old.mkv", to_name="new.mkv"
    )
    Renamarr("test", mocker.Mock(), dry_run=True)._finish_scan(
        120,
        WorkSummary(skipped=120),
        WorkSummary(planned=8),
        WorkSummary(planned=2),
        [],
    )

    lines = ANSI_COLOR.sub("", output.getvalue()).splitlines()
    assert "Would rename file" in lines[0]
    assert lines[1:3] == ["  From  old.mkv", "  To    new.mkv"]
    assert "Dry run complete" in lines[3] and "success" not in lines[3]
    assert lines[4:] == [
        "  Items checked      120",
        "  Files to rename    8",
        "  Folders to rename  2",
        "  Failures           0",
    ]


@pytest.mark.parametrize("output_format", ["json", "logfmt"])
@pytest.mark.parametrize("failed", [False, True])
def test_rename_totals_only_on_final_record(
    output_format: str,
    failed: bool,
    restore_default_logger: None,
    mocker: MockerFixture,
) -> None:
    output = StringIO()
    mocker.patch("renamarr.logging_config.stdout", output)
    mocker.patch.dict(
        os.environ, {"LOG_FORMAT": output_format, "LOG_LEVEL": "DEBUG"}, clear=True
    )
    LoggingConfigurator().configure_stdout()
    failures = [ScanFailure(ScanPhase.FILE_RENAMES, (1,), "failed")] if failed else []
    Renamarr("test", mocker.Mock())._finish_scan(
        10,
        WorkSummary(9, 0, 1),
        WorkSummary(8, int(failed), 2 - int(failed)),
        WorkSummary(7, 0, 3),
        failures,
    )
    logger.info("Next run")
    debug, summary, following = output.getvalue().splitlines()
    assert "items_found" in debug
    assert "failure_count" not in debug
    assert "items_found" not in following
    expected = {
        "items_found": 10,
        "failure_count": int(failed),
        "analysis_success": 9,
        "analysis_failed": 0,
        "analysis_skipped": 1,
        "file_renames_success": 8,
        "file_renames_planned": 0,
        "file_renames_failed": int(failed),
        "file_renames_skipped": 2 - int(failed),
        "folder_renames_success": 7,
        "folder_renames_planned": 0,
        "folder_renames_failed": 0,
        "folder_renames_skipped": 3,
    }
    level = "error" if failed else "info"
    if output_format == "json":
        fields = json.loads(summary)
        assert fields["level"] == level
        assert expected.items() <= fields.items()
    else:
        assert f"level={level}" in summary
        assert {f"{key}={value}" for key, value in expected.items()} <= set(
            summary.split()
        )


@pytest.mark.parametrize("output_format", list(LogFormat))
def test_unwritable_file_keeps_stdout_format(
    output_format: LogFormat,
    tmp_path: Path,
    restore_default_logger: None,
    mocker: MockerFixture,
) -> None:
    output = StringIO()
    mocker.patch("renamarr.logging_config.stdout", output)
    (tmp_path / "sonarr").touch()
    mocker.patch.dict(
        os.environ, {"LOG_FORMAT": output_format, "LOG_DIR": str(tmp_path)}, clear=True
    )
    config = LoggingConfigurator()
    config.configure_stdout()
    assert not config.configure_instance_file("sonarr", "shows")
    with bound_contextvars(service="sonarr", instance="shows", item="Example"):
        logger.info("Starting scan")
    warning, line = output.getvalue().splitlines()
    assert "Unable to write logs" in warning
    _assert_format(line, output_format)


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("LOG_LEVEL", "TRACE"),
        ("LOG_BACKUP_COUNT", "0"),
        ("LOG_BACKUP_COUNT", "-1"),
        ("LOG_BACKUP_COUNT", "days"),
    ],
)
def test_invalid_logging_setting(
    variable: str, value: str, mocker: MockerFixture
) -> None:
    mocker.patch.dict(os.environ, {variable: value}, clear=True)
    with pytest.raises(SystemExit, match=variable):
        LoggingConfigurator()


@pytest.mark.parametrize("variable", ["LOG_ROTATION", "LOG_RETENTION"])
def test_retired_settings_warn_once(
    variable: str, restore_default_logger: None, mocker: MockerFixture
) -> None:
    output = StringIO()
    mocker.patch("renamarr.logging_config.stdout", output)
    mocker.patch.dict(os.environ, {variable: "legacy"}, clear=True)
    LoggingConfigurator().configure_stdout()
    [warning] = output.getvalue().splitlines()
    assert "midnight" in warning
    assert "LOG_BACKUP_COUNT" in warning


@pytest.mark.parametrize("output_format", list(LogFormat))
def test_tz_sets_timestamp_offset_and_local_midnight(
    output_format: LogFormat,
    tmp_path: Path,
    restore_default_logger: None,
    mocker: MockerFixture,
) -> None:
    output = StringIO()
    mocker.patch("renamarr.logging_config.stdout", output)
    env = {
        "TZ": "America/New_York",
        "LOG_DIR": str(tmp_path),
        "LOG_FORMAT": output_format,
    }
    patch = mocker.patch.dict(os.environ, env, clear=True)
    try:
        config = LoggingConfigurator()
        config.configure_stdout()
        assert config.configure_instance_file("sonarr", "shows")
        handler = logging.getLogger("renamarr").handlers[-1]
        assert isinstance(handler, TimedRotatingFileHandler)
        for month, hour in ((1, 5), (7, 4)):
            noon = datetime(2026, month, 1, 12, tzinfo=UTC)
            midnight = datetime(2026, month, 2, hour, tzinfo=UTC)
            assert (
                handler.computeRollover(int(noon.timestamp())) == midnight.timestamp()
            )

        with bound_contextvars(service="sonarr", instance="shows"):
            logger.info("Starting scan")
        timestamp = re.search(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}-0[45]:00", output.getvalue()
        )
        assert timestamp
        assert timestamp.group() in (tmp_path / "sonarr" / "shows.log").read_text()
    finally:
        mocker.stop(patch)
        time.tzset()


@pytest.mark.parametrize("backups", [None, "2"])
def test_midnight_rotation_and_reconfiguration(
    backups: str | None,
    tmp_path: Path,
    restore_default_logger: None,
    mocker: MockerFixture,
) -> None:
    output = StringIO()
    mocker.patch("renamarr.logging_config.stdout", output)
    env = {"LOG_DIR": str(tmp_path)}
    if backups:
        env["LOG_BACKUP_COUNT"] = backups
    mocker.patch.dict(os.environ, env, clear=True)
    config = LoggingConfigurator()
    config.configure_stdout()
    path = tmp_path / "radarr" / "movies.log"
    path.parent.mkdir()
    path.write_text("existing\n")
    assert config.configure_instance_file("radarr", "movies")
    handler = logging.getLogger("renamarr").handlers[-1]
    assert isinstance(handler, TimedRotatingFileHandler)
    assert handler.utc and handler.when == "MIDNIGHT"
    assert handler.backupCount == (2 if backups else 7)
    for day in range(1, 10):
        (path.parent / f"movies.log.2000-01-{day:02d}").touch()
    with bound_contextvars(service="radarr", instance="movies"):
        logger.debug("Filtered")
        logger.info("Before rotation")
        handler.rolloverAt = int(time.time())
        logger.info("After rotation")
    archives = sorted(path.parent.glob("movies.log.*"))
    assert len(archives) == handler.backupCount
    assert archives[-1].read_text().startswith("existing\n")
    assert "Before rotation" in archives[-1].read_text()
    assert "After rotation" in path.read_text()
    assert "Before rotation" not in path.read_text()
    assert "Filtered" not in output.getvalue()
    config.configure_stdout()
    assert handler.stream is None
    logger.info("After reset")
    assert output.getvalue().count("After reset") == 1


def test_context_is_scoped_and_file_filters_ignore_plain_records(
    tmp_path: Path, restore_default_logger: None, mocker: MockerFixture
) -> None:
    output = StringIO()
    mocker.patch("renamarr.logging_config.stdout", output)
    mocker.patch.dict(
        os.environ, {"LOG_DIR": str(tmp_path), "LOG_FORMAT": "json"}, clear=True
    )
    config = LoggingConfigurator()
    config.configure_stdout()
    for name in ("first", "second"):
        assert config.configure_instance_file("sonarr", name)
        with bound_contextvars(service="sonarr", instance=name):
            with bound_contextvars(item="Example"):
                logger.info("Item")
            logger.info("Instance")
        item, instance = map(
            json.loads, (tmp_path / "sonarr" / f"{name}.log").read_text().splitlines()
        )
        assert item["item"] == "Example"
        assert "item" not in instance
    logging.getLogger("renamarr").info("Plain record")
    logger.info("Done")
    assert len(output.getvalue().splitlines()) == 6
    assert "instance" not in json.loads(output.getvalue().splitlines()[-1])
    assert len((tmp_path / "sonarr" / "first.log").read_text().splitlines()) == 2


def test_renderers_preserve_event_for_additional_handlers(
    tmp_path: Path,
    restore_default_logger: None,
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
) -> None:
    output = StringIO()
    mocker.patch("renamarr.logging_config.stdout", output)
    mocker.patch.dict(
        os.environ,
        {"LOG_DIR": str(tmp_path), "LOG_LEVEL": "DEBUG", "LOG_FILE_FORMAT": "json"},
        clear=True,
    )
    config = LoggingConfigurator()
    config.configure_stdout()
    assert config.configure_instance_file("sonarr", "shows")
    app_logger = logging.getLogger("renamarr")
    app_logger.addHandler(caplog.handler)
    try:
        with bound_contextvars(service="sonarr", instance="shows"):
            logger.debug("Renaming files", file_count=2)
    finally:
        app_logger.removeHandler(caplog.handler)

    [record] = caplog.records
    fields = json.loads((tmp_path / "sonarr" / "shows.log").read_text())
    assert fields["message"] == "Renaming files"
    fields["event"] = fields.pop("message")
    assert record.msg == fields
    assert fields["file_count"] == 2
    plaintext = ANSI_COLOR.sub("", output.getvalue())
    assert "module=test_logging_config" in plaintext
    assert "file_count=2" in plaintext
