import os
import re
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from shutil import copytree
from threading import Thread

import pytest
from playwright.sync_api import Page


@pytest.fixture(scope="session")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    project = tmp_path_factory.mktemp("pages") / "renamarr"
    if artifact := os.getenv("DOCS_SITE"):
        project.symlink_to(Path(artifact).resolve(), target_is_directory=True)
    else:
        copytree("site/release", project)
        copytree("site/preview", project / "preview")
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


@pytest.fixture(params=["/renamarr/", "/renamarr/preview/"], ids=["release", "preview"])
def channel(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture(scope="session")
def routes(project: Path) -> list[str]:
    return sorted(
        f"/{file.relative_to(project.parent).as_posix().removesuffix('index.html')}"
        for file in project.rglob("index.html")
    )
