import os
from base64 import b64encode
from importlib.resources import files
from io import BytesIO
from pathlib import Path
from typing import Literal

import pytest
from PIL import Image, ImageChops
from playwright.sync_api import Page


@pytest.mark.only_browser("chromium")
@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize(
    ("path", "width", "height"),
    [
        pytest.param("", 1440, 900, id="home"),
        pytest.param("configuration/instances/", 390, 844, id="instances"),
    ],
)
def test_preview_layout(
    checked_page: Page,
    output_path: str,
    path: str,
    width: int,
    height: int,
    mode: Literal["light", "dark"],
) -> None:
    page = checked_page
    page.set_viewport_size({"width": width, "height": height})
    page.emulate_media(color_scheme=mode, reduced_motion="reduce")
    page.goto(f"/renamarr/docs/main/{path}")
    page.locator('[data-md-component="announce"] code:last-child').evaluate(
        r"el => el.textContent = el.textContent.replace(/[0-9a-f]{7,}$/, 'abcdef0')"
    )
    font = files("font_roboto").joinpath("files/Roboto-Regular.ttf").read_bytes()
    page.add_style_tag(
        content=f"@font-face{{font-family:Snapshot;src:url(data:font/ttf;base64,{b64encode(font).decode()})}}"
        ":root{--md-text-font:Snapshot;--md-code-font:Snapshot;scrollbar-width:none}"
        "body{text-rendering:geometricPrecision}"
    )
    page.evaluate("document.fonts.ready")
    screenshot = page.screenshot(animations="disabled", scale="css")
    baseline = (
        Path(__file__).with_name("snapshots")
        / f"{Path(path).name or 'home'}-{mode}.png"
    )
    if os.getenv("UPDATE_DOCS_SNAPSHOTS") == "1" and not os.getenv("CI"):
        baseline.parent.mkdir(exist_ok=True)
        baseline.write_bytes(screenshot)

    actual = Image.open(BytesIO(screenshot)).convert("RGB")
    expected = Image.open(baseline).convert("RGB")
    assert actual.size == expected.size
    # Average small tiles to ignore differences in font antialiasing across platforms.
    diff = ImageChops.difference(actual.reduce(8), expected.reduce(8))
    red, green, blue = diff.split()
    peak = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    changed = sum(peak.histogram()[25:])
    if changed > diff.width * diff.height * 0.0025:
        artifacts = Path(output_path)
        artifacts.mkdir(parents=True, exist_ok=True)
        (artifacts / "actual.png").write_bytes(screenshot)
        expected.save(artifacts / "expected.png")
        diff.save(artifacts / "difference.png")
        pytest.fail(f"{changed} tiles differ from {baseline.name}")
