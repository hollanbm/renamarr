from pathlib import Path

from scripts.docs_site import assemble


def test_promotion_replaces_redirect_with_archived_content(tmp_path: Path) -> None:
    release = tmp_path / "release"
    preview = tmp_path / "preview"
    for directory in (release, preview):
        (directory / "guide").mkdir(parents=True)
        (directory / "guide/index.html").write_text("Guide")
        (directory / "index.html").write_text(directory.name)
    (release / "config.schema.json").write_text("{}")
    (release / "404.html").write_text("Missing")
    for tag, history in (("6.0.0", {}), ("6.1.0", {"6.0.0": release}), ("", {})):
        project = tmp_path / f"site-{tag}"
        assemble(project, release, preview, history, tag)
        assert (project / "404.html").read_text() == "Missing"
        assert (project / "config.schema.json").read_text() == "{}"
        assert (project / "docs/main/index.html").read_text() == "preview"
        assert (
            'href="/renamarr/docs/main/"'
            in (project / "preview/index.html").read_text()
        )
        assert (
            'href="/renamarr/docs/guide/"' in (project / "guide/index.html").read_text()
        )
        archive = project / "docs/archive"
        if tag:
            assert (
                'href="/renamarr/docs/"' in (archive / tag / "index.html").read_text()
            )
            assert (archive / tag / "config.schema.json").read_text() == "{}"
        else:
            assert not archive.exists()
        if history:
            assert (archive / "6.0.0/guide/index.html").read_text() == "Guide"
