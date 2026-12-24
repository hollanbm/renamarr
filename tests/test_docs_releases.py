import subprocess

import pytest
from pytest_mock import MockerFixture

from scripts.docs_releases import checkouts, release_tags


def test_archive_starts_at_first_documented_release_and_sorts_numerically() -> None:
    published = [
        "6.2.0",
        "6.10.0",
        "5.0.9",
        "5.1.0",
        "7.0.0",
        "7.1.0-rc1",
        "../invalid",
    ]
    assert release_tags("7.0.0", published) == ["7.0.0", "6.10.0", "6.2.0", "5.1.0"]
    assert release_tags("6.2.0", published)[0] == "6.2.0"


def test_incomplete_inventory_cannot_replace_latest() -> None:
    with pytest.raises(ValueError, match="Latest release missing"):
        release_tags("7.0.0", ["5.1.0"])


def test_worktrees_use_exact_tags_and_are_removed_after_build(
    mocker: MockerFixture,
) -> None:
    run = mocker.patch("subprocess.run")
    with checkouts(["5.1.0", "6.0.0"]) as sources:
        assert list(sources) == ["5.1.0", "6.0.0"]
        for call, (tag, path) in zip(run.call_args_list, sources.items(), strict=True):
            assert call == mocker.call(
                ["git", "worktree", "add", "--detach", path, f"refs/tags/{tag}"],
                check=True,
            )
    assert run.call_args_list[2:] == [
        mocker.call(["git", "worktree", "remove", path], check=True)
        for path in reversed(sources.values())
    ]


def test_missing_tag_cleans_up_completed_checkouts(mocker: MockerFixture) -> None:
    run = mocker.patch(
        "subprocess.run",
        side_effect=[None, subprocess.CalledProcessError(1, "git"), None],
    )
    with pytest.raises(subprocess.CalledProcessError), checkouts(["5.1.0", "6.0.0"]):
        pytest.fail("Missing tags must stop the build")
    run.assert_called_with(
        ["git", "worktree", "remove", run.call_args_list[0].args[0][4]], check=True
    )
