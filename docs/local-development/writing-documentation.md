# Writing documentation

Edit Markdown under `docs/`. Use relative links to the target Markdown files, including `index.md` when linking to a section overview.

## Add a page

1. Create the Markdown file with a single top-level heading.
2. Add its path relative to `docs/` to the navigation in `zensical.toml`. For a section with subpages, put the section's `index.md` first, then list its guides in reading order.
3. Link to the page from the relevant overview. If you move content, update incoming links and preserve existing bookmarks.

The [installation guide](../getting-started/installation.md) includes the two files at the root of `example/`. Each [example page](../examples/index.md) includes `config.yml.example` and `docker-compose.yml` from its own subdirectory. Edit the tracked files to update the copyable examples. The preview build substitutes the `main` image tag. Published release builds use the release tag. Local release builds keep the checked-in tag.

## Maintain the configuration specification

When changing `src/config_schema.py`, update the annotated defaults in `example/config.full.yml.example` and the [editor schema](../config.schema.json) together. The [full specification](../configuration/specification.md) includes the YAML directly. Update its environment tables when process settings change.

Run `uv run --group test pytest --no-cov tests/test_config_specification.py` for a focused check. It validates every example against both schemas and compares the supported fields and defaults. The full test suite also runs these checks.

## Preview and build

| Task                    | Result                                                                                   |
| ----------------------- | ---------------------------------------------------------------------------------------- |
| `mise run docs`         | Serve the current checkout locally with live reload.                                     |
| `mise run docs-build`   | Check links and build release pages under `site/release/`.                               |
| `mise run docs-preview` | Build preview pages under `site/preview/` with the warning banner and indexing disabled. |
| `mise run docs-test`    | Build both channels and run Playwright in Chromium, Firefox and WebKit.                  |

These tasks run Zensical in an isolated uv environment. Both local builds use your working tree. Run the [site tests](testing-the-site.md) to check navigation, links and layout in both builds.

## Publishing to GitHub Pages

Pull requests and prereleases validate both channels from the same checkout. Pushes to `main` and stable releases publish both channels together after the tests pass.

The workflow runs `scripts/build_docs.py` from `main` in each checkout. The release build reads the latest stable tag's documentation, configuration and examples. The preview build reads those files from `main`. Each build uses `OTHER_DOCS` to find matching pages in the other channel and `DOCS_VERSION` or the short Git revision for its banner.
