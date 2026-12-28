import json
import os
import runpy
import subprocess
import tarfile
from io import BytesIO
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from scripts import weaver_diff as diff


@pytest.fixture(autouse=True)
def isolated_matchers(mocker: MockerFixture) -> None:
    mocker.patch.object(diff, "_MATCHERS", Path("test-fixture-without-matchers.toml"))


def test_initial_registry_has_no_comparison(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    mocker.patch.dict(os.environ, {}, clear=True)
    command = mocker.patch("subprocess.check_output", return_value=b"")
    runpy.run_path(str(diff.__file__), run_name="__main__")
    command.assert_called_once_with(
        [
            "git",
            "ls-tree",
            "--name-only",
            "origin/main",
            "--",
            diff._REGISTRY,
            Path("otel/live-check.toml"),
        ],
        stderr=subprocess.PIPE,
    )
    assert "Initial telemetry baseline" in capsys.readouterr().out


def test_unavailable_base_does_not_establish_a_new_baseline(
    mocker: MockerFixture,
) -> None:
    mocker.patch(
        "subprocess.check_output", side_effect=subprocess.CalledProcessError(128, "git")
    )
    with pytest.raises(subprocess.CalledProcessError):
        diff._summary("unknown")


def test_unchanged_registry_compares_the_requested_base_and_appends_the_summary(
    mocker: MockerFixture, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary"
    summary.write_text("Previous step\n")
    mocker.patch.dict(
        os.environ, {"TELEMETRY_BASE": "abc123", "GITHUB_STEP_SUMMARY": str(summary)}
    )
    archive = BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as files:
        files.addfile(tarfile.TarInfo("otel/semantic-conventions/manifest.yaml"))
    command = mocker.patch(
        "subprocess.check_output",
        side_effect=[
            b"otel/semantic-conventions",
            archive.getvalue(),
            b'{"changes": {"metrics": []}}',
        ],
    )

    def generate(
        args: list[str | Path], *, check: bool, stdout: int, stderr: int
    ) -> None:
        assert check
        assert args[:3] == ["weaver", "registry", "generate"]
        registry = Path(args[args.index("--registry") + 1])
        assert (registry / "manifest.yaml").is_file()
        (Path(args[-1]) / "fields.json").write_text(
            '{"metric renamarr.scan.count": {"unit": "{scan}"}}'
        )

    mocker.patch("subprocess.run", side_effect=generate)
    diff._main()
    assert command.call_args_list[1] == mocker.call(
        ["git", "archive", "abc123", "--", "otel/semantic-conventions"],
        stderr=subprocess.PIPE,
    )
    assert command.call_args.args[0][:3] == ["weaver", "registry", "diff"]
    output = capsys.readouterr().out
    assert "No telemetry contract changes" in output
    assert summary.read_text() == "Previous step\n" + output


def test_additions_are_sorted_and_do_not_require_migration(
    mocker: MockerFixture,
) -> None:
    additions = [
        {"type": "added", "name": name}
        for name in ("renamarr.scan.duration", "renamarr.scan.count")
    ]
    mocker.patch(
        "subprocess.check_output",
        return_value=json.dumps({"changes": {"metrics": additions}}),
    )
    mocker.patch.object(diff, "_fields", return_value={})
    assert diff._compare(Path("base")).splitlines() == [
        "### Additions",
        "",
        "    metrics / added / renamarr.scan.count",
        "    metrics / added / renamarr.scan.duration",
    ]


def test_removals_renames_and_changes_to_existing_fields_need_review(
    mocker: MockerFixture,
) -> None:
    metrics = [
        {"type": "removed", "name": "renamarr.phase.duration"},
        {
            "type": "renamed",
            "old_name": "renamarr.scan.count",
            "new_name": "renamarr.scan.total",
        },
    ]
    mocker.patch(
        "subprocess.check_output",
        return_value=json.dumps({"changes": {"metrics": metrics}}),
    )
    before = {
        "metric renamarr.scan.duration": {"unit": "s", "instrument": "histogram"},
        "attribute renamarr.dry_run": {"type": "boolean"},
        "group renamarr.log": {"requirement renamarr.instance": "required"},
    }
    after = {
        "metric renamarr.scan.duration": {"unit": "ms", "instrument": "counter"},
        "attribute renamarr.dry_run": {"type": "string"},
        "group renamarr.log": {"requirement renamarr.instance": "opt_in"},
    }
    mocker.patch.object(diff, "_fields", side_effect=[before, after])
    summary = diff._compare(Path("base"))
    assert "Potentially breaking changes" in summary
    assert "migration notes and reviewer sign-off" in summary
    assert "removed / renamarr.phase.duration" in summary
    assert "renamed / renamarr.scan.count → renamarr.scan.total" in summary
    assert "unit / s → ms" in summary
    assert "instrument / histogram → counter" in summary
    assert "type / boolean → string" in summary
    assert "requirement renamarr.instance / required → opt_in" in summary


def test_diff_report_keeps_dynamic_labels_and_predicates_inert_in_console(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    diff._MATCHERS.write_text("""
[[live-check.matchers]]
id = "example"
sample_type = "log"
when = 'attributes["label"] == "sample: text"'
strict_attribute_groups = ["bound"]
""")
    summary = tmp_path / "summary"
    summary.write_text("Previous step\n")
    mocker.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)})
    mocker.patch.object(
        diff, "_summary", side_effect=lambda _: diff._compare(tmp_path / "base")
    )
    mocker.patch.object(
        diff,
        "_fields",
        return_value={"group bound": {"requirement fixture.field": "required"}},
    )
    mocker.patch(
        "subprocess.check_output",
        return_value=json.dumps(
            {
                "changes": {
                    "metrics": [
                        {
                            "type": "added",
                            "name": "pipe | tick ` [label]: text\nnext\x1b",
                        }
                    ]
                }
            }
        ),
    )
    diff._main()
    captured = capsys.readouterr()
    assert (
        r"metrics / added / pipe | tick ` \x5blabel]\x3a text\nnext\x1b" in captured.out
    )
    assert r'attributes\x5b"label"] == "sample\x3a text"' in captured.out
    assert not captured.err
    markdown = summary.read_text()
    assert markdown.startswith("Previous step\n")
    assert r"metrics / added / pipe | tick ` [label]: text\nnext\x1b" in markdown
    assert 'attributes["label"] == "sample: text"' in markdown


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (
            subprocess.CalledProcessError(128, "private", stderr=b"private"),
            "Telemetry comparison failed (exit 128).",
        ),
        (ValueError("private"), "Could not complete the telemetry comparison report."),
    ],
)
def test_comparison_error_omits_raw_subprocess_diagnostics(
    error: Exception, message: str, mocker: MockerFixture
) -> None:
    mocker.patch.object(diff, "_summary", side_effect=error)
    with pytest.raises(SystemExit) as failure:
        diff._main()
    assert failure.value.code == message


