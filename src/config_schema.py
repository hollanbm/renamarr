from schema import And, Optional, Schema, Use

from interval import Interval
from renamarr.models.command import CommandPollingSettings

NON_NEGATIVE_INTEGER = And(
    lambda value: type(value) is int,
    lambda value: value >= 0,
)
POSITIVE_INTEGER = And(
    lambda value: type(value) is int,
    lambda value: value > 0,
)

INTERVAL_SCHEMA = {
    Optional("days", default=0): NON_NEGATIVE_INTEGER,
    Optional("hours", default=0): NON_NEGATIVE_INTEGER,
    Optional("minutes", default=0): NON_NEGATIVE_INTEGER,
}

DEFAULT_INTERVAL = Interval(days=0, hours=1, minutes=0)
DEFAULT_SCHEDULE: dict[str, object] = {
    "enabled": True,
    "interval": DEFAULT_INTERVAL,
}
MAX_INTERVAL_DAYS: int = 30

DEFAULT_COMMAND_POLLING = CommandPollingSettings()
COMMAND_POLLING_SCHEMA = And(
    {
        Optional(
            "timeout_seconds", default=DEFAULT_COMMAND_POLLING.timeout_seconds
        ): POSITIVE_INTEGER,
        Optional(
            "check_interval_seconds",
            default=DEFAULT_COMMAND_POLLING.check_interval_seconds,
        ): POSITIVE_INTEGER,
    },
    And(
        lambda value: value["check_interval_seconds"] <= value["timeout_seconds"],
        error=(
            "renamarr.command_polling.check_interval_seconds must not exceed "
            "timeout_seconds"
        ),
    ),
    Use(lambda value: CommandPollingSettings(**value)),
)


def _migrate_hourly_job(renamarr_config: object) -> object:
    """Map the deprecated hourly job option to the replacement schedule option.

    The deprecated field is retained for runtime warnings. Its value supplies
    ``schedule.enabled`` only when the replacement option is not explicitly set.
    """
    if not isinstance(renamarr_config, dict) or "hourly_job" not in renamarr_config:
        return renamarr_config

    migrated_config = renamarr_config.copy()
    hourly_job = migrated_config["hourly_job"]
    if "schedule" not in migrated_config:
        migrated_config["schedule"] = {"enabled": hourly_job}
    elif (
        isinstance(schedule := migrated_config["schedule"], dict)
        and "enabled" not in schedule
    ):
        migrated_config["schedule"] = schedule | {"enabled": hourly_job}
    return migrated_config


SCHEDULE_SCHEMA = And(
    {
        Optional("enabled", default=True): bool,
        Optional("interval", default=DEFAULT_INTERVAL): And(
            dict,
            Use(lambda value: value or {"hours": 1}),
            INTERVAL_SCHEMA,
            Use(
                lambda value: Interval(
                    days=value["days"],
                    hours=value["hours"],
                    minutes=value["minutes"],
                )
            ),
        ),
    },
    And(
        lambda value: not value["enabled"] or value["interval"].total_minutes > 0,
        error="renamarr.schedule.interval must be greater than zero when scheduling is enabled",
    ),
    And(
        lambda value: value["interval"].total_minutes <= MAX_INTERVAL_DAYS * 1440,
        error=f"renamarr.schedule.interval must not exceed {MAX_INTERVAL_DAYS} days",
    ),
)


def _renamarr_defaults() -> dict[str, object]:
    return {
        "enabled": False,
        "analyze_files": False,
        "rename_folders": False,
        "log_to_file": False,
        "schedule": dict(DEFAULT_SCHEDULE),
        "command_polling": DEFAULT_COMMAND_POLLING,
    }


RENAMARR_SCHEMA = And(
    Use(_migrate_hourly_job),
    Schema(
        {
            Optional("enabled", default=False): bool,
            Optional("hourly_job"): bool,
            Optional("analyze_files", default=False): bool,
            Optional("rename_folders", default=False): bool,
            Optional("log_to_file", default=False): bool,
            Optional(
                "schedule", default=lambda: dict(DEFAULT_SCHEDULE)
            ): SCHEDULE_SCHEMA,
            Optional(
                "command_polling",
                default=DEFAULT_COMMAND_POLLING,
            ): COMMAND_POLLING_SCHEMA,
        },
        ignore_extra_keys=True,
    ),
)


def _service_schema(service: str) -> And:
    instance = And(
        {
            "name": And(
                lambda s: s is not None,
                Use(str),
                lambda s: len(s) > 0,
                error=f"{service}[].name is a required field",
            ),
            "url": And(
                lambda s: s is not None,
                Use(str),
                lambda s: len(s) > 0,
                error=f"{service}[].url is a required field",
            ),
            Optional("api_key"): And(
                lambda s: s is not None,
                Use(str),
                lambda s: s.strip(),
                error=f"{service}[].api_key must not be blank",
            ),
            Optional("api_key_file"): And(
                str,
                lambda s: s.strip(),
                error=f"{service}[].api_key_file must be a non-empty path",
            ),
            Optional("renamarr", default=_renamarr_defaults): RENAMARR_SCHEMA,
        },
        And(
            lambda value: ("api_key" in value) != ("api_key_file" in value),
            error=f"{service}[] requires exactly one of api_key or api_key_file",
        ),
        ignore_extra_keys=True,
    )
    return And(
        lambda n: len(n),
        [instance],
    )


CONFIG_SCHEMA = {
    Optional("sonarr", default=[]): _service_schema("sonarr"),
    Optional("radarr", default=[]): _service_schema("radarr"),
}
