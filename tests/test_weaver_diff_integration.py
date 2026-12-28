import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("RENAMARR_WEAVER_INTEGRATION") != "1",
    reason="Run mise run telemetry-integration to use pinned Weaver",
)

_ROOT = Path(__file__).resolve().parents[1]
_METRIC = "renamarr.fixture.count"
_REVIEW = "Potentially breaking changes"
_ADDITIONS = "Additions"
_VALIDATOR = "Validator changes requiring review"
_BINDING = """
[[live-check.matchers]]
id = "renamarr.resource"
sample_type = "resource"
when = 'true'
attribute_groups = ["renamarr.resource"]
"""
_LOG_BINDING = _BINDING.replace("renamarr.resource", "renamarr.log").replace(
    'sample_type = "resource"', 'sample_type = "log"'
)
_STRICT_LOG_BINDING = _LOG_BINDING.replace(
    "attribute_groups", "strict_attribute_groups"
)


def _registry(case: str) -> dict[str, object]:
    members: list[dict[str, object]] = [
        {"id": "first", "value": "wire", "stability": "development"},
        {"id": "second", "stability": "development"},
        {"id": "third", "stability": "development"},
    ]
    if case == "enum_order_and_description":
        members.reverse()
        members[2]["brief"] = "Reworded description"
    if case in {"enum_deprecated", "enum_old_replacement", "enum_new_replacement"}:
        members[0]["deprecated"] = {
            "reason": "renamed",
            "renamed_to": "third" if case == "enum_new_replacement" else "second",
        }
    requirements = [
        {
            "ref": "renamarr.fixture.state",
            "requirement_level": "required" if case == "tighten" else "recommended",
        }
    ]
    optional = {"ref": "renamarr.fixture.state", "requirement_level": "recommended"}
    log_requirements = {
        "log_optional": "recommended",
        "log_recommended_details": {"recommended": "When useful"},
        "log_opt_in_details": {"opt_in": "When enabled"},
        "log_conditional_details": {"conditionally_required": "When configured"},
        "log_required": "required",
    }
    log_level = log_requirements.get(case)
    metrics = [
        {
            "name": "renamarr.fixture.total" if case == "rename" else _METRIC,
            "instrument": "updowncounter" if case == "instrument" else "counter",
            "brief": "Synthetic count used in a registry comparison.",
            "stability": "development",
            "unit": "{other}" if case == "unit" else "{item}",
            "attributes": requirements,
        }
    ]
    if case == "remove":
        metrics.clear()
    if case == "add":
        metrics.append({**metrics[0], "name": "renamarr.fixture.extra"})
    return {
        "file_format": "definition/2",
        "metrics": metrics,
        "attributes": [
            {
                "key": "renamarr.fixture.state",
                "type": {"members": members},
                "brief": "Synthetic state",
                "stability": "development",
            }
        ],
        "attribute_groups": [
            {
                "id": "renamarr.log",
                "visibility": "public",
                "brief": "Synthetic logs",
                "stability": "development",
                "attributes": [{**optional, "requirement_level": log_level}]
                if log_level
                else [],
            },
            {
                "id": "renamarr.resource",
                "visibility": "public",
                "brief": "Synthetic resources",
                "stability": "development",
                "attributes": [{**optional, "requirement_level": "required"}]
                if case == "resource_required"
                else [],
            },
        ],
    }


@pytest.fixture(scope="module", autouse=True)
def pinned_weaver() -> None:
    executable = shutil.which("weaver")
    assert executable, "Weaver 0.30.0 is required by telemetry-integration"
    version = subprocess.check_output([executable, "--version"], text=True).strip()
    assert version == "weaver 0.30.0"


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    registry = tmp_path / "otel/semantic-conventions"
    registry.mkdir(parents=True)
    (registry / "manifest.yaml").write_text(
        "file_format: definition_manifest/2.0\n"
        "schema_url: https://example.invalid/semconv/1.0.0\n"
        "description: Synthetic registry.\n"
        "stability: development\n"
    )
    shutil.copytree(_ROOT / "otel/templates/review", tmp_path / "otel/templates/review")
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    return tmp_path


