from typing import Literal

import pytest
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import Page, expect


def test_pages_fit_desktop_tablet_and_mobile(
    checked_page: Page, route_batch: tuple[str, ...]
) -> None:
    for route in route_batch:
        response = checked_page.goto(route)
        assert response and response.ok, route
        for width, height in ((1440, 900), (768, 1024), (390, 844)):
            checked_page.set_viewport_size({"width": width, "height": height})
            expect(checked_page.get_by_role("heading", level=1), route).to_be_visible()
            assert checked_page.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth"
            ), (route, width)


@pytest.mark.only_browser("chromium")
@pytest.mark.parametrize(("mode", "scheme"), [("light", "default"), ("dark", "slate")])
def test_pages_pass_automated_wcag_checks(
    checked_page: Page,
    route_batch: tuple[str, ...],
    mode: Literal["light", "dark"],
    scheme: str,
) -> None:
    checked_page.emulate_media(color_scheme=mode)
    axe = Axe()
    for route in route_batch:
        checked_page.goto(route)
        expect(checked_page.locator("body")).to_have_attribute(
            "data-md-color-scheme", scheme
        )
        report = axe.run(
            checked_page,
            options={
                "runOnly": {
                    "type": "tag",
                    "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"],
                },
                "resultTypes": ["violations"],
            },
        )
        violations = [
            (rule["id"], node["target"], node["failureSummary"])
            for rule in report.response["violations"]
            for node in rule["nodes"]
        ]
        assert not violations, (route, violations)
