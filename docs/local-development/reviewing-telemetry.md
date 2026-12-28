# Reviewing telemetry

Open **Repository checks** on the pull request and read **Telemetry registry changes** in the job summary. The `telemetry` job compares the proposed merge with the pull request's base commit. Both registries use the same Weaver CLI pinned in `mise.toml`.

## Decide whether to merge

- **Additions** can usually proceed once the checks pass. Check that new labels have a bounded set of values and expose no sensitive data.
- **Potentially breaking changes** need review even when CI passes. Look for removed or renamed signals, changes to units or instruments, and changes to field types, values or requirements. A rename can appear as a removal and an addition. Check the two lists together.
- **Validator changes requiring review** lists newly enforced requirements from the matcher files and resolved registries. Review the matcher ID, sample type, predicate and affected fields. Weaver enforces group requirements through `strict_attribute_groups`. An ordinary `attribute_groups` binding allows those attributes. Renamarr's live checker also checks required fields on every resource matched by its unconditional resource rule across traces, logs and metrics. This section can change while the production wire contract stays the same.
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
mise run telemetry-integration
mise run telemetry-docs-check
mise run telemetry-live-check
```

The diff compares your working tree with `origin/main`. To review only uncommitted registry edits, run `TELEMETRY_BASE=HEAD mise run telemetry-diff`. Weaver reports names and deprecations. The review template also compares resolved fields, including requirements inherited from shared groups and enum deprecation and replacement metadata. The integration suite exercises the same entry point with temporary Git registries and the pinned Weaver version.

Edit definitions in `otel/semantic-conventions/`. Run `mise run telemetry-generate` and commit the updated reference with the change. If a metric changes, update its examples in `otel/metric-examples.json` and check the exported values in the delivery tests.

## Interpret live-check findings

The delivery tests send synthetic OTLP data to a local receiver. Weaver checks the captured spans, logs and metrics, including runs with trace exclusions. Expect the negative control to detect a deliberate type mismatch on `renamarr.dry_run`. Each invalid metric example must produce its expected findings on the intended metric and field or property. The unexpected-label example also expects Weaver’s missing-attribute and namespace findings on that same label because it is absent from the resolved metric registry.

Weaver checks each resource against the `renamarr.resource` group in `otel/semantic-conventions/resources.yaml`. The delivery tests also check that traces, logs and metrics share the same service identity and SDK metadata. The tests check `service.name`, `service.instance.id`, `telemetry.sdk.language`, `telemetry.sdk.name` and `telemetry.sdk.version`. They replay resources both with and without `service.namespace`, which is recommended and can be set through `OTEL_RESOURCE_ATTRIBUTES`. Unexpected findings in either replay fail the check. The dedicated namespace-free replay reuses deliveries already included in the main report. Its failures appear in a separate section, so the delivery totals count each finding once. An isolated resource with a removed `service.name` exercises the unconditional matcher. The checker compares the matched resource’s fields with the resolved requirements because Weaver 0.30 reports the group match without reporting missing resource fields.

Treat **Failure** rows as regressions. Fix the export or its definition and rerun the checks. Stability notices and absent conditional fields stay advisory because the registry includes developing signals and Weaver cannot evaluate conditions written in prose. Missing opt-in fields on spans and logs are also advisory.

Exceptions require a winning, scope-qualified Weaver matcher and evidence on the owning span.

| Finding                                              | Owner and evidence                                                                                                                                                                                                                                                                            |
| ---------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `deprecated` on `http.method` and `http.status_code` | Matched urllib3 HTTP client spans carrying the legacy keys.                                                                                                                                                                                                                                   |
| `illegal_namespace` on `renamarr.command.id`         | The matched command wait or its matched HTTP command-status request. The latter must carry the command-status operation and route template.                                                                                                                                                   |
| `undefined_enum_variant` on `error.type`             | A matched HTTP client error with a status string that agrees with the observed HTTP status, or `transport_error` without an HTTP error status. Application exceptions require a matched failed span and an evidenced class, such as `ArrOperationError` on an item or `ValueError` on a scan. |

The delivery fixtures also exercise trace exclusions. The HTTP and command attribute migrations are tracked in [issue #862](https://github.com/hollanbm/renamarr/issues/862).

## Why Python registrations stay handwritten

Keep the ten instrument registrations in `WorkflowMetrics` in `src/renamarr/telemetry/metrics.py`. Weaver runs during development and CI. The production image needs neither Weaver nor the registry.

A trial generated Python registrations for `renamarr.scan.count` and `renamarr.scan.duration` from the resolved metric names, instruments and units. Two runs produced byte-identical files. A mock `Meter` received the same `create_counter` and `create_histogram` calls as the handwritten class.

With both implementations, `ty` rejected `record` on the counter and `add` on the histogram. It accepted an unregistered attribute key in both, so the export checks remain necessary.

Generation removed two repeated definitions. Adopting it would add a template, a mapping from `scan_count` to the existing `scans` attribute, regeneration and a stale-output check. Revisit generation separately if another consumer needs the same definitions or if registrations repeatedly drift from the registry.
