import os
import runpy
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from scripts import build_docs


@pytest.mark.parametrize(
    ("channel", "version", "tag"),
    [
        ("release", "", None),
        ("release", "abc1234", None),
        ("release", "6.0.0", "6.0.0"),
        ("preview", "abc1234", "main"),
    ],
)
def test_build_uses_channel_settings_and_matching_pages(
    channel: str, version: str, tag: str | None, tmp_path: Path, mocker: MockerFixture
) -> None:
    (tmp_path / "guides").mkdir()
    for page in ("index.md", "guides/index.md", "guides/setup.md"):
        (tmp_path / page).touch()
    mocker.patch.dict(os.environ, DOCS_VERSION=version, OTHER_DOCS=str(tmp_path))
    mocker.patch.object(sys, "argv", ["build_docs.py", channel])
    mocker.patch("subprocess.check_output", return_value="def5678\n")

    def check_build(command: list[str], *, check: bool) -> None:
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
            "/preview/" if channel == "preview" else "/renamarr/"
        )
        assert project["extra"] == {
            "channel": channel,
            "revision": version or "def5678",
            "other_pages": ["guides/", "guides/setup/"],
        }
        paths = project["markdown_extensions"]["pymdownx"]["snippets"]["base_path"]
        if tag is None:
            assert paths == ["example"]
        else:
            generated, original = paths
            assert original == "example"
            for source in Path(original).rglob("docker-compose.yml"):
                file = source.relative_to(original)
                assert (
                    f"ghcr.io/hollanbm/renamarr:{tag}"
                    in (Path(generated) / file).read_text()
                )

    build = mocker.patch("subprocess.run", side_effect=check_build)
    build_docs.main()
    build.assert_called_once()


def test_cli_cleans_up_generated_inputs_when_zensical_fails(
    mocker: MockerFixture,
) -> None:
    mocker.patch.object(sys, "argv", ["build_docs.py", "preview"])
    mocker.patch.dict(os.environ, DOCS_VERSION="abc1234")
    temporary_paths: list[Path] = []

    def fail_build(command: list[str], *, check: bool) -> None:
        config = Path(command[-1])
        project = tomllib.loads(config.read_text())["project"]
        snippets = project["markdown_extensions"]["pymdownx"]["snippets"]
        temporary_paths.extend([config, Path(snippets["base_path"][0])])
        raise subprocess.CalledProcessError(1, command)

    mocker.patch("subprocess.run", side_effect=fail_build)
    with pytest.raises(subprocess.CalledProcessError):
        runpy.run_path("scripts/build_docs.py", run_name="__main__")
    assert all(not path.exists() for path in temporary_paths)
