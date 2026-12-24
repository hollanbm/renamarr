"""Build one Zensical documentation channel from the current checkout."""

import argparse
import os
import re
import subprocess
import tomllib
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import tomli_w


def _other_pages(root: Path) -> list[str]:
    """List routes available to the channel switcher, excluding the homepage."""
    pages = []
    for source in sorted(root.rglob("*.md")):
        path = source.relative_to(root)
        if path == Path("index.md"):
            continue
        # Match Zensical's page.url. Both guides.md and guides/index.md map to guides/.
        route = path.parent if path.name == "index.md" else path.with_suffix("")
        pages.append(f"{route.as_posix()}/")
    return pages


def _write_examples(destination: Path, tag: str) -> None:
    examples = Path("example")
    for source in examples.rglob("docker-compose.yml"):
        # Preserve subdirectories so each guide includes its own Compose file.
        output = destination / source.relative_to(examples)
        output.parent.mkdir(parents=True, exist_ok=True)
        compose = re.sub(
            r"ghcr\.io/hollanbm/renamarr:\S+",
            f"ghcr.io/hollanbm/renamarr:{tag}",
            source.read_text(encoding="utf-8"),
        )
        output.write_text(compose, encoding="utf-8")


def main() -> None:
    """Build release or preview documentation without modifying tracked inputs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("channel", choices=("release", "preview"))
    channel = parser.parse_args().channel

    # The banner shows the release tag when available, otherwise the short commit ID.
    version = os.getenv("DOCS_VERSION", "")
    revision = (
        version
        or subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], text=True
        ).strip()
    )

    # CI runs this script from each channel's checkout. Resolve inputs from the
    # working directory so the release keeps its own configuration and examples.
    config = tomllib.loads(Path("zensical.toml").read_text(encoding="utf-8"))
    project = config["project"]
    project["site_dir"] = f"site/{channel}"

    # The banner links to the same page in the other channel when it exists.
    # Local builds share one docs tree, so only CI needs to set OTHER_DOCS.
    project["extra"] = {
        "channel": channel,
        "revision": revision,
        "other_pages": _other_pages(Path(os.getenv("OTHER_DOCS", "docs"))),
    }
    # Local and PR release builds keep the checked-in tag. Published releases
    # pin their version, and preview examples follow the main image.
    image_tag = version if re.fullmatch(r"\d+\.\d+\.\d+", version) else None
    if channel == "preview":
        project["site_url"] += "preview/"
        image_tag = "main"

    # Zensical resolves relative paths from the config file's directory.
    with (
        TemporaryDirectory(dir=".") as examples,
        NamedTemporaryFile(dir=".", suffix=".toml") as temporary_config,
    ):
        if image_tag:
            _write_examples(Path(examples), image_tag)
            snippets = project["markdown_extensions"]["pymdownx"]["snippets"]
            # Search generated Compose files first, then example/ for all other snippets.
            snippets["base_path"].insert(0, examples)

        tomli_w.dump(config, temporary_config)
        # Zensical opens the file in a separate process while it is still open here.
        temporary_config.flush()
        subprocess.run(
            [
                "zensical",
                "build",
                "--clean",
                "--strict",
                "--config-file",
                temporary_config.name,
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
