import logging
import os
from collections.abc import Iterator

import pytest
import structlog
from pyconfigparser import configparser
from pytest_mock import MockerFixture
from structlog.contextvars import merge_contextvars
from structlog.testing import capture_logs
from structlog.typing import EventDict

configparser.hold_an_instance = False


@pytest.fixture(autouse=True)
def isolate_telemetry(mocker: MockerFixture) -> None:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("OTEL_", "RENAMARR_TRACE_"))
        and key != "RENAMARR_DRY_RUN"
    }
    mocker.patch.dict(os.environ, env, clear=True)


@pytest.fixture
def events() -> Iterator[list[EventDict]]:
    with capture_logs(processors=[merge_contextvars]) as captured:
        yield captured


@pytest.fixture
def restore_default_logger() -> Iterator[None]:
    logger = logging.getLogger("renamarr")
    level, propagate = logger.level, logger.propagate
    logger_class = logging.getLoggerClass()
    yield
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()
    logger.setLevel(level)
    logger.propagate = propagate
    logging.setLoggerClass(logger_class)
    structlog.reset_defaults()
