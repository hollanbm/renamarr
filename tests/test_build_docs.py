import runpy
import subprocess
import sys
import tomllib
from contextlib import chdir, nullcontext
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from scripts import build_docs


@pytest.mark.parametrize("channel", ["release", "preview"])
def test_local_build_uses_working_tree_and_matching_pages(
    channel: str, mocker: MockerFixture
) -> None:
    mocker.patch.object(sys, "argv", ["build_docs.py", channel])
    mocker.patch("subprocess.check_output", return_value="def5678\n")

    def check_build(command: list[str], *, cwd: Path, check: bool) -> None:
        assert cwd == Path(".")
        assert check
        assert command[:-1] == [
            "zensical",
            "build",
            "--clean",
            "--strict",
            "--config-file",
        ]
        project = tomllib.loads(Path(command[-1]).read_text())["project"]
        assert project["site_dir"] == f"site/{channel}"
        assert project["site_url"].endswith(
            "/docs/main/" if channel == "preview" else "/renamarr/docs/"
        )
        extra = project["extra"]
        assert extra["channel"] == channel
        assert extra["revision"] == "def5678"
        assert [item["path"] for item in extra["versions"]] == ["", "main/"]
        for item in extra["versions"]:
            assert "configuration/" in item["pages"]
            assert "configuration/instances/" in item["pages"]
            assert "index/" not in item["pages"]
        paths = project["markdown_extensions"]["pymdownx"]["snippets"]["base_path"]
        if channel == "release":
            assert paths == ["example"]
            index = Path(project["docs_dir"]) / "archive.md"
            assert "[Latest · local build](/renamarr/docs/)" in index.read_text()
        else:
            generated, original = paths
            assert original == "example"
            for source in Path(original).rglob("docker-compose.yml"):
                file = source.relative_to(original)
                assert (
                    "ghcr.io/hollanbm/renamarr:main"
                    in (Path(generated) / file).read_text()
                )

    build = mocker.patch("subprocess.run", side_effect=check_build)
    build_docs.main()
    build.assert_called_once()


@pytest.mark.parametrize("rebuild", [True, False])
def test_pages_builds_each_release_once_and_promotes_previous_latest(
    tmp_path: Path, mocker: MockerFixture, rebuild: bool
) -> None:
    inventory = tmp_path / "tags"
    inventory.write_text("6.1.0\n6.0.0\n6.1.0\n5.1.0\n")
    mocker.patch.object(
        sys, "argv", ["build_docs.py", "pages", "--releases", str(inventory)]
    )
    mocker.patch("subprocess.check_output", return_value="def5678\n")
    tags = ["6.1.0", "6.0.0", "5.1.0"]
    sources = {tag: tmp_path / tag for tag in tags}
    checkout = mocker.patch.object(
        build_docs, "checkouts", return_value=nullcontext(sources)
    )
    build = mocker.patch.object(build_docs, "_build")
    assemble = mocker.patch.object(build_docs, "assemble")
    with chdir(tmp_path):
        if rebuild:
            Path("site/pages").mkdir(parents=True)
        build_docs.main()
        assert not Path("site/pages").exists()
    checkout.assert_called_once_with(tags)
    editions = [call.args[0] for call in build.call_args_list]
    assert [item.image for item in editions] == ["6.1.0", "main", "6.0.0", "5.1.0"]
    assert [item.path for item in editions] == [
        "",
        "main/",
        "archive/6.0.0/",
        "archive/5.1.0/",
    ]
    index = build_docs._archive_index("6.1.0", editions[2:])
    assert "[Latest · 6.1.0](/renamarr/docs/archive/6.1.0/)" in index
    assert "[6.0.0](/renamarr/docs/archive/6.0.0/)" in index
    assemble.assert_called_once_with(
        Path("site/pages"),
        sources["6.1.0"] / "site/release",
        Path("site/preview"),
        {tag: sources[tag] / "site/archive" for tag in tags[1:]},
        "6.1.0",
    )


def test_cli_cleans_up_generated_inputs_when_zensical_fails(
    mocker: MockerFixture,
) -> None:
    mocker.patch.object(sys, "argv", ["build_docs.py", "preview"])
    mocker.patch("subprocess.check_output", return_value="def5678\n")
    temporary_paths: list[Path] = []

    def fail_build(command: list[str], *, cwd: Path, check: bool) -> None:
        config = Path(command[-1])
        project = tomllib.loads(config.read_text())["project"]
        snippets = project["markdown_extensions"]["pymdownx"]["snippets"]
        temporary_paths.extend([config, cwd / snippets["base_path"][0]])
        raise subprocess.CalledProcessError(1, command)

    mocker.patch("subprocess.run", side_effect=fail_build)
    with pytest.raises(subprocess.CalledProcessError):
        runpy.run_path("scripts/build_docs.py", run_name="__main__")
    assert all(not path.exists() for path in temporary_paths)
