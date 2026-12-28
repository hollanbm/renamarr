"""Review changes to the telemetry that dashboards, queries and alerts consume."""

import json
import os
import subprocess
import tarfile
import tomllib
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import indent
from typing import NotRequired, TypedDict

from scripts.weaver_report import console_text, one_line

_REGISTRY = Path("otel/semantic-conventions")
_MATCHERS = Path("otel/live-check.toml")
_OPTIONS = ["--v2", "--max-dependency-warnings", "1"]
_RESOURCE_GROUP = "renamarr.resource"

type Fields = dict[str, dict[str, object]]


class Matcher(TypedDict):
    """Matcher fields that affect the validator comparison."""

    id: str
    sample_type: str
    when: NotRequired[str]
    attribute_groups: NotRequired[list[str]]
    strict_attribute_groups: NotRequired[list[str]]


def _fields(registry: Path) -> Fields:
    """Generate field metadata for a registry with Weaver's review template."""
    # Weaver's diff reports names and deprecations but omits changes within a signal.
    with TemporaryDirectory() as output:
        subprocess.run(
            [
                "weaver",
                "registry",
                "generate",
                "--registry",
                registry,
                *_OPTIONS,
                "--templates",
                "otel/templates",
                "review",
                output,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        return json.loads((Path(output) / "fields.json").read_text())


def _field_changes(before: Fields, after: Fields) -> tuple[list[str], list[str]]:
    """Split field changes on shared signals into additions and review items.

    Returns:
        Optional log field additions followed by changes that require review.
    """
    additions, review = [], []
    # Weaver already reports whole signals added or removed. For shared signals,
    # compare the union of fields so a label disappearing from one side is visible.
    for subject in before.keys() & after.keys():
        old, new = before[subject], after[subject]
        for field in old.keys() | new.keys():
            previous = old.get(field, "absent")
            current = new.get(field, "absent")
            if previous == current:
                continue
            kind = next(iter(current), None) if isinstance(current, dict) else current
            target = (
                additions
                if subject == "group renamarr.log"
                and field not in old
                and kind in ("recommended", "opt_in")
                else review
            )
            target.append(f"{subject} / {field} / {previous} → {current}")
    return additions, review


def _enforced_groups(matcher: Matcher) -> set[str]:
    """Return strict groups and the resource group checked by the replay script."""
    groups = set(matcher.get("strict_attribute_groups", []))
    # The live checker verifies presence for this specific ordinary resource binding.
    if (matcher["id"], matcher["sample_type"], matcher.get("attribute_groups")) == (
        _RESOURCE_GROUP,
        "resource",
        [_RESOURCE_GROUP],
    ):
        groups.add(_RESOURCE_GROUP)
    return groups


def _bindings(
    config: Path, fields: Fields
) -> dict[tuple[str, str, str, str], set[str]]:
    """Index required attributes by matcher ID, sample type, predicate and group.

    A missing config produces an empty index.
    """
    if not config.is_file():
        return {}
    matchers: list[Matcher] = (
        tomllib.loads(config.read_text()).get("live-check", {}).get("matchers", [])
    )
    return {
        (
            matcher["id"],
            matcher["sample_type"],
            matcher.get("when", "true").strip(),
            group,
        ): {
            field.removeprefix("requirement ")
            for field, level in fields[f"group {group}"].items()
            if level == "required"
        }
        for matcher in matchers
        for group in _enforced_groups(matcher)
    }


def _validator_changes(
    baseline_config: Path, before: Fields, after: Fields
) -> list[str]:
    """Report newly required attributes for each current matcher binding."""
    previous = _bindings(baseline_config, before)
    current = _bindings(_MATCHERS, after)
    return [
        f"{name} / sample_type = {sample_type!r} / when = {predicate!r} / "
        f"{group} / newly required: {', '.join(sorted(added))}"
        for (name, sample_type, predicate, group), required in current.items()
        if (
            added := required
            - previous.get((name, sample_type, predicate, group), set())
        )
    ]


def _compare(baseline: Path) -> str:
    """Render a Markdown review of registry and validator changes since the baseline."""
    report = subprocess.check_output(
        [
            "weaver",
            "registry",
            "diff",
            "--registry",
            _REGISTRY,
            *_OPTIONS,
            "--baseline-registry",
            baseline / _REGISTRY,
            "--format",
            "json",
        ],
        stderr=subprocess.PIPE,
    )
    changes: dict[str, list[dict[str, str]]] = json.loads(report)["changes"]
    before, after = _fields(baseline / _REGISTRY), _fields(_REGISTRY)
    additions, review = _field_changes(before, after)
    validator = _validator_changes(baseline / _MATCHERS, before, after)
    for category, entries in changes.items():
        for entry in entries:
            action = entry["type"]
            if action == "renamed":
                name = f"{entry['old_name']} → {entry['new_name']}"
            else:
                name = entry["name"]
            target = additions if action == "added" else review
            target.append(f"{category} / {action} / {name}")

    sections = []
    if review:
        sections.append(
            "### Potentially breaking changes\n\n"
            "Check affected dashboards, alerts and queries. Breaking changes need "
            "migration notes and reviewer sign-off before merging."
        )
        sections.append(_rows(review))
    if additions:
        sections.append("### Additions")
        sections.append(_rows(additions))
    if validator:
        sections.extend(
            [
                "### Validator changes requiring review",
                (
                    "Review requirements enforced by the listed matcher scopes. An unconditional "
                    "resource matcher applies to every replayed resource across traces, logs and metrics."
                ),
                _rows(validator),
            ]
        )
    return "\n\n".join(sections) or "No telemetry contract changes detected."


def _rows(entries: list[str]) -> str:
    """Sort, sanitize and indent the entries as a Markdown code block."""
    return indent("\n".join(sorted(map(one_line, entries))), "    ")


def _summary(base: str) -> str:
    """Compare against a Git revision or report that it has no telemetry registry."""
    # An empty listing means the registry is absent at this commit. Let Git
    # fail if the checkout is too shallow to contain the base commit itself.
    paths = (
        subprocess.check_output(
            ["git", "ls-tree", "--name-only", base, "--", _REGISTRY, _MATCHERS],
            stderr=subprocess.PIPE,
        )
        .decode()
        .splitlines()
    )
    if str(_REGISTRY) not in paths:
        return "Initial telemetry baseline. The base commit has no registry."

    archive = subprocess.check_output(
        ["git", "archive", base, "--", *paths], stderr=subprocess.PIPE
    )
    with TemporaryDirectory() as directory:
        with tarfile.open(fileobj=BytesIO(archive)) as files:
            files.extractall(directory, filter="data")
        return _compare(Path(directory))


def _main() -> None:
    """Print the comparison and append Markdown to the configured GitHub summary.

    Reads the base revision from TELEMETRY_BASE, defaulting to origin/main.

    Raises:
        SystemExit: The comparison or report could not be completed.
    """
    try:
        body = _summary(os.getenv("TELEMETRY_BASE", "origin/main"))
        summary = f"## Telemetry registry changes\n\n{body}"
        print(console_text(summary))
        if output := os.getenv("GITHUB_STEP_SUMMARY"):
            with Path(output).open("a") as stream:
                print(summary, file=stream)
    except subprocess.CalledProcessError as error:
        raise SystemExit(
            f"Telemetry comparison failed (exit {error.returncode})."
        ) from None
    except OSError, ValueError, KeyError, tarfile.TarError:
        raise SystemExit(
            "Could not complete the telemetry comparison report."
        ) from None


if __name__ == "__main__":
    _main()
