import os
import signal
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from sys import exit
from time import sleep
from types import FrameType
from typing import NoReturn, Protocol

import schedule
from dotenv import load_dotenv
from opentelemetry.context import Context
from opentelemetry.trace import Tracer
from pyconfigparser import ConfigError, ConfigFileNotFoundError, configparser
from schema import SchemaError
from structlog.contextvars import bound_contextvars
from structlog.stdlib import get_logger

from config_schema import CONFIG_SCHEMA
from interval import Interval
from renamarr.adapter_factory import ArrService, create_arr_adapter
from renamarr.healthcheck.health_reporter import HealthReporter
from renamarr.logging_config import LoggingConfigurator
from renamarr.models.command import CommandPollingSettings
from renamarr.renamarr import Renamarr
from renamarr.telemetry.configuration import TelemetrySettings, telemetry
from renamarr.telemetry.fields import arr_api_key, redact
from renamarr.telemetry.http import arr_destination
from renamarr.telemetry.tracing import mark_exception, record_scan

logger = get_logger("renamarr.main")

_DEPRECATED_HOURLY_JOB_WARNING: str = (
    "renamarr.hourly_job is deprecated; use renamarr.schedule.enabled instead. "
    "Remove renamarr.hourly_job after migrating the schedule configuration."
)


class _ScheduleConfig(Protocol):
    enabled: bool
    interval: Interval


class _RenamarrConfig(Protocol):
    enabled: bool
    analyze_files: bool
    rename_folders: bool
    log_to_file: bool
    schedule: _ScheduleConfig
    command_polling: CommandPollingSettings


class _ArrInstanceConfig(Protocol):
    name: str
    url: str
    api_key: str
    renamarr: _RenamarrConfig


def _config_error_detail(exc: ConfigError) -> str:
    # Parser diagnostics can include entire YAML lines or instance dictionaries.
    match exc.args:
        case (_, SchemaError() as error):
            return next(filter(None, error.errors), "Schema validation failed.")
        case (str(message),) if message.startswith("Environment variable "):
            return message
        case _:
            return "Check the config file syntax."


def _resolve_api_key(config: _ArrInstanceConfig, config_dir: Path) -> str:
    key_file: str | None = getattr(config, "api_key_file", None)
    if key_file is not None:
        path = config_dir / key_file
        key = path.read_text(encoding="utf-8").strip()
    else:
        key = config.api_key
    if not key.strip() or "\n" in key or "\r" in key:
        raise ValueError("Expected a non-empty, single-line API key.")
    return key


