import json
import os
import re
from contextlib import nullcontext
from io import StringIO
from pathlib import Path
from sys import stdout
from unittest.mock import MagicMock

import pytest
from loguru import logger
from pytest_mock import MockerFixture

from renamarr.logging_config import LogFormat, LoggingConfigurator
from renamarr.models.scan import ScanFailure, ScanPhase, WorkSummary
from renamarr.renamarr import Renamarr

ANSI_COLOR = re.compile(r"\x1b\[[0-9;]*m")
SOURCE_LOCATION = re.compile(r"\| [^|]+:[^|]+:\d+ \| [^|]+ \|")


class TestLoggingConfigurator:
    @pytest.mark.parametrize(
        ("log_level", "includes_source_location"),
        [
            ("INFO", False),
            ("debug", True),
        ],
    )
    def test_configure_stdout(
        self,
        log_level: str,
        includes_source_location: bool,
        mocker: MockerFixture,
    ) -> None:
        mocker.patch.dict(os.environ, {"LOG_LEVEL": log_level}, clear=True)
        logger_configure = mocker.patch.object(logger, "configure")
        logger_remove = mocker.patch.object(logger, "remove")
        logger_add = mocker.patch.object(logger, "add")

        LoggingConfigurator().configure_stdout()

        logger_configure.assert_called_once()
        assert logger_configure.call_args.kwargs["extra"] == {
            "instance": "",
            "item": "",
        }
        patcher = logger_configure.call_args.kwargs["patcher"]
        record_without_item = {"extra": {"item": ""}}
        record_with_item = {"extra": {"item": "Example"}}
        patcher(record_without_item)
        patcher(record_with_item)
        assert record_without_item["extra"]["item_context"] == ""
        assert record_with_item["extra"]["item_context"] == "Example | "
        logger_remove.assert_called_once_with()
        logger_add.assert_called_once()
        assert logger_add.call_args.args == (stdout,)
        assert logger_add.call_args.kwargs["level"] == log_level.upper()
        configured_format = logger_add.call_args.kwargs["format"]
        assert (
            all(
                field in configured_format
                for field in ("{name}", "{function}", "{line}")
            )
            is includes_source_location
        )

    @pytest.mark.parametrize("log_level", ["INFO", "DEBUG"])
    def test_text_format_only_includes_item_column_when_item_is_set(
        self,
        log_level: str,
        restore_default_logger: None,
        mocker: MockerFixture,
    ) -> None:
        output = StringIO()
        mocker.patch("renamarr.logging_config.stdout", output)
        mocker.patch.dict(os.environ, {"LOG_LEVEL": log_level}, clear=True)
        LoggingConfigurator().configure_stdout()

        with logger.contextualize(instance="sonarr"):
            logger.info("Starting Renamarr")
            with logger.contextualize(item="Example"):
                logger.info("No files need renaming")

        instance_message, item_message = ANSI_COLOR.sub(
            "", output.getvalue()
        ).splitlines()
        assert instance_message.endswith(" | sonarr | Starting Renamarr")
        assert item_message.endswith(" | sonarr | Example | No files need renaming")
        assert " | sonarr |  | " not in instance_message
        assert (SOURCE_LOCATION.search(instance_message) is not None) is (
            log_level == "DEBUG"
        )

    @pytest.mark.parametrize("log_level", ["INFO", "DEBUG"])
    def test_instance_file_preserves_instance_and_item_context(
        self,
        log_level: str,
        tmp_path: Path,
        restore_default_logger: None,
        mocker: MockerFixture,
    ) -> None:
        logger.remove()
        mocker.patch.dict(
            os.environ,
            {"LOG_DIR": str(tmp_path), "LOG_LEVEL": log_level},
            clear=True,
        )

        configured = LoggingConfigurator().configure_instance_file("sonarr", "shows")
        with logger.contextualize(service="sonarr", instance="shows"):
            logger.info("Starting Renamarr")
            with logger.contextualize(item="Example"):
                logger.info("No files need renaming")

        assert configured
        output = (tmp_path / "sonarr" / "shows.log").read_text(encoding="utf-8")
        assert not ANSI_COLOR.search(output)
        instance_message, item_message = output.splitlines()
        assert instance_message.endswith(" | shows | Starting Renamarr")
        assert item_message.endswith(" | shows | Example | No files need renaming")
        assert " | shows |  | " not in instance_message
        assert (SOURCE_LOCATION.search(instance_message) is not None) is (
            log_level == "DEBUG"
        )

    def test_configure_instance_file_uses_environment_configuration(
        self, mocker: MockerFixture
    ) -> None:
        mocker.patch.dict(
            os.environ,
            {
                "LOG_DIR": "/tmp/renamarr-logs",
                "LOG_LEVEL": "DEBUG",
                "LOG_RETENTION": "14 days",
                "LOG_ROTATION": "12:00",
            },
            clear=True,
        )
        logger_configure = mocker.patch.object(logger, "configure")
        logger_add = mocker.patch.object(logger, "add")

        configured = LoggingConfigurator().configure_instance_file("sonarr", "shows")

        assert configured
        logger_configure.assert_called_once()
        logger_add.assert_called_once()
        assert logger_add.call_args.args == ("/tmp/renamarr-logs/sonarr/shows.log",)
        configured_format = logger_add.call_args.kwargs["format"]
        assert all(
            field in configured_format for field in ("{name}", "{function}", "{line}")
        )
        assert logger_add.call_args.kwargs["level"] == "DEBUG"
        assert logger_add.call_args.kwargs["rotation"] == "12:00"
        assert logger_add.call_args.kwargs["retention"] == "14 days"

        instance_filter = logger_add.call_args.kwargs["filter"]
        assert instance_filter({"extra": {"service": "sonarr", "instance": "shows"}})
        assert not instance_filter(
            {"extra": {"service": "radarr", "instance": "shows"}}
        )
        assert not instance_filter(
            {"extra": {"service": "sonarr", "instance": "movies"}}
        )
        assert not instance_filter({"extra": {}})

    def test_configure_instance_file_uses_defaults(self, mocker: MockerFixture) -> None:
        mocker.patch.dict(os.environ, {}, clear=True)
        logger_configure = mocker.patch.object(logger, "configure")
        logger_add = mocker.patch.object(logger, "add")

        configured = LoggingConfigurator().configure_instance_file("radarr", "movies")

        assert configured
        logger_configure.assert_called_once()
        logger_add.assert_called_once()
        assert logger_add.call_args.args == ("/logs/radarr/movies.log",)
        configured_format = logger_add.call_args.kwargs["format"]
        assert all(
            field not in configured_format
            for field in ("{name}", "{function}", "{line}")
        )
        assert logger_add.call_args.kwargs["level"] == "INFO"
        assert logger_add.call_args.kwargs["rotation"] == "00:00"
        assert logger_add.call_args.kwargs["retention"] == "7 days"

    def test_configure_instance_file_warns_when_sink_setup_fails(
        self, mock_loguru_warning: MagicMock, mocker: MockerFixture
    ) -> None:
        mocker.patch.dict(
            os.environ,
            {"LOG_DIR": "/tmp/renamarr-logs"},
            clear=True,
        )
        logger_configure = mocker.patch.object(logger, "configure")
        logger_add = mocker.patch.object(
            logger,
            "add",
            side_effect=PermissionError("read-only file system"),
        )
        contextualize = mocker.patch.object(
            logger,
            "contextualize",
            return_value=nullcontext(),
        )

        configured = LoggingConfigurator().configure_instance_file("radarr", "movies")

        assert not configured
        logger_configure.assert_called_once()
        logger_add.assert_called_once()
        contextualize.assert_called_once_with(service="radarr", instance="movies")
        mock_loguru_warning.assert_any_call(
            "Unable to write logs to '/tmp/renamarr-logs/radarr/movies.log'; continuing with stdout logging only."
        )
        assert isinstance(
            mock_loguru_warning.call_args_list[-1].args[0], PermissionError
        )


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
        assert re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", fields.pop("timestamp")
        )
        assert fields == {
            "level": "INFO",
            "service": "sonarr",
            "instance": "shows",
            "item": "Example",
            "message": "Starting scan",
        }
    elif output == LogFormat.LOGFMT:
        assert re.fullmatch(
            r'timestamp=\S+Z level=INFO service=sonarr instance=shows item=Example message="Starting scan"',
            line,
        )
    else:
        assert ANSI_COLOR.sub("", line).endswith(
            " | INFO | shows | Example | Starting scan"
        )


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

    with logger.contextualize(service="radarr", instance="shows"):
        logger.info("Wrong service")
    with logger.contextualize(service="sonarr", instance="shows", item="Example"):
        logger.info("Starting scan")

    other, line = output.getvalue().splitlines()
    assert "Wrong service" in other
    assert bool(ANSI_COLOR.search(line)) is (stdout_format == LogFormat.PLAINTEXT)
    _assert_format(line, stdout_format)
    [file_line] = (tmp_path / "sonarr" / "shows.log").read_text().splitlines()
    assert not ANSI_COLOR.search(file_line)
    _assert_format(file_line, file_format or stdout_format)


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
        logger.bind(unrelated="ignored-extra").exception(message)

    [line] = output.getvalue().splitlines()
    assert local_marker not in line
    assert "ignored-extra" not in line
    assert "\x1b" not in line
    if output_format == "json":
        fields = json.loads(line)
        assert fields["module"] == "test_logging_config"
        assert fields["function"] == "test_structured_exceptions_and_debug_context"
        assert fields["line"] > 0
        assert fields["message"] == message
        assert fields["exception_type"] == "RuntimeError"
        assert fields["exception"] == "first\nsecond"
        assert "test_logging_config.py" in fields["traceback"]
        assert fields.keys().isdisjoint({"instance", "service", "item"})
    else:
        assert (
            "module=test_logging_config function=test_structured_exceptions_and_debug_context line="
            in line
        )
        assert r'message="Show \"雪\" = {title} <red>\\path\nnext\tline"' in line
        assert (
            r'exception_type=RuntimeError exception="first\nsecond" traceback="' in line
        )


@pytest.mark.parametrize("output_format", ["json", "logfmt"])
@pytest.mark.parametrize("failed", [False, True])
def test_structured_totals_only_on_final_record(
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
    Renamarr._finish_scan(
        10,
        WorkSummary(9, 0, 1),
        WorkSummary(8, int(failed), 2 - int(failed)),
        WorkSummary(7, 0, 3),
        failures,
    )
    logger.info("Next run")
    debug, summary, following = output.getvalue().splitlines()
    assert "items_found" not in debug + following
    expected = {
        "items_found": 10,
        "failure_count": int(failed),
        "analysis_success": 9,
        "analysis_failed": 0,
        "analysis_skipped": 1,
        "file_renames_success": 8,
        "file_renames_failed": int(failed),
        "file_renames_skipped": 2 - int(failed),
        "folder_renames_success": 7,
        "folder_renames_failed": 0,
        "folder_renames_skipped": 3,
    }
    level = "ERROR" if failed else "INFO"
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
    with logger.contextualize(service="sonarr", instance="shows", item="Example"):
        logger.info("Starting scan")
    warning, error, line = output.getvalue().splitlines()
    assert "Unable to write logs" in warning
    assert "WARNING" in error
    _assert_format(line, output_format)
