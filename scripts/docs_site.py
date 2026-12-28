"""Assemble the Pages artifact and preserve existing documentation bookmarks."""

from html import escape
from pathlib import Path
from shutil import copyfile, copytree

ROOT = "/renamarr/docs/"


def _redirects(source: Path, destination: Path, prefix: str) -> None:
    """Write redirects in the destination for index pages in the source tree.

    Use the URL prefix for redirect targets and copy the root schema if present.
    """
    for index in source.rglob("index.html"):
        relative = index.relative_to(source)
        target = escape(prefix + relative.as_posix().removesuffix("index.html"))
        output = destination / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<title>Documentation moved</title>
<meta name="robots" content="noindex">
<link rel="canonical" href="https://hollanbm.github.io{target}">
<script>location.replace(new URL(document.querySelector('link[rel=canonical]').href).pathname + location.search + location.hash)</script>
<noscript><meta http-equiv="refresh" content="0; url={target}"></noscript>
</head><body><a href="{target}">Continue to the documentation</a></body></html>
""",
            encoding="utf-8",
        )
    # Schema clients expect JSON at the old URL and cannot use an HTML redirect.
    if (source / "config.schema.json").exists():
        copyfile(source / "config.schema.json", destination / "config.schema.json")


def assemble(
    project: Path, release: Path, preview: Path, archives: dict[str, Path], latest: str
) -> None:
    """Combine independent builds into one fresh project directory."""
    docs = project / "docs"
    copytree(release, docs)
    copytree(preview, docs / "main")
    copyfile(release / "404.html", project / "404.html")
    _redirects(release, project, ROOT)
    _redirects(preview, project / "preview", ROOT + "main/")
    if latest:
        _redirects(release, docs / "archive" / latest, ROOT)
    for tag, site in archives.items():
        copytree(site, docs / "archive" / tag)
