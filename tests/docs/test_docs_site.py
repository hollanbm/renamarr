import os
import re
import sys
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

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
    page.locator("header button, header label", has_text="Navigation").click()
    page.get_by_text("Getting started", exact=True).first.click()
    page.get_by_role("link", name="Install with Docker Compose", exact=True).click()
    expect(page).to_have_url(f"{channel}getting-started/installation/")
    expect(
        page.get_by_role("heading", level=1, name="Install with Docker Compose")
    ).to_be_visible()


def test_mobile_table_can_scroll_to_the_last_column(page: Page, channel: str) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{channel}configuration/instances/")
    table = page.get_by_role("table").first
    field = table.get_by_role("columnheader", name="Field")
    purpose = table.get_by_role("columnheader", name="Purpose")
    expect(field).to_be_in_viewport(ratio=0.95)
    field.hover()
    page.mouse.wheel(600, 0)
    expect(purpose).to_be_in_viewport(ratio=0.95)
    assert page.evaluate("window.scrollX") == 0


@pytest.mark.parametrize(
    "folder", ["", "external-scheduler", "file-logging", "docker-secrets"]
)
@pytest.mark.only_browser("chromium")
def test_guide_copies_exact_configuration_and_compose_examples(
    page: Page, channel: str, folder: str, routes: list[str]
) -> None:
    examples = Path("example")
    guide = f"examples/{folder}" if folder else "getting-started/installation"
    if channel == "/renamarr/":
        examples = Path(os.getenv("DOCS_RELEASE_EXAMPLES", "example"))
        if f"{channel}examples/" not in routes:
            if not (examples / folder).is_dir():
                pytest.skip("This release predates the example")
            if folder:
                guide = f"getting-started/{folder}"
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.goto(f"{channel}{guide}/")
    for index, name in enumerate(("config.yml.example", "docker-compose.yml")):
        expected = (examples / folder / name).read_text().strip()
        if name == "docker-compose.yml":
            tag = (
                "main"
                if channel == "/renamarr/preview/"
                else os.getenv("RELEASE_VERSION", "")
            )
            if tag == "main" or re.fullmatch(r"\d+\.\d+\.\d+", tag):
                expected = re.sub(r"renamarr:\S+", f"renamarr:{tag}", expected)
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


def test_sidebar_footer_and_section_links(page: Page, channel: str) -> None:
    page.goto(channel)
    nav = page.get_by_role("navigation", name="Navigation", exact=True)
    nav.get_by_role("link", name="Install with Docker Compose", exact=True).click()
    guide = f"{channel}getting-started/installation/"
    expect(page).to_have_url(guide)
    toc = page.get_by_role("navigation", name="On this page")
    toc.get_by_role("link", name="Docker Compose", exact=True).click()
    expect(page).to_have_url(f"{guide}#docker-compose")
    heading = page.get_by_role("heading", name="Docker Compose", level=2)
    expect(heading).to_be_in_viewport()
    heading.hover()
    heading.get_by_role("link").click()
    page.reload()
    expect(heading).to_be_in_viewport()
    page.get_by_role("link", name="Next: Use an external scheduler").click()
    expect(
        page.get_by_role("heading", level=1, name="Use an external scheduler")
    ).to_be_visible()
    page.get_by_role("link", name="Previous: Install with Docker Compose").click()
    expect(page).to_have_url(guide)


def test_back_to_top_returns_to_guide_heading(page: Page) -> None:
    page.goto("/renamarr/getting-started/installation/")
    heading = page.get_by_role("heading", level=1)
    page.evaluate(
        "window.scrollTo({top: document.body.scrollHeight, behavior: 'instant'})"
    )
    expect(heading).not_to_be_in_viewport()
    page.mouse.move(600, 500)
    page.mouse.wheel(0, -260)
    top = page.get_by_role("button", name="Back to top")
    expect(top).not_to_have_attribute("hidden")
    top.click()
    expect(heading).to_be_in_viewport()


def test_keyboard_search_recovers_from_empty_results(page: Page) -> None:
    page.goto("/renamarr/preview/")
    page.keyboard.press("/")
    search = page.get_by_role("combobox", name="Search")
    expect(search).to_be_focused()
    search.fill("zzmissingdoczz")
    expect(page.get_by_text("No results", exact=True)).to_be_visible()
    search.press("Escape")
    expect(search).not_to_be_visible()
    page.get_by_role("button", name="Search").press("Enter")
    expect(search).to_be_focused()
    search.fill("command polling")
    expect(page.get_by_role("option").first).to_contain_text("Command polling")
    search.press("Enter")
    expect(page.get_by_role("heading", level=1, name="Command polling")).to_be_visible()


def test_skip_link_moves_keyboard_focus_to_content(
    page: Page, browser_name: str
) -> None:
    page.goto("/renamarr/")
    page.keyboard.press(
        "Alt+Tab" if browser_name == "webkit" and sys.platform == "darwin" else "Tab"
    )
    expect(page.get_by_role("link", name="Skip to content")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("article #__skip")).to_be_focused()


def test_missing_url_serves_the_project_error_page_with_a_way_home(page: Page) -> None:
    response = page.goto("/renamarr/missing/nested/page/")
    assert response and response.status == 404
    expect(page.get_by_role("heading", name="404 - Not found")).to_be_visible()
    page.get_by_role("navigation", name="Header").get_by_role(
        "link", name="Renamarr", exact=True
    ).click()
    expect(page).to_have_url("/renamarr/")


def test_theme_preference_is_isolated_between_contexts(
    page: Page, browser: Browser
) -> None:
    page.emulate_media(color_scheme="light")
    page.goto("/renamarr/")
    page.get_by_title("Switch to dark mode").click()
    expect(page.locator("body")).to_have_attribute("data-md-color-scheme", "slate")
    with browser.new_context(color_scheme="light") as other:
        second = other.new_page()
        second.route(
            re.compile(r"^https?://(?!127\.0\.0\.1:)"), lambda route: route.abort()
        )
        second.goto(page.url)
        expect(second.locator("body")).to_have_attribute(
            "data-md-color-scheme", "default"
        )
        page.reload()
        expect(page.locator("body")).to_have_attribute("data-md-color-scheme", "slate")
        page.get_by_title("Switch to light mode").click()
        expect(page.locator("body")).to_have_attribute(
            "data-md-color-scheme", "default"
        )
