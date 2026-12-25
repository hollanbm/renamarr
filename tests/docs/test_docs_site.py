import os
import re
import subprocess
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
    page.goto(f"/renamarr/docs/{path}")
    canonical = page.locator('link[rel="canonical"]')
    robots = page.locator('meta[name="robots"]')
    banner = page.get_by_role("complementary")
    expect(banner).to_contain_text(re.compile(r"Latest · \S+"))
    expect(canonical).to_have_attribute(
        "href", f"https://hollanbm.github.io/renamarr/docs/{path}"
    )
    expect(robots).to_have_count(0)

    banner.locator("summary").click()
    banner.get_by_role("link", name="main · Preview").click()
    expect(page).to_have_url(f"/renamarr/docs/main/{path}")
    expect(banner.locator("summary")).to_contain_text("main · Preview")
    expect(banner.locator("code").last).to_have_text(re.compile(r"^[0-9a-f]{7,}$"))
    expect(banner).to_contain_text("unreleased")
    expect(robots).to_have_attribute("content", "noindex")
    expect(canonical).to_have_attribute(
        "href", f"https://hollanbm.github.io/renamarr/docs/main/{path}"
    )

    banner.locator("summary").click()
    banner.get_by_role("link", name="Latest").click()
    expect(page).to_have_url(f"/renamarr/docs/{path}")
    expect(page.get_by_role("heading", level=1, name=heading)).to_be_visible()


def test_search_loads_its_own_index_and_opens_a_result(
    page: Page, channel: str
) -> None:
    _search_for_command_polling(page, channel)


def _search_for_command_polling(page: Page, channel: str) -> None:
    with page.expect_response(f"{channel}search.json") as index:
        page.goto(channel)
        expect(page).to_have_url(channel)
        expect(page.get_by_role("heading", level=1, name="Renamarr")).to_be_visible()
        page.get_by_role("button", name="Search").click()
        page.get_by_role("combobox", name="Search").fill("command polling")
    assert index.value.ok
    page.get_by_role(
        "option", name=re.compile("Command polling", re.IGNORECASE)
    ).first.click()
    expect(page).to_have_url(
        re.compile(rf"{re.escape(channel)}configuration/command-polling/(?:\?.*)?$")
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
    page: Page, channel: str, folder: str
) -> None:
    guide = f"examples/{folder}" if folder else "getting-started/installation"
    tag = "main" if channel.endswith("/main/") else os.getenv("RELEASE_VERSION", "")
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.goto(f"{channel}{guide}/")
    for index, name in enumerate(("config.yml.example", "docker-compose.yml")):
        source = Path("example") / folder / name
        if tag and tag != "main":
            expected = subprocess.check_output(
                ["git", "show", f"refs/tags/{tag}:{source}"], text=True
            ).strip()
        else:
            expected = source.read_text().strip()
        if name == "docker-compose.yml" and tag:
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
    page.goto("/renamarr/docs/")
    page.get_by_title("Switch to dark mode").click()
    expect(page.locator("body")).to_have_attribute("data-md-color-scheme", "slate")
    page.get_by_role("link", name="Configure instances").click()
    expect(page).to_have_url("/renamarr/docs/configuration/instances/")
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
    page.goto("/renamarr/docs/getting-started/installation/")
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
    page.goto("/renamarr/docs/main/")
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
    page.goto("/renamarr/docs/")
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
    expect(page).to_have_url("/renamarr/docs/")


def test_theme_preference_is_isolated_between_contexts(
    page: Page, browser: Browser
) -> None:
    page.emulate_media(color_scheme="light")
    page.goto("/renamarr/docs/")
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


def test_mobile_version_picker_keyboard_and_archive_link(page: Page) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/renamarr/docs/main/")
    picker = page.locator(".versions summary")
    picker.press("Enter")
    menu = page.get_by_role("navigation", name="Documentation versions")
    expect(menu).to_be_in_viewport(ratio=1)
    picker.press("Escape")
    expect(menu).to_be_hidden()
    expect(picker).to_be_focused()
    picker.click()
    menu.get_by_role("link", name="Browse all releases").click()
    expect(page).to_have_url("/renamarr/docs/archive/")
    page.locator("article").get_by_role("link", name=re.compile("Latest")).click()
    expect(page).to_have_url("/renamarr/docs/")


@pytest.mark.parametrize(("old", "new"), [("", ""), ("preview/", "main/")])
def test_bookmark_preserves_query_and_fragment(page: Page, old: str, new: str) -> None:
    path = "getting-started/installation/?source=bookmark#docker-compose"
    page.goto(f"/renamarr/{old}{path}")
    expect(page).to_have_url(f"/renamarr/docs/{new}{path}")


@pytest.mark.skipif(not os.getenv("RELEASE_VERSION"), reason="Requires published tags")
def test_latest_archive_tag_redirects_to_matching_guide(page: Page) -> None:
    path = "getting-started/installation/?source=archive#docker-compose"
    page.goto(f"/renamarr/docs/archive/{os.environ['RELEASE_VERSION']}/{path}")
    expect(page).to_have_url(f"/renamarr/docs/{path}")


def test_archived_homepage_search_uses_its_own_index(
    page: Page, archive_channel: str
) -> None:
    _search_for_command_polling(page, archive_channel)


def test_archived_guide_pins_its_image_and_links_back_to_latest(
    page: Page, archive_channel: str
) -> None:
    tag = Path(archive_channel).name
    path = "getting-started/installation/"
    page.goto(f"/renamarr/docs/{path}")
    page.locator(".versions summary").click()
    page.locator(".versions").get_by_role(
        "link", name=f"{tag} · Unsupported", exact=True
    ).click()
    expect(page).to_have_url(f"{archive_channel}{path}")
    expect(page.locator("article")).to_contain_text(
        re.compile(rf"ghcr\.io/hollanbm/renamarr:{re.escape(tag)}(?:\s|$)")
    )
    expect(page.locator(".md-banner")).to_contain_text("unsupported")
    page.get_by_role("link", name="View latest").click()
    expect(page).to_have_url(f"/renamarr/docs/{path}")


@pytest.mark.skipif(not os.getenv("RELEASE_VERSION"), reason="Requires published tags")
def test_examples_missing_from_5_1_0_fall_back_to_its_homepage(page: Page) -> None:
    page.goto("/renamarr/docs/examples/")
    page.locator(".versions summary").click()
    page.locator(".versions").get_by_role("link", name="5.1.0 · Unsupported").click()
    expect(page).to_have_url("/renamarr/docs/archive/5.1.0/")
    expect(page.get_by_role("heading", level=1, name="Renamarr")).to_be_visible()
