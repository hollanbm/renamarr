"""Select published documentation releases and check out their original sources."""

import re
import subprocess
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


def _version(tag: str) -> tuple[int, ...]:
    return tuple(map(int, tag.split(".")))


def release_tags(latest: str, published: list[str]) -> list[str]:
    """Return GitHub's latest release first, then stable archives newest first."""
    tags = {
        tag
        for tag in published
        if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", tag) and _version(tag) >= (5, 1, 0)
    }
    if latest not in tags:
        raise ValueError("Latest release missing from eligible documentation tags")
    # GitHub's latest release can have a lower version than another published
    # tag. Only the archive entries follow numeric version order.
    tags.remove(latest)
    return [latest, *sorted(tags, key=_version, reverse=True)]


@contextmanager
def checkouts(tags: list[str]) -> Generator[dict[str, Path]]:
    """Keep detached release worktrees available until all sites are built."""
    with TemporaryDirectory() as root, ExitStack() as cleanup:
        sources = {}
        for tag in tags:
            path = Path(root) / tag
            subprocess.run(
                ["git", "worktree", "add", "--detach", path, f"refs/tags/{tag}"],
                check=True,
            )
            # Register cleanup immediately so a later checkout failure still
            # removes this worktree from Git before the temporary directory goes away.
            cleanup.callback(
                subprocess.run, ["git", "worktree", "remove", path], check=True
            )
            sources[tag] = path
        yield sources
