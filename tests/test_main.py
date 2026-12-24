import os
from collections.abc import Iterator
from pathlib import Path
from typing import Protocol
from uuid import uuid4

import pytest
from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
from pyconfigparser import Config, ConfigFileNotFoundError, configparser
from pytest_mock import MockerFixture
from schedule import Job, clear, get_jobs
from structlog.typing import EventDict

from config_schema import CONFIG_SCHEMA
from interval import Interval
from main import Main
from renamarr.adapter_factory import ArrService
from renamarr.healthcheck.health_reporter import HealthReporter
from renamarr.logging_config import LoggingConfigurator
from renamarr.models.command import CommandPollingSettings
from renamarr.models.media import MediaItem
from renamarr.protocols import ArrAdapter
from renamarr.telemetry.fields import arr_api_key

# disable config caching
configparser.hold_an_instance = False


class _ScheduleConfig(Protocol):
    enabled: bool
    interval: Interval


class _RenamarrConfig(Protocol):
    enabled: bool
    hourly_job: bool
    analyze_files: bool
    rename_folders: bool
    log_to_file: bool
    schedule: _ScheduleConfig
    command_polling: CommandPollingSettings


class _ServiceConfig(Protocol):
    name: str
    url: str
    api_key: str
    renamarr: _RenamarrConfig


def _service_config(
    config: Config, service: str, instance_index: int = 0
) -> _ServiceConfig:
    return getattr(config, service)[instance_index]


