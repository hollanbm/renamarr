import os
from collections.abc import Iterator

import pytest

from scripts import weaver_live_check as live

_LIVE = os.getenv("RENAMARR_WEAVER_LIVE") == "1"
_DELIVERIES = pytest.StashKey[live.Captures]()


@pytest.fixture(scope="session")
def deliveries(request: pytest.FixtureRequest) -> live.Captures | None:
    if _LIVE:
        return request.session.stash.setdefault(_DELIVERIES, live.Captures())
    return None


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_sessionfinish(session: pytest.Session) -> Iterator[None]:
    """Replay only after pytest has accounted for the final teardown."""
    yield
    if _LIVE and session.exitstatus == pytest.ExitCode.OK:
        try:
            live.check(session.stash.get(_DELIVERIES, live.Captures()))
        except SystemExit as error:
            pytest.exit(str(error), returncode=1)
