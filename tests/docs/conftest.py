import os
import re
from collections.abc import Iterator
from functools import cache, partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from itertools import batched
from pathlib import Path
from threading import Thread

import pytest
from playwright.sync_api import Page

from scripts.docs_site import ROOT, assemble


@pytest.fixture(scope="session")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    project = tmp_path_factory.mktemp("pages") / "renamarr"
    if artifact := os.getenv("DOCS_SITE"):
        project.symlink_to(Path(artifact).resolve(), target_is_directory=True)
    else:
        assemble(project, Path("site/release"), Path("site/preview"), {}, "")
    return project


@pytest.fixture(scope="session")
def base_url(project: Path) -> Iterator[str]:
    class PagesHandler(SimpleHTTPRequestHandler):
        error_message_format = (project / "404.html").read_text().replace("%", "%%")

    handler = partial(PagesHandler, directory=project.parent)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def checked_page(page: Page, base_url: str) -> Iterator[Page]:
    errors: list[str] = []
    page.route(
        re.compile(rf"^(?!{re.escape(base_url)}/)https?://"),
        lambda route: route.abort(),
    )
    page.on("pageerror", lambda error: errors.append(str(error)))
    yield page
    assert not errors, errors


@pytest.fixture(
    params=["/renamarr/docs/", "/renamarr/docs/main/"], ids=["release", "preview"]
)
def channel(request: pytest.FixtureRequest) -> str:
    return request.param


@cache
def _routes() -> list[str]:
    if artifact := os.getenv("DOCS_SITE"):
        sites = {Path(artifact) / "docs": ROOT}
    else:
        sites = {Path("site/release"): ROOT, Path("site/preview"): ROOT + "main/"}
    return sorted(
        prefix + file.relative_to(site).as_posix().removesuffix("index.html")
        for site, prefix in sites.items()
        for file in site.rglob("index.html")
        if 'http-equiv="refresh"' not in file.read_text()
    )


@pytest.fixture(scope="session")
def routes() -> list[str]:
    return _routes()


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--full-archive",
        action="store_true",
        help="Include historical pages in exhaustive layout and accessibility checks.",
    )


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "route_batch" in metafunc.fixturenames:
        full = metafunc.config.getoption("--full-archive")
        routes = [
            path
            for path in _routes()
            if full or not re.match(rf"{ROOT}archive/[^/]+/", path)
        ]
        metafunc.parametrize(
            "route_batch",
            [
                pytest.param(batch, id=f"pages-{n}")
                for n, batch in enumerate(batched(routes, 10), 1)
            ],
        )
    if "archive_channel" in metafunc.fixturenames:
        archives = [
            path for path in _routes() if re.fullmatch(rf"{ROOT}archive/[^/]+/", path)
        ]
        metafunc.parametrize("archive_channel", archives)
