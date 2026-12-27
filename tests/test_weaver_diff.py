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


def test_initial_registry_has_no_comparison(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    mocker.patch.dict(os.environ, {}, clear=True)
    command = mocker.patch("subprocess.check_output", return_value=b"")
    runpy.run_path(str(diff.__file__), run_name="__main__")
    command.assert_called_once_with(
        ["git", "ls-tree", "origin/main", "--", diff._REGISTRY]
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
        files.addfile(tarfile.TarInfo("manifest.yaml"))
    command = mocker.patch(
        "subprocess.check_output",
        side_effect=[b"registry", archive.getvalue(), b'{"changes": {"metrics": []}}'],
    )

    def generate(args: list[str | Path], *, check: bool) -> None:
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
        ["git", "archive", "abc123:otel/semantic-conventions"]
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