def _compare(
    repository: Path,
    baseline: str,
    candidate: str,
    *,
    old_binding: str = "",
    new_binding: str = "",
) -> dict[str, str]:
    definitions = repository / "otel/semantic-conventions/definitions.yaml"
    config = repository / "otel/live-check.toml"
    definitions.write_text(json.dumps(_registry(baseline)))
    config.write_text(old_binding)
    subprocess.run(["git", "add", "."], cwd=repository, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Telemetry fixture",
            "-c",
            "user.email=telemetry@example.invalid",
            "commit",
            "-q",
            "--no-gpg-sign",
            "--no-verify",
            "-m",
            "Fixture baseline",
        ],
        cwd=repository,
        check=True,
    )
    definitions.write_text(json.dumps(_registry(candidate)))
    config.write_text(new_binding)
    summary = repository / "job-summary.md"
    result = subprocess.run(
        [sys.executable, "-m", "scripts.weaver_diff"],
        cwd=repository,
        env={
            **os.environ,
            "TELEMETRY_BASE": "HEAD",
            "GITHUB_STEP_SUMMARY": str(summary),
            "PYTHONPATH": str(_ROOT),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    body = summary.read_text().removeprefix("## Telemetry registry changes\n\n").strip()
    if body == "No telemetry contract changes detected.":
        return {}
    return {
        heading: details
        for section in body.split("### ")[1:]
        for heading, _, details in [section.partition("\n")]
    }


@pytest.mark.parametrize(
    ("baseline", "candidate", "expected"),
    [
        ("plain", "plain", {}),
        ("plain", "add", {_ADDITIONS: ["metrics / added / renamarr.fixture.extra"]}),
        ("plain", "remove", {_REVIEW: [f"metrics / removed / {_METRIC}"]}),
        (
            "plain",
            "rename",
            {
                _REVIEW: [f"metrics / removed / {_METRIC}"],
                _ADDITIONS: ["metrics / added / renamarr.fixture.total"],
            },
        ),
        (
            "plain",
            "unit",
            {_REVIEW: [f"metric {_METRIC} / unit / {{item}} → {{other}}"]},
        ),
        (
            "plain",
            "instrument",
            {_REVIEW: [f"metric {_METRIC} / instrument / counter → updowncounter"]},
        ),
        (
            "plain",
            "tighten",
            {
                _REVIEW: [
                    f"metric {_METRIC} / requirement renamarr.fixture.state / recommended → required"
                ]
            },
        ),
        (
            "plain",
            "enum_deprecated",
            {
                _REVIEW: [
                    "attribute renamarr.fixture.state / type /",
                    "'value': 'wire'",
                    "'deprecated':",
                    "'renamed_to': 'second'",
                ]
            },
        ),
        (
            "enum_old_replacement",
            "enum_new_replacement",
            {
                _REVIEW: [
                    "attribute renamarr.fixture.state / type /",
                    "'renamed_to': 'second'",
                    "'renamed_to': 'third'",
                ]
            },
        ),
        ("plain", "enum_order_and_description", {}),
        (
            "plain",
            "log_optional",
            {
                _ADDITIONS: [
                    "group renamarr.log / requirement renamarr.fixture.state / absent → recommended"
                ]
            },
        ),
        (
            "log_optional",
            "plain",
            {
                _REVIEW: [
                    "group renamarr.log / requirement renamarr.fixture.state / recommended → absent"
                ]
            },
        ),
    ],
)
def test_real_weaver_contract_diffs(
    repository: Path, baseline: str, candidate: str, expected: dict[str, list[str]]
) -> None:
    sections = _compare(repository, baseline, candidate)
    assert sections.keys() == expected.keys()
    for section, rows in expected.items():
        for row in rows:
            assert row in sections[section]


@pytest.mark.parametrize(
    ("before", "after", "newly_enforced"),
    [("", "", False), ("", _BINDING, True), (_BINDING, _BINDING, False)],
    ids=["unattached", "new-binding", "unchanged-binding"],
)
def test_real_weaver_validator_binding(
    repository: Path, before: str, after: str, newly_enforced: bool
) -> None:
    sections = _compare(
        repository,
        "resource_required",
        "resource_required",
        old_binding=before,
        new_binding=after,
    )
    if newly_enforced:
        assert sections.keys() == {_VALIDATOR}
        assert (
            "renamarr.resource / sample_type = 'resource' / when = 'true' / "
            "renamarr.resource / newly required: renamarr.fixture.state"
        ) in sections[_VALIDATOR]
        assert "across traces, logs and metrics" in sections[_VALIDATOR]
    else:
        assert not sections


@pytest.mark.parametrize(
    ("candidate", "section", "display"),
    [
        ("log_recommended_details", _ADDITIONS, "{'recommended': 'When useful'}"),
        ("log_opt_in_details", _ADDITIONS, "{'opt_in': 'When enabled'}"),
        (
            "log_conditional_details",
            _REVIEW,
            "{'conditionally_required': 'When configured'}",
        ),
    ],
)
def test_real_weaver_log_requirement_objects(
    repository: Path, candidate: str, section: str, display: str
) -> None:
    sections = _compare(repository, "plain", candidate)
    assert sections.keys() == {section}
    assert (
        f"group renamarr.log / requirement renamarr.fixture.state / absent → {display}"
        in sections[section]
    )


def _live_log_requirement_count(repository: Path, binding: str) -> int:
    (repository / "otel/live-check.toml").write_text(binding)
    report = subprocess.check_output(
        [
            "weaver",
            "registry",
            "live-check",
            "--v2",
            "--registry",
            "otel/semantic-conventions",
            "--config",
            "otel/live-check.toml",
            "--input-source",
            "stdin",
            "--format",
            "jsonl",
            "--fail-on",
            "none",
        ],
        cwd=repository,
        input=json.dumps(
            [{"log": {"event_name": "", "body": "Synthetic log"}}]
        ).encode(),
        stderr=subprocess.PIPE,
    )
    stats = json.loads(report.splitlines()[-1])
    return stats["advice_type_counts"].get("required_attribute_not_present", 0)


@pytest.mark.parametrize(
    ("before", "after", "counts"),
    [
        ("", _LOG_BINDING, (0, 0)),
        (_LOG_BINDING, _STRICT_LOG_BINDING, (0, 1)),
        (
            _STRICT_LOG_BINDING,
            _STRICT_LOG_BINDING.replace("when = 'true'\n", ""),
            (1, 1),
        ),
    ],
    ids=["ordinary-log-binding", "ordinary-to-strict", "explicit-true-to-omitted"],
)
def test_real_weaver_log_matcher_enforcement(
    repository: Path, before: str, after: str, counts: tuple[int, int]
) -> None:
    sections = _compare(
        repository,
        "log_required",
        "log_required",
        old_binding=before,
        new_binding=after,
    )
    assert (
        tuple(
            _live_log_requirement_count(repository, binding)
            for binding in (before, after)
        )
        == counts
    )
    if counts == (0, 1):
        assert sections.keys() == {_VALIDATOR}
        assert (
            "renamarr.log / sample_type = 'log' / when = 'true' / "
            "renamarr.log / newly required: renamarr.fixture.state"
        ) in sections[_VALIDATOR]
    else:
        assert sections == {}
