"""Build individual Zensical channels or the complete Pages artifact."""

import argparse
import re
import subprocess
import tomllib
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from shutil import copytree, rmtree
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Literal

import tomli_w

from scripts.docs_releases import checkouts, release_tags
from scripts.docs_site import ROOT, assemble


@dataclass(frozen=True)
class Edition:
    """One documentation source and its public URL relative to the docs root."""

    channel: Literal["release", "preview", "archive"]
    source: Path
    path: str
    revision: str
    image: str

    @cached_property
    def pages(self) -> list[str]:
        """Return routes available to the version picker in this checkout."""
        return _pages(self.source / "docs")

    @property
    def site(self) -> Path:
        """Return the build output within this checkout."""
        return self.source / "site" / self.channel


def _pages(root: Path) -> list[str]:
    pages = []
    for source in sorted(root.rglob("*.md")):
        path = source.relative_to(root)
        if path == Path("index.md"):
            continue
        # Match Zensical's page.url. Both guides.md and guides/index.md map to guides/.
        route = path.parent if path.name == "index.md" else path.with_suffix("")
        pages.append(f"{route.as_posix()}/")
    return pages


def _write_examples(examples: Path, destination: Path, tag: str) -> None:
    for source in examples.rglob("docker-compose.yml"):
        output = destination / source.relative_to(examples)
        output.parent.mkdir(parents=True, exist_ok=True)
        compose = re.sub(
            r"ghcr\.io/hollanbm/renamarr:\S+",
            f"ghcr.io/hollanbm/renamarr:{tag}",
            source.read_text(encoding="utf-8"),
        )
        output.write_text(compose, encoding="utf-8")


def _archive_index(latest: str, archives: list[Edition]) -> str:
    links = [
        f"- [{edition.revision}]({ROOT}archive/{edition.revision}/) · Unsupported"
        for edition in archives
    ]
    target = f"archive/{latest}/" if latest else ""
    return "\n".join(
        [
            "# Documentation archive",
            "",
            "Choose the documentation for your image tag. Only the latest stable release is supported.",
            "",
            f"- [Latest · {latest or 'local build'}]({ROOT}{target})",
            *links,
            "",
        ]
    )


def _build(edition: Edition, editions: list[Edition]) -> None:
    source = edition.source
    config = tomllib.loads((source / "zensical.toml").read_text(encoding="utf-8"))
    project = config["project"]
    project["site_url"] = f"https://hollanbm.github.io{ROOT}{edition.path}"
    project["site_dir"] = f"site/{edition.channel}"
    # Resolve the current theme before Zensical switches to the tag's worktree.
    # Archived guides keep their original content and share the version picker.
    project["theme"]["custom_dir"] = str(Path("overrides").resolve())
    project["extra"] = {
        "channel": edition.channel,
        "revision": edition.revision,
        "root": ROOT,
        "versions": [
            {
                "path": item.path,
                "revision": item.revision,
                "channel": item.channel,
                "pages": item.pages,
            }
            for item in editions
        ],
    }
    with (
        TemporaryDirectory(dir=source) as generated,
        NamedTemporaryFile(dir=source, suffix=".toml") as temporary_config,
    ):
        tmp = Path(generated)
        if edition.channel == "release":
            docs = copytree(source / "docs", tmp / "docs")
            (docs / "archive.md").write_text(
                _archive_index(edition.image, editions[2:]), encoding="utf-8"
            )
            project["docs_dir"] = f"{tmp.name}/docs"
            project["nav"].append("archive.md")
        if edition.image:
            _write_examples(source / "example", tmp, edition.image)
            snippets = project["markdown_extensions"]["pymdownx"]["snippets"]
            # Prefer Compose files with this edition's image tag. Other snippets
            # still come from the checkout's original example directory.
            snippets["base_path"].insert(0, tmp.name)
        tomli_w.dump(config, temporary_config)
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
            cwd=source,
            check=True,
        )


def main() -> None:
    """Build local docs or read an inventory with latest first, followed by all stable tags."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("channel", choices=("release", "preview", "pages"))
    parser.add_argument("--releases", type=Path)
    args = parser.parse_args()
    tags = []
    if args.releases:
        latest, *published = args.releases.read_text(encoding="utf-8").splitlines()
        tags = release_tags(latest, published)
    revision = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], text=True
    ).strip()
    with checkouts(tags) as sources:
        version = tags[0] if tags else ""
        release = Edition(
            "release", sources.get(version, Path(".")), "", version or revision, version
        )
        preview = Edition("preview", Path("."), "main/", revision, "main")
        archives = [
            Edition("archive", sources[tag], f"archive/{tag}/", tag, tag)
            for tag in tags[1:]
        ]
        # The picker links to the first edition as latest. The archive index
        # skips both live channels and lists the remaining editions by tag.
        editions = [release, preview, *archives]
        for edition in editions:
            if args.channel in ("pages", edition.channel):
                _build(edition, editions)
        if args.channel == "pages":
            output = Path("site/pages")
            if output.exists():
                rmtree(output)
            assemble(
                output,
                release.site,
                preview.site,
                {a.revision: a.site for a in archives},
                version,
            )


if __name__ == "__main__":
    main()
