# Reviewing telemetry

Open **Repository checks** on the pull request and read **Telemetry registry changes** in the job summary. The `telemetry` job compares the proposed merge with the pull request's base commit. Both registries use the same Weaver CLI pinned in `mise.toml`.

## Decide whether to merge

- **Additions** can usually proceed once the checks pass. Check that new labels have a bounded set of values and expose no sensitive data.
- **Potentially breaking changes** need review even when CI passes. Look for removed or renamed signals, changes to units or instruments, and changes to field types, values or requirements. A rename can appear as a removal and an addition. Check the two lists together.
- **No telemetry contract changes detected** means the compared names and fields match. Review changes to when measurements are recorded or what they count separately.
- **Initial telemetry baseline** means the base commit has no registry. Review the full [telemetry reference](../configuration/opentelemetry/reference.md). A missing base commit fails the check.

**Block the merge** if a check fails or a breaking change lacks migration notes and explicit reviewer sign-off. For an intentional break, list the old and new definitions in the PR, identify affected dashboards, alerts and queries, and show how to update and verify them. Put the migration instructions and rollout order in the release notes.

For example, if a duration changes from seconds to milliseconds, a five-second alert threshold changes from `5` to `5000`. Update the chart unit and alert together. Check a known five-second sample before switching the alert, and keep historical data in the old unit separate.

## Run the checks locally

After [installing the development tools](index.md#requirements), run these commands from the repository root.

```shell
git fetch origin
mise run telemetry-check
mise run telemetry-diff
mise run telemetry-docs-check
mise run telemetry-live-check
```

The diff compares your working tree with `origin/main`. To review only uncommitted registry edits, run `TELEMETRY_BASE=HEAD mise run telemetry-diff`. Weaver reports names and deprecations. The review template also compares resolved fields, including requirements inherited from shared groups.

Edit definitions in `otel/semantic-conventions/`. Run `mise run telemetry-generate` and commit the updated reference with the change. If a metric changes, update its examples in `otel/metric-examples.json` and check the exported values in the delivery tests.

## Interpret live-check findings

The delivery tests send synthetic OTLP data to a local receiver. Weaver checks the captured spans, logs and metrics, including runs with trace exclusions. Expect the negative control to detect a deliberate type mismatch on `renamarr.dry_run`. The invalid metric examples must also produce their expected findings.

Treat **Failure** rows as regressions. Fix the export or its definition and rerun the checks. Stability notices and absent conditional fields stay advisory because the registry includes developing signals and Weaver cannot evaluate conditions written in prose. Missing opt-in fields on spans and logs are also advisory.

The following exceptions apply only to the listed signal, finding and field. Review them when changing the registry or instrumentation.

| Signal   | Finding                  | Fields and reason                                                                                                                                                                                 |
| -------- | ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Span     | `deprecated`             | urllib3 can emit the legacy `http.method` and `http.status_code` keys. Renamarr accepts both HTTP naming conventions.                                                                             |
| Span     | `illegal_namespace`      | `renamarr.command.id` identifies one command. Renamarr also exports the parent key `renamarr.command` for the command kind.                                                                       |
| Span     | `undefined_enum_variant` | `error.type` can carry HTTP status strings and exception class names beyond the registry's example values.                                                                                        |
| Resource | `missing_attribute`      | The application registry omits the shared resource fields `service.name`, `service.namespace`, `service.instance.id`, `telemetry.sdk.name`, `telemetry.sdk.language` and `telemetry.sdk.version`. |

## Why Python registrations stay handwritten

Keep the ten instrument registrations in `WorkflowMetrics` in `src/renamarr/telemetry/metrics.py`. Weaver runs during development and CI. The production image needs neither Weaver nor the registry.

A trial generated Python registrations for `renamarr.scan.count` and `renamarr.scan.duration` from the resolved metric names, instruments and units. Two runs produced byte-identical files. A mock `Meter` received the same `create_counter` and `create_histogram` calls as the handwritten class.

With both implementations, `ty` rejected `record` on the counter and `add` on the histogram. It accepted an unregistered attribute key in both, so the export checks remain necessary.

Generation removed two repeated definitions. Adopting it would add a template, a mapping from `scan_count` to the existing `scans` attribute, regeneration and a stale-output check. Revisit generation separately if another consumer needs the same definitions or if registrations repeatedly drift from the registry.
