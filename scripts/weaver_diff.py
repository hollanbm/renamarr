"""Review changes to the telemetry that dashboards, queries and alerts consume."""

import json
import os
import subprocess
import tarfile
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import indent

_REGISTRY = Path("otel/semantic-conventions")
_OPTIONS = ["--v2", "--max-dependency-warnings", "1"]

type Fields = dict[str, dict[str, object]]


def _fields(registry: Path) -> Fields:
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
        )
        return json.loads((Path(output) / "fields.json").read_text())


def _field_changes(before: Fields, after: Fields) -> list[str]:
    changes = []
    # Weaver already reports whole signals added or removed. For shared signals,
    # compare the union of fields so a label disappearing from one side is visible.
    for subject in before.keys() & after.keys():
        old, new = before[subject], after[subject]
        for field in old.keys() | new.keys():
            previous = old.get(field, "absent")
            current = new.get(field, "absent")
            if previous != current:
                changes.append(f"{subject} / {field} / {previous} → {current}")
    return changes


def _compare(baseline: Path) -> str:
    report = subprocess.check_output(
        [
            "weaver",
            "registry",
            "diff",
            "--registry",
            _REGISTRY,
            *_OPTIONS,
            "--baseline-registry",
            baseline,
            "--format",
            "json",
        ]
    )
    changes: dict[str, list[dict[str, str]]] = json.loads(report)["changes"]
    additions = []
    review = _field_changes(_fields(baseline), _fields(_REGISTRY))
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
        sections.append(indent("\n".join(sorted(review)), "    "))
    if additions:
        sections.append("### Additions")
        sections.append(indent("\n".join(sorted(additions)), "    "))
    return "\n\n".join(sections) or "No telemetry contract changes detected."


def _summary(base: str) -> str:
    # An empty listing means the registry is absent at this commit. Let Git
    # fail if the checkout is too shallow to contain the base commit itself.
    if not subprocess.check_output(["git", "ls-tree", base, "--", _REGISTRY]):
        return "Initial telemetry baseline. The base commit has no registry."

    archive = subprocess.check_output(["git", "archive", f"{base}:{_REGISTRY}"])
    with TemporaryDirectory() as directory:
        with tarfile.open(fileobj=BytesIO(archive)) as files:
            files.extractall(directory, filter="data")
        return _compare(Path(directory))


def _main() -> None:
    body = _summary(os.getenv("TELEMETRY_BASE", "origin/main"))
    summary = f"## Telemetry registry changes\n\n{body}"
    print(summary)
    if output := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(output).open("a") as stream:
            print(summary, file=stream)


if __name__ == "__main__":
    _main()