def test_optional_log_field_is_an_addition_but_obligations_need_review() -> None:
    subject = "group renamarr.log"
    before: diff.Fields = {
        subject: {"requirement old": "recommended", "requirement conditional": "opt_in"}
    }
    after: diff.Fields = {
        subject: {
            "requirement optional": "opt_in",
            "requirement required": "required",
            "requirement conditional": {"conditionally_required": "when configured"},
        }
    }
    additions, review = diff._field_changes(before, after)
    assert additions == ["group renamarr.log / requirement optional / absent → opt_in"]
    assert set(review) == {
        "group renamarr.log / requirement old / recommended → absent",
        "group renamarr.log / requirement required / absent → required",
        "group renamarr.log / requirement conditional / opt_in → {'conditionally_required': 'when configured'}",
    }


def test_matcher_binding_requires_only_added_required_fields(
    mocker: MockerFixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    matcher = Path("matcher.toml")
    matcher.write_text("""
[[live-check.matchers]]
id = "fixture"
sample_type = "resource"
when = "true"
strict_attribute_groups = ["bound"]
[[live-check.matchers]]
id = "no-group"
sample_type = "span"
when = "true"
signal = "fixture.span"
""")
    mocker.patch.object(diff, "_MATCHERS", matcher)
    old: diff.Fields = {
        "group bound": {"requirement old": "required", "requirement new": "recommended"}
    }
    new: diff.Fields = {
        "group bound": {"requirement old": "required", "requirement new": "required"},
        "group unbound": {"requirement ignored": "required"},
    }
    assert diff._validator_changes(matcher, old, new) == [
        "fixture / sample_type = 'resource' / when = 'true' / bound / newly required: new"
    ]
    assert diff._validator_changes(matcher, new, new) == []
    baseline = tmp_path / "baseline"
    baseline.mkdir()
    (baseline / matcher).write_text(matcher.read_text())
    mocker.patch.object(diff, "_fields", side_effect=[old, new])
    mocker.patch("subprocess.check_output", return_value=b'{"changes": {}}')
    summary = diff._compare(baseline)
    assert "### Validator changes requiring review" in summary
    assert "newly required: new" in summary
    contract, validator = summary.split("### Validator changes requiring review")
    assert "group bound / requirement new / recommended → required" in contract
    assert "fixture / sample_type" not in contract
    assert "fixture / sample_type" in validator


def test_only_the_renamarr_resource_checker_enforces_an_ordinary_binding(
    tmp_path: Path,
) -> None:
    matcher = tmp_path / "matcher.toml"
    matcher.write_text("""
[[live-check.matchers]]
id = "renamarr.resource"
sample_type = "resource"
attribute_groups = ["renamarr.resource"]

[[live-check.matchers]]
id = "other.resource"
sample_type = "resource"
attribute_groups = ["renamarr.resource"]

[[live-check.matchers]]
id = "renamarr.log"
sample_type = "log"
attribute_groups = ["renamarr.log"]
""")
    fields: diff.Fields = {
        "group renamarr.resource": {"requirement service.name": "required"},
        "group renamarr.log": {"requirement fixture.log": "required"},
    }
    assert diff._bindings(matcher, fields) == {
        ("renamarr.resource", "resource", "true", "renamarr.resource"): {"service.name"}
    }


def test_diff_report_omits_summary_path_on_write_failure(
    mocker: MockerFixture, tmp_path: Path
) -> None:
    mocker.patch.object(diff, "_summary", return_value="Synthetic report")
    mocker.patch.dict(
        os.environ, {"GITHUB_STEP_SUMMARY": str(tmp_path / "private\npath" / "summary")}
    )
    with pytest.raises(SystemExit) as failure:
        diff._main()
    assert failure.value.code == "Could not complete the telemetry comparison report."
