# Testing the site

Run the browser tests from the repository root. This [builds release and preview](writing-documentation.md#preview-and-build) from your working tree and tests them in Chromium, Firefox and WebKit.

```shell
mise run docs-test
```

Pre-commit runs `mise run docs-test` when you stage changes under `docs/`, `example/`, `overrides/` or `tests/docs/`, or edit `zensical.toml` or the documentation build scripts under `scripts/`.

The first test run downloads the three browsers. Each of three pytest workers serves a copy of the site on a temporary loopback port. Browser tests use fresh contexts and block external requests. No running Renamarr instance or credentials are needed. The application tests run separately.

The suite checks links, anchors, navigation, search indexes, channel switches and metadata across both builds. It exercises keyboard and pointer interactions and checks overflow at desktop, tablet and phone widths in all three engines. Chromium also checks clipboard contents, runs automated accessibility checks in both themes and compares screenshots of the preview home and Instances pages.

## Test published releases

To test the same archive that Pages publishes, sign in to the GitHub CLI and make sure your checkout has the release tags. Run these commands from the repository root.

```shell
git fetch origin --tags
mise run docs-test-full
```

This task reads the published stable releases from GitHub, builds each tag in a temporary worktree and uses your checkout for the preview. It tests the assembled site under `site/pages/` without publishing.

Every build with an archive checks links, navigation, metadata, search indexes and version picker destinations on every page. In each browser, it also searches each historical version, opens its installation guide, checks the image tag and unsupported warning, then follows the link back to latest. Redirect checks cover old bookmarks and the latest tag.

Layout and accessibility checks always cover the release and preview. The full suite adds every archived page to those checks. Pytest distributes batches of ten pages across three workers.

## When CI runs

| Change or event                                                                   | Checks                                      | Publishes           |
| --------------------------------------------------------------------------------- | ------------------------------------------- | ------------------- |
| Pull request changing guides or examples, or a prerelease                         | Both channels from the checkout             | No                  |
| Push to `main` changing guides or examples                                        | Latest, preview and archive checks          | Yes                 |
| Shared templates, build tools, browser tests, dependencies or publishing workflow | Full suite with tagged releases             | On pushes to `main` |
| Stable release                                                                    | Full suite on `main`                        | Yes                 |
| Weekly Sunday run                                                                 | Full suite on `main`                        | No                  |
| Unrelated changes                                                                 | Skip documentation builds and browser setup | No                  |

To run the full suite manually, select **Documentation** in GitHub Actions and enable **Run all checks without publishing**. A manual run on `main` publishes by default. Other branches only validate.

## Rerun a single test

Once both builds and the browsers are available, use a test name and browser to narrow the run. This example checks keyboard navigation in Firefox.

```shell
uv run --locked --isolated --only-group docs-test pytest tests/docs -k keyboard --browser firefox
```

## Inspect failures

If a build or test fails, the current deployment stays online. The Documentation workflow sends the Playwright JUnit report to Codecov Test Analytics even when tests fail. These results do not affect Python code coverage.

Find the report at `output/playwright/junit.xml` or download the artifact named `docs-tests-<run_id>-<run_attempt>` from the workflow run within seven days. Failed browser tests retain traces and screenshots. For video, enable **Keep videos of failing browser tests** on a manual run or add `--video=retain-on-failure` to the pytest command. To inspect a trace, run `uv run --locked --isolated --only-group docs-test playwright show-trace` and open the corresponding `trace.zip`.

## Compare browser setups

The Documentation job summary shows build, browser setup and test times, page and archive counts, and the 20 slowest pytest phases. Check those times first to identify which step needs attention.

Use the manual **Documentation benchmark** workflow to compare the Playwright CLI with Microsoft's Playwright image on the same commit. Check that the image version in `.github/workflows/docs-benchmark.yaml` matches Playwright in `uv.lock`. Each configuration builds both channels from the checkout. The benchmark also compares the default three workers with work stealing on three and four workers. It never publishes or sends results to Codecov.

Start with one sample per configuration. For a decision, enable **Run five samples per configuration instead of one**. This starts 20 benchmark jobs. Compare the median times for complete jobs, including image pulls, after all five samples pass for each configuration. Keep the CLI and default scheduler unless an alternative saves at least 10% with the same coverage and reliability.

## Reviewing visual changes

Keep `tests/docs/snapshots/` in Git. Its four PNGs define the expected Chromium layouts for the desktop home page and mobile Instances page in light and dark modes. Local tests and CI compare against the same files. Generated reports, screenshots and traces belong in `output/playwright/`, which Git ignores.

On failure, compare `expected.png`, `actual.png` and `difference.png` under `output/playwright/results/` before updating anything. A new navigation link can shift the home page sidebar even when the page text stays the same. If the change is unexpected, investigate the layout first. If only CI fails, compare its artifacts and try reproducing with the same operating system and browser version as CI.

Snapshots use bundled Roboto, hide the platform scrollbar and replace the changing preview revision. The check compares average colors in 8 × 8 pixel tiles. It flags a change when more than 0.25% of tiles differ by more than 24 in any RGB channel.

For an intentional change, rebuild the preview and regenerate only the affected baselines. This example updates both home page themes. Replace `home` with `instances` for the mobile page.

```shell
mise run docs-preview
UPDATE_DOCS_SNAPSHOTS=1 uv run --locked --isolated --only-group docs-test pytest tests/docs/test_docs_visual.py -k home --browser chromium
```

Review each changed PNG, then run `mise run docs-test` with `UPDATE_DOCS_SNAPSHOTS` unset. The update command overwrites the selected baselines before comparing them, so a passing update alone cannot validate the change. Commit the reviewed PNGs alongside the change that caused them. CI never updates the references.
