# Writing documentation

Edit Markdown under `docs/`. Use relative links to the target Markdown files, including `index.md` when linking to a section overview.

## Add a page

1. Create the Markdown file with a single top-level heading.
2. Add its path relative to `docs/` to the navigation in `zensical.toml`. For a section with subpages, put the section's `index.md` first, then list its guides in reading order.
3. Link to the page from the relevant overview. If you move content, update incoming links and preserve existing bookmarks.

The [recurring](../getting-started/installation.md) and [external scheduler](../getting-started/external-scheduler.md) guides include the tracked configuration and Compose files under `example/` at build time. Edit those files to change the examples.

## Preview and build

| Task                    | Result                                                                                   |
| ----------------------- | ---------------------------------------------------------------------------------------- |
| `mise run docs`         | Serve the current checkout locally with live reload.                                     |
| `mise run docs-build`   | Check links and build release pages under `site/release/`.                               |
| `mise run docs-preview` | Build preview pages under `site/preview/` with the warning banner and indexing disabled. |
| `mise run docs-test`    | Build both channels and run Playwright in Chromium, Firefox and WebKit.                  |

These tasks run Zensical in an isolated uv environment. Both local builds use your working tree. Run the [site tests](testing-the-site.md) to check navigation, links and layout in both builds.

## Publishing to GitHub Pages

Pull requests and prereleases run validation only. On `main`, the documentation workflow checks whether the latest stable release includes `scripts/build-docs.sh`.

- If the script is missing, the workflow builds and tests both channels from the same checkout without publishing.
- Once the script is present, pushes to `main` and stable releases publish both channels together after the tests pass. Release documentation comes from the latest stable tag and preview documentation comes from `main`.
