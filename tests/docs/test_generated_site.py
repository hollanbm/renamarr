import json
import os
import re
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit
from xml.etree import ElementTree

import pytest
from bs4 import BeautifulSoup

ROOT = "/renamarr/docs/"
PREVIEW = ROOT + "main/"
ORIGIN = "https://hollanbm.github.io"


@pytest.fixture(scope="module")
def pages(project: Path, routes: list[str]) -> dict[str, BeautifulSoup]:
    assert ROOT in routes and PREVIEW in routes
    return {
        route: BeautifulSoup(
            (project.parent / route.lstrip("/") / "index.html").read_text(),
            "html.parser",
        )
        for route in routes
    }


def test_all_internal_targets_and_anchors_exist(
    project: Path, pages: dict[str, BeautifulSoup]
) -> None:
    ids = {
        route: {tag["id"] for tag in soup.select("[id]")}
        for route, soup in pages.items()
    }
    for route, soup in pages.items():
        for tag in soup.select("[href], [src]"):
            ref = str(tag.get("href", tag.get("src")))
            url = urlsplit(urljoin(ORIGIN + route, ref))
            if url.netloc != "hollanbm.github.io" or url.scheme != "https":
                continue
            path = unquote(url.path)
            assert path.startswith(ROOT), (route, ref)
            if path in pages:
                if url.fragment:
                    assert unquote(url.fragment) in ids[path], (route, ref)
            else:
                target = project.parent / path.lstrip("/")
                assert target.is_file() or (target / "index.html").is_file(), (
                    route,
                    ref,
                )


def test_legacy_and_latest_tag_redirects_resolve_in_one_hop(
    project: Path, routes: list[str]
) -> None:
    aliases = {project: ROOT, project / "preview": PREVIEW}
    if version := os.getenv("RELEASE_VERSION"):
        aliases[project / "docs/archive" / version] = ROOT
    for directory, channel in aliases.items():
        for target in routes:
            if _channel(target) != channel:
                continue
            index = directory / target.removeprefix(channel) / "index.html"
            page = BeautifulSoup(index.read_text(), "html.parser")
            assert page.select_one(f'link[rel="canonical"][href="{ORIGIN}{target}"]'), (
                index
            )
            assert page.select_one(
                f'meta[http-equiv="refresh"][content="0; url={target}"]'
            ), index


def test_every_switch_points_to_the_matching_page_or_home(
    pages: dict[str, BeautifulSoup],
) -> None:
    channels = {_channel(route) for route in pages}
    for route, soup in pages.items():
        current = _channel(route)
        versions = soup.select(".versions nav a")
        assert versions[-1]["href"] == ROOT + "archive/"
        assert {_channel(str(link["href"])) for link in versions[:-1]} == channels
        for link in versions[:-1]:
            other = _channel(str(link["href"]))
            target = other + route.removeprefix(current)
            assert link["href"] == (target if target in pages else other), route
            assert link.has_attr("aria-current") == (other == current)


def _channel(route: str) -> str:
    if route.startswith(PREVIEW):
        return PREVIEW
    if match := re.match(r"/renamarr/docs/archive/[^/]+/", route):
        return match[0]
    return ROOT


def test_every_page_has_channel_metadata(pages: dict[str, BeautifulSoup]) -> None:
    for route, soup in pages.items():
        noindex = _channel(route) != ROOT
        assert [tag["href"] for tag in soup.select('link[rel="canonical"]')] == [
            ORIGIN + route
        ], route
        assert (
            bool(soup.select('meta[name="robots"][content*="noindex"]')) == noindex
        ), route


def test_navigation_sitemap_and_search_cover_all_versions(
    project: Path, pages: dict[str, BeautifulSoup]
) -> None:
    for channel in sorted({_channel(route) for route in pages}):
        _check_navigation_and_sitemap(project, pages, channel)
        _check_search_index(project, pages, channel)


def _check_navigation_and_sitemap(
    project: Path, pages: dict[str, BeautifulSoup], channel: str
) -> None:
    nav = pages[channel].select(
        'nav[aria-label="Navigation"] a.md-nav__link[href]:not([href^="#"])'
    )
    order = [urljoin(channel, str(link["href"])) for link in nav]
    expected = {route for route in pages if _channel(route) == channel}
    assert set(order) == expected
    sitemap = ElementTree.parse(project.parent / channel.lstrip("/") / "sitemap.xml")
    assert {loc.text for loc in sitemap.findall(".//{*}loc")} == {
        ORIGIN + route for route in expected
    }
    for index, route in enumerate(order):
        for direction, position in (("prev", index - 1), ("next", index + 1)):
            links = pages[route].select(f"footer a.md-footer__link--{direction}")
            assert [urljoin(route, str(a["href"])) for a in links] == (
                [order[position]] if 0 <= position < len(order) else []
            ), (route, direction)


def _check_search_index(
    project: Path, pages: dict[str, BeautifulSoup], channel: str
) -> None:
    items = json.loads(
        (project.parent / channel.lstrip("/") / "search.json").read_text()
    )["items"]
    entries = {urljoin(channel, item["location"]): item for item in items}
    for route, soup in pages.items():
        if _channel(route) != channel:
            continue
        article = soup.select_one("article")
        assert article, route
        for heading in article.select(":is(h1,h2,h3,h4,h5,h6)[id]"):
            location = route if heading.name == "h1" else f"{route}#{heading['id']}"
            assert location in entries, location
            entry = entries.pop(location)
            assert entry["title"] == heading.get_text().removesuffix("¶"), location
            text = BeautifulSoup(entry["text"], "html.parser").get_text(" ")
            content = []
            for sibling in heading.find_next_siblings():
                if sibling.name in ("h1", "h2", "h3", "h4", "h5", "h6"):
                    break
                content.append(sibling.get_text(" "))
            assert re.findall(r"\w+", text) == re.findall(r"\w+", " ".join(content)), (
                location
            )
    assert not entries.keys()
