import os
import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.usefixtures("checked_page")


@pytest.mark.parametrize(
    ("path", "heading"), [("", "Renamarr"), ("configuration/api-keys/", "API keys")]
)
def test_switching_channels_preserves_page_and_indexing_policy(
    page: Page, path: str, heading: str
) -> None:
    page.goto(f"/renamarr/{path}")
    canonical = page.locator('link[rel="canonical"]')
    robots = page.locator('meta[name="robots"]')
    banner = page.get_by_role("complementary")
    expect(banner).to_contain_text(re.compile(r"Release · \S+"))
    expect(canonical).to_have_attribute(
        "href", f"https://hollanbm.github.io/renamarr/{path}"
    )
    expect(robots).to_have_count(0)

    banner.get_by_role("link", name="View preview").click()
    expect(page).to_have_url(f"/renamarr/preview/{path}")
    expect(banner).to_contain_text(re.compile(r"Preview · [0-9a-f]+"))
    expect(banner).to_contain_text("unreleased")
    expect(robots).to_have_attribute("content", "noindex")
    expect(canonical).to_have_attribute(
        "href", f"https://hollanbm.github.io/renamarr/preview/{path}"
    )

    banner.get_by_role("link", name="View release").click()
    expect(page).to_have_url(f"/renamarr/{path}")
    expect(page.get_by_role("heading", level=1, name=heading)).to_be_visible()


def test_search_loads_its_own_index_and_opens_a_result(
    page: Page, channel: str
) -> None:
    with page.expect_response(f"{channel}search.json") as index:
        page.goto(channel)
        page.get_by_role("button", name="Search").click()
        page.get_by_role("combobox", name="Search").fill("command polling")
    assert index.value.ok
    page.get_by_role(
        "option", name=re.compile("Command polling", re.IGNORECASE)
    ).first.click()
    expect(page).to_have_url(
        re.compile(rf"{channel}configuration/command-polling/(?:\?.*)?$")
    )
    expect(page.get_by_role("heading", level=1).locator("mark")).to_have_text(
        "Command polling"
    )


def test_mobile_menu_opens_an_installation_guide(page: Page, channel: str) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(channel)
    page.locator('header label[for="__drawer"]').click()
    page.get_by_text("Getting started", exact=True).first.click()
    page.get_by_role("link", name="Install with Docker Compose", exact=True).click()
    expect(page).to_have_url(f"{channel}getting-started/installation/")
    expect(
        page.get_by_role("heading", level=1, name="Install with Docker Compose")
    ).to_be_visible()


@pytest.mark.parametrize(
    ("guide", "folder"),
    [("installation", ""), ("external-scheduler", "external-scheduler")],
)
@pytest.mark.only_browser("chromium")
def test_guide_copies_exact_configuration_and_compose_examples(
    page: Page, channel: str, guide: str, folder: str
) -> None:
    examples = Path("example")
    if channel == "/renamarr/":
        examples = Path(os.getenv("DOCS_RELEASE_EXAMPLES", "example"))
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.goto(f"{channel}getting-started/{guide}/")
    for index, name in enumerate(("config.yml.example", "docker-compose.yml")):
        expected = (examples / folder / name).read_text().strip()
        code = page.locator("article pre code").nth(index)
        assert code.inner_text().strip() == expected
        code.hover()
        page.get_by_role("button", name="Copy to clipboard").nth(index).click()
        page.wait_for_function(
            "async text => (await navigator.clipboard.readText()).trim() === text",
            arg=expected,
        )


def test_dark_mode_persists_across_navigation(page: Page) -> None:
    page.emulate_media(color_scheme="light")
    page.goto("/renamarr/")
    page.get_by_title("Switch to dark mode").click()
    expect(page.locator("body")).to_have_attribute("data-md-color-scheme", "slate")
    page.get_by_role("link", name="Configure instances").click()
    expect(page).to_have_url("/renamarr/configuration/instances/")
    expect(page.get_by_title("Switch to light mode")).to_be_visible()
    expect(page.locator("body")).to_have_attribute("data-md-color-scheme", "slate")