class TestMain:
    @pytest.fixture(autouse=True)
    def clear_scheduled_jobs(self) -> Iterator[None]:
        clear()
        yield
        clear()

    @pytest.fixture(autouse=True)
    def mock_health_reporter(self, mocker: MockerFixture) -> None:
        self.health_reporter = mocker.Mock(spec=HealthReporter)
        self.running_job_context = mocker.MagicMock()
        self.health_reporter.running_job.return_value = self.running_job_context
        mocker.patch("main.HealthReporter", return_value=self.health_reporter)

    @pytest.fixture(autouse=True)
    def mock_logging_configurator(self, mocker: MockerFixture) -> None:
        self.logging_configurator = mocker.Mock(spec=LoggingConfigurator)
        self.logging_configurator_factory = mocker.patch(
            "main.LoggingConfigurator", return_value=self.logging_configurator
        )

    @pytest.fixture
    def config_dir(self, mocker: MockerFixture) -> None:
        mocker.patch.dict(os.environ, {"CONFIG_DIR": "tests/fixtures"})

    @pytest.fixture
    def config(self, mocker: MockerFixture) -> Config:
        self.scheduler_loop = mocker.patch.object(Main, "_run_scheduler_forever")
        return configparser.get_config(
            CONFIG_SCHEMA,
            config_dir="tests/fixtures",
            file_name="disabled.yml",
        )

    @pytest.mark.parametrize("value", ["", " ", "yes", "0", " false "])
    def test_invalid_dry_run_stops_before_any_job(
        self, value: str, mocker: MockerFixture
    ) -> None:
        mocker.patch.dict(os.environ, RENAMARR_DRY_RUN=value)
        create_adapter = mocker.patch("main.create_arr_adapter")

        with pytest.raises(SystemExit, match="RENAMARR_DRY_RUN must be true or false"):
            Main().start()

        create_adapter.assert_not_called()

    def test_all_disabled(self, config, mocker, events: list[EventDict]) -> None:
        mocker.patch("pyconfigparser.configparser.get_config").return_value = config

        renamarr = mocker.patch("main.Renamarr")
        create_arr_adapter = mocker.patch("main.create_arr_adapter")
        job = mocker.patch.object(Job, "do")

        Main().start()

        renamarr.assert_not_called()
        create_arr_adapter.assert_not_called()
        job.assert_not_called()
        for service in ("sonarr", "radarr"):
            assert any(
                event["service"] == service
                and event["instance"] == _service_config(config, service).name
                for event in events
            )

    def test_otlp_redacts_instance_credentials_during_setup_and_scheduled_scans(
        self,
        config: Config,
        tmp_path: Path,
        restore_default_logger: None,
        mocker: MockerFixture,
    ) -> None:
        active = _service_config(config, "sonarr")
        disabled = _service_config(config, "sonarr", 1)
        active.api_key, disabled.api_key = uuid4().hex, uuid4().hex
        active.name = f"shows-{active.api_key}"
        disabled.name = f"https://{uuid4().hex}@arr.test/{disabled.api_key}"
        active.renamarr.enabled = True
        active.renamarr.log_to_file = True
        mocker.patch.dict(
            os.environ,
            {
                "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": "http://collector.test/v1/logs",
                "LOG_DIR": str(tmp_path),
            },
            clear=True,
        )
        mocker.patch("main.load_dotenv")
        mocker.patch("main.configparser.get_config", return_value=config)
        mocker.patch(
            "renamarr.logging_config.TimedRotatingFileHandler", side_effect=OSError
        )
        self.logging_configurator_factory.return_value = LoggingConfigurator()
        self.scheduler_loop.side_effect = lambda: get_jobs()[0].run()
        mocker.patch("main.create_arr_adapter", side_effect=RuntimeError)
        sink = InMemoryLogRecordExporter()
        mocker.patch(
            "renamarr.telemetry.configuration.OTLPLogExporter", return_value=sink
        )

        Main().start()

        assert not arr_api_key.get()
        assert [
            entry.log_record.attributes["renamarr.instance"]
            for entry in sink.get_finished_logs()
            if entry.log_record.attributes
            and entry.log_record.attributes["renamarr.service"] == "sonarr"
        ] == [
            "shows-[REDACTED]",
            "shows-[REDACTED]",
            "https://[REDACTED]@arr.test/[REDACTED]",
            "https://[REDACTED]@arr.test/[REDACTED]",
            "shows-[REDACTED]",
        ]

    def test_start_uses_config_dir_env_var(self, config_dir, mocker) -> None:
        config = configparser.get_config(
            CONFIG_SCHEMA,
            config_dir="tests/fixtures",
            file_name="disabled.yml",
        )
        set_directory = mocker.patch("main.set_directory")
        get_config = mocker.patch("pyconfigparser.configparser.get_config")
        get_config.return_value = config
        mocker.patch.object(Job, "do")

        Main().start()

        set_directory.assert_called_once_with("tests/fixtures")
        get_config.assert_called_once_with(CONFIG_SCHEMA)

    def test_start_supports_absolute_config_dir(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        config_directory = tmp_path / "config"
        config_directory.mkdir()
        config_path = config_directory / "config.yml"
        config_path.write_text(
            """sonarr:
  - name: absolute-sonarr
    url: https://absolute-sonarr.tld
    api_key: absolute-api-key
    renamarr:
      enabled: true
      analyze_files: true
      rename_folders: false
      command_polling:
        timeout_seconds: 45
        check_interval_seconds: 5
      schedule:
        enabled: false
""",
            encoding="utf-8",
        )
        original_directory = Path.cwd()
        mocker.patch.dict(os.environ, {"CONFIG_DIR": str(tmp_path)})
        adapter = mocker.Mock(spec=ArrAdapter)
        create_arr_adapter = mocker.patch(
            "main.create_arr_adapter", return_value=adapter
        )
        renamarr = mocker.patch("main.Renamarr")

        observed_directory = original_directory
        try:
            Main().start()
            observed_directory = Path.cwd()
        finally:
            os.chdir(original_directory)

        assert observed_directory == original_directory
        create_arr_adapter.assert_called_once_with(
            service=ArrService.SONARR,
            url="https://absolute-sonarr.tld",
            api_key="absolute-api-key",
        )
        renamarr.assert_called_once_with(
            name="absolute-sonarr",
            adapter=adapter,
            analyze_files=True,
            rename_folders=False,
            command_polling=CommandPollingSettings(45, 5),
            tracer=mocker.ANY,
            dry_run=False,
            full_trace=False,
            disabled_instrumentations=frozenset(),
        )
        renamarr.return_value.scan.assert_called_once_with()
        adapter.close.assert_called_once_with()

    def test_resolves_api_keys_per_instance_before_running_jobs(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        directory = tmp_path / "config"
        directory.mkdir()
        (directory / "movies").write_text("  synthetic-movies\r\n", encoding="utf-8")
        tv_path = tmp_path / "tv"
        tv_path.write_text("synthetic-tv\n", encoding="utf-8")
        (directory / "config.yml").write_text(
            """sonarr:
  - name: tv
    url: https://tv.test
    api_key_file: ${TEST_TV_FILE}
    renamarr: &once {enabled: true, schedule: {enabled: false}}
  - name: anime
    url: https://anime.test
    api_key: ${TEST_ANIME_KEY}
    renamarr: *once
radarr:
  - name: movies
    url: https://movies.test
    api_key_file: movies
    renamarr: *once
  - name: movies-4k
    url: https://movies-4k.test
    api_key: $TEST_MOVIES_4K_KEY
    renamarr: *once
""",
            encoding="utf-8",
        )
        mocker.patch.dict(
            os.environ,
            {
                "CONFIG_DIR": str(tmp_path),
                "TEST_TV_FILE": str(tv_path),
                "TEST_ANIME_KEY": "synthetic-anime",
                "TEST_MOVIES_4K_KEY": "synthetic-4k",
            },
        )
        create_adapter = mocker.patch("main.create_arr_adapter")
        mocker.patch("main.Renamarr")

        Main().start()

        assert [call.kwargs["api_key"] for call in create_adapter.call_args_list] == [
            "synthetic-tv",
            "synthetic-anime",
            "synthetic-movies",
            "synthetic-4k",
        ]

    @pytest.mark.parametrize(
        ("source", "content", "expected"),
        [
            ("api_key: ${TEST_UNSET_KEY}", None, "TEST_UNSET_KEY"),
            ("api_key: $TEST_BLANK_KEY", None, "radarr[0]"),
            ("api_key_file: secret", None, "radarr[0]"),
            ("api_key_file: secret", b" \n", "radarr[0]"),
            ("api_key_file: secret", b"synthetic-hidden\xff", "radarr[0]"),
            ("api_key_file: secret", b"synthetic-hidden\nsecond", "radarr[0]"),
            ("api_key_file: secret", b"synthetic-hidden\rsecond", "radarr[0]"),
            (
                "api_key: synthetic-hidden\n    api_key_file: secret",
                None,
                "exactly one",
            ),
            ("api_key: [synthetic-hidden", None, "syntax"),
        ],
    )
    def test_invalid_credentials_stop_all_jobs_without_logging_config(
        self,
        tmp_path: Path,
        mocker: MockerFixture,
        events: list[EventDict],
        source: str,
        content: bytes | None,
        expected: str,
    ) -> None:
        directory = tmp_path / "config"
        directory.mkdir()
        (directory / "config.yml").write_text(
            f"""sonarr:
  - name: tv
    url: https://tv.test
    api_key: synthetic-hidden
    renamarr: {{enabled: true, schedule: {{enabled: false}}}}
radarr:
  - name: movies
    url: https://movies.test
    {source}
""",
            encoding="utf-8",
        )
        if content is not None:
            (directory / "secret").write_bytes(content)
        mocker.patch.dict(
            os.environ,
            {"CONFIG_DIR": str(tmp_path), "TEST_BLANK_KEY": "  "},
            clear=True,
        )
        create_adapter = mocker.patch("main.create_arr_adapter")

        with pytest.raises(SystemExit) as excinfo:
            Main().start()

        assert excinfo.value.code == 1
        create_adapter.assert_not_called()
        assert not get_jobs()
        errors = str(events)
        assert expected in errors
        assert "synthetic-hidden" not in errors

    def test_init_loads_dotenv_before_configuring_logging(
        self, mocker: MockerFixture
    ) -> None:
        load_dotenv = mocker.patch("main.load_dotenv")
        initialization = mocker.Mock()
        initialization.attach_mock(load_dotenv, "load_dotenv")
        initialization.attach_mock(
            self.logging_configurator_factory, "logging_configurator"
        )

        Main()

        assert initialization.mock_calls == [
            mocker.call.load_dotenv(".env.local"),
            mocker.call.logging_configurator(),
        ]
        self.logging_configurator.configure_stdout.assert_called_once_with(
            correlate=False
        )

    def test_scheduler_loop_runs_pending_and_updates_health(
        self, mocker: MockerFixture
    ) -> None:
        run_pending = mocker.patch("main.schedule.run_pending")
        stop_scheduler = RuntimeError("stop scheduler")
        sleep = mocker.patch("main.sleep", side_effect=[None, stop_scheduler])

        with pytest.raises(RuntimeError, match="stop scheduler"):
            Main()._run_scheduler_forever()

        self.health_reporter.idle.assert_called_once_with()
        assert self.health_reporter.heartbeat.call_count == 2
        assert run_pending.call_count == 2
        assert sleep.call_args_list == [mocker.call(1), mocker.call(1)]

    @pytest.mark.parametrize("service", [ArrService.SONARR, ArrService.RADARR])
    def test_log_to_file_captures_the_initial_scan_for_its_instance(
        self,
        config: Config,
        service: ArrService,
        tmp_path: Path,
        restore_default_logger: None,
        mocker: MockerFixture,
    ) -> None:
        instance = getattr(config, service.value)[0]
        instance.renamarr.enabled = True
        instance.renamarr.log_to_file = True
        instance.renamarr.schedule.enabled = False
        mocker.patch.dict(os.environ, {"LOG_DIR": str(tmp_path), "LOG_LEVEL": "INFO"})
        mocker.patch("pyconfigparser.configparser.get_config", return_value=config)
        self.logging_configurator_factory.return_value = LoggingConfigurator()
        adapter = mocker.Mock(spec=ArrAdapter)
        adapter.list_media_items.return_value = [MediaItem(1, "Item", "/root/Item")]
        adapter.get_file_rename_candidate.return_value = None
        mocker.patch("main.create_arr_adapter", return_value=adapter)

        Main().start()

        output = (tmp_path / service.value / f"{instance.name}.log").read_text(
            encoding="utf-8"
        )
        assert instance.name in output
        assert "Starting Renamarr" in output
        assert "Finished Renamarr successfully" in output

    def test_log_to_file_does_not_configure_sink_when_renamarr_disabled(
        self, config, mocker
    ) -> None:
        config.sonarr[0].renamarr.enabled = False
        config.sonarr[0].renamarr.log_to_file = True
        mocker.patch("pyconfigparser.configparser.get_config").return_value = config
        mocker.patch.object(Job, "do")

        Main().start()

        self.logging_configurator.configure_instance_file.assert_not_called()

    def test_sonarr_renamarr_scan(self, config, mocker) -> None:
        config.sonarr[0].renamarr.enabled = True
        config.sonarr[0].renamarr.analyze_files = True
        config.sonarr[0].renamarr.rename_folders = True
        mocker.patch("pyconfigparser.configparser.get_config").return_value = config
        mocker.patch.object(Job, "do")

        adapter = mocker.Mock(spec=ArrAdapter)
        create_arr_adapter = mocker.patch(
            "main.create_arr_adapter", return_value=adapter
        )
        renamarr = mocker.patch("main.Renamarr")

        Main().start()

        create_arr_adapter.assert_called_once_with(
            service=ArrService.SONARR,
            url=config.sonarr[0].url,
            api_key=config.sonarr[0].api_key,
        )
        renamarr.assert_called_once_with(
            name=config.sonarr[0].name,
            adapter=adapter,
            analyze_files=True,
            rename_folders=True,
            command_polling=config.sonarr[0].renamarr.command_polling,
            tracer=mocker.ANY,
            dry_run=False,
            full_trace=False,
            disabled_instrumentations=frozenset(),
        )
        renamarr.return_value.scan.assert_called_once_with()
        adapter.close.assert_called_once_with()
        self.health_reporter.running_job.assert_called_once_with()

    @pytest.mark.parametrize("failure_source", ["adapter_creation", "scan", "cleanup"])
    def test_unexpected_renamarr_job_failure_is_logged_and_contained(
        self,
        config: Config,
        failure_source: str,
        events: list[EventDict],
        mocker: MockerFixture,
    ) -> None:
        service_config = _service_config(config, "sonarr")
        service_config.renamarr.enabled = True
        service_config.renamarr.hourly_job = True
        mocker.patch("pyconfigparser.configparser.get_config", return_value=config)
        error = RuntimeError(f"{failure_source} failed")
        adapter = mocker.Mock(spec=ArrAdapter)
        create_arr_adapter = mocker.patch(
            "main.create_arr_adapter", return_value=adapter
        )
        renamarr = mocker.patch("main.Renamarr")
        if failure_source == "adapter_creation":
            create_arr_adapter.side_effect = error
        elif failure_source == "scan":
            renamarr.return_value.scan.side_effect = error
        else:
            adapter.close.side_effect = error
        every = mocker.patch("main.schedule.every")

        Main().start()

        [failure] = [event for event in events if event["log_level"] == "error"]
        assert failure["service"] == ArrService.SONARR.value
        assert failure["instance"] == service_config.name
        assert failure["event"] == "Unexpected failure while running Renamarr"
        assert failure["exc_info"]
        expected_close_count = 0 if failure_source == "adapter_creation" else 1
        assert adapter.close.call_count == expected_close_count
        deprecation_warnings = [
            event
            for event in events
            if "renamarr.hourly_job is deprecated" in event["event"]
        ]
        assert len(deprecation_warnings) == 2
        every.assert_called_once_with(
            service_config.renamarr.schedule.interval.total_minutes
        )
        every.return_value.minutes.do.assert_called_once_with(
            mocker.ANY,
            service=ArrService.SONARR,
            config=service_config,
        )

    @pytest.mark.parametrize("service", ["sonarr", "radarr"])
    @pytest.mark.parametrize(("value", "dry_run"), [("TrUe", True), ("FALSE", False)])
    def test_default_renamarr_schedule_runs_immediately_and_hourly(
        self,
        config: Config,
        service: str,
        mocker: MockerFixture,
        value: str,
        dry_run: bool,
    ) -> None:
        mocker.patch.dict(os.environ, RENAMARR_DRY_RUN=value)
        service_config = getattr(config, service)[0]
        arr_service = ArrService(service)
        service_config.renamarr.enabled = True
        assert service_config.renamarr.schedule.enabled is True
        assert service_config.renamarr.schedule.interval.total_minutes == 60
        mocker.patch("pyconfigparser.configparser.get_config").return_value = config
        adapter = mocker.Mock(spec=ArrAdapter)
        create_arr_adapter = mocker.patch(
            "main.create_arr_adapter", return_value=adapter
        )
        renamarr = mocker.patch("main.Renamarr")
        lifecycle = mocker.Mock()
        lifecycle.attach_mock(renamarr.return_value.scan, "scan")
        lifecycle.attach_mock(adapter.close, "close")

        Main().start()

        renamarr.return_value.scan.assert_called_once_with()
        self.logging_configurator.configure_instance_file.assert_not_called()
        jobs = get_jobs()
        assert len(jobs) == 1
        assert jobs[0].interval == 60
        assert jobs[0].unit == "minutes"
        self.scheduler_loop.assert_called_once_with()

        jobs[0].run()

        expected_adapter_call = mocker.call(
            service=arr_service,
            url=service_config.url,
            api_key=service_config.api_key,
        )
        assert create_arr_adapter.call_args_list == [
            expected_adapter_call,
            expected_adapter_call,
        ]
        expected_renamarr_call = mocker.call(
            name=service_config.name,
            adapter=adapter,
            analyze_files=service_config.renamarr.analyze_files,
            rename_folders=service_config.renamarr.rename_folders,
            command_polling=service_config.renamarr.command_polling,
            tracer=mocker.ANY,
            dry_run=dry_run,
            full_trace=False,
            disabled_instrumentations=frozenset(),
        )
        assert renamarr.call_args_list == [
            expected_renamarr_call,
            expected_renamarr_call,
        ]
        assert lifecycle.mock_calls == [
            mocker.call.scan(),
            mocker.call.close(),
            mocker.call.scan(),
            mocker.call.close(),
        ]
        assert self.health_reporter.running_job.call_args_list == [
            mocker.call(),
            mocker.call(),
        ]
        assert self.running_job_context.__enter__.call_args_list == [
            mocker.call(),
            mocker.call(),
        ]
        assert self.running_job_context.__exit__.call_args_list == [
            mocker.call(None, None, None),
            mocker.call(None, None, None),
        ]

    def test_start_runs_every_enabled_instance(
        self, config: Config, mocker: MockerFixture
    ) -> None:
        mocker.patch.dict(os.environ, RENAMARR_DRY_RUN="true")
        enabled_instances = [
            (ArrService.SONARR, _service_config(config, "sonarr")),
            (ArrService.SONARR, _service_config(config, "sonarr", 1)),
            (ArrService.RADARR, _service_config(config, "radarr")),
            (ArrService.RADARR, _service_config(config, "radarr", 1)),
        ]
        for _, instance_config in enabled_instances:
            instance_config.renamarr.enabled = True
            instance_config.renamarr.schedule.enabled = False
        mocker.patch("pyconfigparser.configparser.get_config", return_value=config)
        adapters = [mocker.Mock(spec=ArrAdapter) for _ in enabled_instances]
        create_arr_adapter = mocker.patch(
            "main.create_arr_adapter", side_effect=adapters
        )
        jobs = [mocker.Mock() for _ in enabled_instances]
        renamarr = mocker.patch("main.Renamarr", side_effect=jobs)

        Main().start()

        assert create_arr_adapter.call_args_list == [
            mocker.call(
                service=service,
                url=instance_config.url,
                api_key=instance_config.api_key,
            )
            for service, instance_config in enabled_instances
        ]
        assert renamarr.call_args_list == [
            mocker.call(
                name=instance_config.name,
                adapter=adapter,
                analyze_files=instance_config.renamarr.analyze_files,
                rename_folders=instance_config.renamarr.rename_folders,
                command_polling=instance_config.renamarr.command_polling,
                tracer=mocker.ANY,
                dry_run=True,
                full_trace=False,
                disabled_instrumentations=frozenset(),
            )
            for (_, instance_config), adapter in zip(
                enabled_instances, adapters, strict=True
            )
        ]
        for job, adapter in zip(jobs, adapters, strict=True):
            job.scan.assert_called_once_with()
            adapter.close.assert_called_once_with()
        self.scheduler_loop.assert_not_called()

    def test_external_cron_does_not_disable_explicit_renamarr_schedule(
        self, config: Config, mocker: MockerFixture
    ) -> None:
        service_config = _service_config(config, "radarr")
        service_config.renamarr.enabled = True
        service_config.renamarr.schedule.enabled = True
        mocker.patch.dict(os.environ, {"EXTERNAL_CRON": "TRUE"})
        mocker.patch("pyconfigparser.configparser.get_config").return_value = config
        renamarr = mocker.patch("main.Renamarr")
        mocker.patch("main.create_arr_adapter")

        Main().start()

        renamarr.return_value.scan.assert_called_once_with()
        jobs = get_jobs()
        assert len(jobs) == 1
        assert jobs[0].interval == 60
        assert jobs[0].unit == "minutes"
        self.scheduler_loop.assert_called_once_with()

    @pytest.mark.parametrize("service", ["sonarr", "radarr"])
    def test_deprecated_hourly_job_warns_before_and_after_renamarr_job(
        self, config, service: str, events: list[EventDict], mocker
    ) -> None:
        service_config = getattr(config, service)[0]
        service_config.renamarr.enabled = True
        service_config.renamarr.hourly_job = True
        mocker.patch("pyconfigparser.configparser.get_config").return_value = config
        mocker.patch.object(Job, "do")
        mocker.patch("main.create_arr_adapter")
        renamarr = mocker.patch("main.Renamarr")
        warning_message = (
            "renamarr.hourly_job is deprecated; use renamarr.schedule.enabled "
            "instead. Remove renamarr.hourly_job after migrating the schedule "
            "configuration."
        )
        renamarr.return_value.scan.side_effect = lambda: events.append(
            {"event": "scan"}
        )

        Main().start()

        renamarr.return_value.scan.assert_called_once_with()
        assert [
            event["event"]
            for event in events
            if event["event"] in (warning_message, "scan")
        ] == [warning_message, "scan", warning_message]

    def test_config_file_not_found_error(self, events: list[EventDict], mocker) -> None:
        exception = ConfigFileNotFoundError("BOOM!")
        mocker.patch("pyconfigparser.configparser.get_config").side_effect = exception

        with pytest.raises(SystemExit) as excinfo:
            Main().start()

        assert excinfo.value.code == 1
        assert events[0]["event"].startswith("Unable to locate config file")
        assert events[0]["error"] == str(exception)

    def test_config_dir_not_found_error(
        self, tmp_path, events: list[EventDict], mocker
    ) -> None:
        missing_config_dir = tmp_path / "missing-config-dir"
        os.environ["CONFIG_DIR"] = str(missing_config_dir)
        get_config = mocker.patch("pyconfigparser.configparser.get_config")

        try:
            with pytest.raises(SystemExit) as excinfo:
                Main().start()
        finally:
            del os.environ["CONFIG_DIR"]

        get_config.assert_not_called()
        assert events[0]["event"].startswith("Unable to access config directory")
        assert events[0]["config_dir"] == str(missing_config_dir)
        assert str(missing_config_dir) in events[0]["error"]
        assert excinfo.value.code == 1

    def test_radarr_renamarr_scan(self, config, mocker) -> None:
        config.radarr[0].renamarr.enabled = True

        mocker.patch("pyconfigparser.configparser.get_config").return_value = config
        mocker.patch.object(Job, "do")

        adapter = mocker.Mock(spec=ArrAdapter)
        create_arr_adapter = mocker.patch(
            "main.create_arr_adapter", return_value=adapter
        )
        renamarr = mocker.patch("main.Renamarr")

        Main().start()

        create_arr_adapter.assert_called_once_with(
            service=ArrService.RADARR,
            url=config.radarr[0].url,
            api_key=config.radarr[0].api_key,
        )
        renamarr.assert_called_once_with(
            name=config.radarr[0].name,
            adapter=adapter,
            analyze_files=config.radarr[0].renamarr.analyze_files,
            rename_folders=config.radarr[0].renamarr.rename_folders,
            command_polling=config.radarr[0].renamarr.command_polling,
            tracer=mocker.ANY,
            dry_run=False,
            full_trace=False,
            disabled_instrumentations=frozenset(),
        )
        renamarr.return_value.scan.assert_called_once_with()
        adapter.close.assert_called_once_with()
        self.health_reporter.running_job.assert_called_once_with()

    def test_radarr_renamarr_rename_folders_defaults_false(self, config) -> None:
        assert config.radarr[0].renamarr.rename_folders is False

    def test_radarr_renamarr_passes_rename_folders(self, config, mocker) -> None:
        config.radarr[0].renamarr.enabled = True
        config.radarr[0].renamarr.analyze_files = True
        config.radarr[0].renamarr.rename_folders = True

        mocker.patch("pyconfigparser.configparser.get_config").return_value = config
        mocker.patch.object(Job, "do")
        adapter = mocker.Mock(spec=ArrAdapter)
        mocker.patch("main.create_arr_adapter", return_value=adapter)
        renamarr = mocker.patch("main.Renamarr")

        Main().start()

        renamarr.assert_called_once_with(
            name=config.radarr[0].name,
            adapter=adapter,
            analyze_files=True,
            rename_folders=True,
            command_polling=config.radarr[0].renamarr.command_polling,
            tracer=mocker.ANY,
            dry_run=False,
            full_trace=False,
            disabled_instrumentations=frozenset(),
        )
        renamarr.return_value.scan.assert_called_once_with()
        adapter.close.assert_called_once_with()

    @pytest.mark.parametrize("service", ["sonarr", "radarr"])
    def test_disabled_renamarr_schedule_runs_once(
        self, config, service, mocker
    ) -> None:
        service_config = getattr(config, service)[0]
        service_config.renamarr.enabled = True
        service_config.renamarr.schedule.enabled = False
        mocker.patch("pyconfigparser.configparser.get_config").return_value = config
        mocker.patch("main.create_arr_adapter")
        renamarr = mocker.patch("main.Renamarr")

        Main().start()

        renamarr.return_value.scan.assert_called_once_with()
        assert get_jobs() == []
        self.scheduler_loop.assert_not_called()
        self.health_reporter.idle.assert_not_called()

    def test_recurring_jobs_run_their_own_instances_at_configured_intervals(
        self, config: Config, mocker: MockerFixture
    ) -> None:
        shows = _service_config(config, "sonarr")
        movies = _service_config(config, "radarr")
        shows.renamarr.enabled = movies.renamarr.enabled = True
        shows.renamarr.schedule.interval = Interval(days=0, hours=0, minutes=15)
        movies.renamarr.schedule.interval = Interval(days=1, hours=1, minutes=4)
        mocker.patch("pyconfigparser.configparser.get_config", return_value=config)
        create_adapter = mocker.patch("main.create_arr_adapter")
        renamarr = mocker.patch("main.Renamarr")

        Main().start()

        assert [call.kwargs["name"] for call in renamarr.call_args_list] == [
            shows.name,
            movies.name,
        ]
        assert renamarr.return_value.scan.call_count == 2
        jobs = sorted(get_jobs(), key=lambda job: job.interval)
        assert [(job.interval, job.unit) for job in jobs] == [
            (15, "minutes"),
            (1504, "minutes"),
        ]
        self.scheduler_loop.assert_called_once_with()
        for job, service, instance in zip(
            jobs, (ArrService.SONARR, ArrService.RADARR), (shows, movies), strict=True
        ):
            create_adapter.reset_mock()
            renamarr.reset_mock()
            job.run()
            create_adapter.assert_called_once_with(
                service=service, url=instance.url, api_key=instance.api_key
            )
            assert renamarr.call_args.kwargs["name"] == instance.name
            renamarr.return_value.scan.assert_called_once_with()
            create_adapter.return_value.close.assert_called_once_with()