class Main:
    """
    This class handles config parsing, and job scheduling
    """

    def __init__(self) -> None:
        load_dotenv(".env.local")
        dry_run = os.getenv("RENAMARR_DRY_RUN", "false").lower()
        if dry_run not in {"true", "false"}:
            raise SystemExit("RENAMARR_DRY_RUN must be true or false")
        self._dry_run = dry_run == "true"
        self._health_reporter = HealthReporter()
        self._logging_configurator = LoggingConfigurator()
        self._settings = TelemetrySettings.from_environment()
        self._logging_configurator.configure_stdout(correlate=self._settings.traces)
        self._tracer: Tracer

    def __renamarr_job(self, service: ArrService, config: _ArrInstanceConfig) -> None:
        with (
            self._health_reporter.running_job(),
            bound_contextvars(service=service.value, instance=config.name),
            arr_destination.set(config.url),
            arr_api_key.set(config.api_key),
            self._tracer.start_as_current_span(
                "renamarr.scan",
                context=Context(),
                attributes={
                    "renamarr.service": service.value,
                    "renamarr.instance": redact(config.name),
                    "renamarr.dry_run": self._dry_run,
                },
                record_exception=False,
                set_status_on_exception=False,
            ) as span,
        ):
            uses_deprecated_hourly_job = hasattr(config.renamarr, "hourly_job")
            if uses_deprecated_hourly_job:
                logger.warning(_DEPRECATED_HOURLY_JOB_WARNING)
            try:
                adapter = create_arr_adapter(
                    service=service,
                    url=config.url,
                    api_key=config.api_key,
                )
                try:
                    result = Renamarr(
                        name=config.name,
                        adapter=adapter,
                        dry_run=self._dry_run,
                        analyze_files=config.renamarr.analyze_files,
                        rename_folders=config.renamarr.rename_folders,
                        command_polling=config.renamarr.command_polling,
                        tracer=self._tracer,
                        full_trace=self._settings.full_trace,
                        disabled_instrumentations=self._settings.disabled_instrumentations,
                    ).scan()
                    record_scan(span, result)
                finally:
                    adapter.close()
            except Exception as error:
                mark_exception(span, error)
                logger.exception("Unexpected failure while running Renamarr")
            finally:
                if uses_deprecated_hourly_job:
                    logger.warning(_DEPRECATED_HOURLY_JOB_WARNING)

    def __schedule_renamarr(
        self, service: ArrService, config: _ArrInstanceConfig
    ) -> None:
        self.__renamarr_job(service, config)

        if config.renamarr.schedule.enabled:
            schedule.every(config.renamarr.schedule.interval.total_minutes).minutes.do(
                self.__renamarr_job, service=service, config=config
            )

    def _run_scheduler_forever(self) -> NoReturn:
        self._health_reporter.idle()
        while True:
            self._health_reporter.heartbeat()
            schedule.run_pending()
            sleep(1)

    def start(self) -> None:
        """Run one-shot or scheduled jobs within the telemetry lifetime."""
        with telemetry(self._settings) as tracer:
            self._tracer = tracer
            self._start()

    def _start(self) -> None:
        config_dir = os.getenv("CONFIG_DIR", "/")
        try:
            with set_directory(config_dir):
                config = configparser.get_config(CONFIG_SCHEMA)
        except OSError as exc:
            logger.error(
                "Unable to access config directory. Check volume mounts or set CONFIG_DIR.",
                config_dir=config_dir,
                error=str(exc),
            )
            exit(1)
        except ConfigFileNotFoundError as exc:
            logger.error(
                "Unable to locate config file. Check volume mounts or set CONFIG_DIR. The default config directory is /config/.",
                error=str(exc),
            )
            exit(1)
        except ConfigError as exc:
            logger.error(
                "Unable to parse config file. See https://github.com/hollanbm/renamarr/blob/main/example/config.yml.example",
                detail=_config_error_detail(exc),
            )
            exit(1)

        service_configs = (
            (ArrService.SONARR, config.sonarr),
            (ArrService.RADARR, config.radarr),
        )
        config_directory = Path(config_dir) / "config"
        for service, configs in service_configs:
            for index, instance in enumerate(configs):
                try:
                    instance.api_key = _resolve_api_key(instance, config_directory)
                except OSError, ValueError:
                    logger.error(
                        "Invalid API key. Check api_key or supply a readable UTF-8 "
                        "api_key_file with one non-empty key.",
                        service=service.value,
                        config_entry=f"{service.value}[{index}]",
                    )
                    exit(1)

        for service, configs in service_configs:
            instance_config: _ArrInstanceConfig
            for instance_config in configs:
                with (
                    arr_api_key.set(instance_config.api_key),
                    bound_contextvars(
                        service=service.value, instance=instance_config.name
                    ),
                ):
                    if not instance_config.renamarr.enabled:
                        logger.warning(
                            "Possible config error? -- No jobs configured for current instance"
                        )
                        logger.warning(
                            "Please see example config for comparison -- https://github.com/hollanbm/renamarr/blob/main/example/config.yml.example"
                        )
                        continue
                    if instance_config.renamarr.log_to_file:
                        self._logging_configurator.configure_instance_file(
                            service.value, instance_config.name
                        )
                self.__schedule_renamarr(service, instance_config)

        if schedule.get_jobs():
            self._run_scheduler_forever()


@contextmanager
def set_directory(path: str) -> Generator[None]:
    """Temporarily change the process working directory.

    Restore the original working directory when the context exits.

    Args:
        path: Directory to use as the working directory within the context.
    """
    oldpwd = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(oldpwd)


def _terminate(signum: int, _frame: FrameType | None) -> NoReturn:
    raise SystemExit(128 + signum)


def run() -> None:
    """Let container termination unwind the active job and flush telemetry."""
    signal.signal(signal.SIGTERM, _terminate)
    signal.signal(signal.SIGINT, _terminate)
    Main().start()


if __name__ == "__main__":  # pragma: no cover
    run()
