# Trace exclusions

You can [hide titles, paths and server details](#hide-media-and-server-details) and still see how long each step took. Set `RENAMARR_TRACE_EXCLUDE` to choose what Renamarr leaves out of [traces](traces.md). The list starts empty and applies in [both trace modes](trace-detail.md).

## Excluding fields or disabling instrumentation

Use an exclusion to hide a field wherever it appears in the trace. To remove a whole step, [turn off that tracing feature](instrumentation.md).

| Area     | `RENAMARR_TRACE_EXCLUDE`                                                                                                           | `OTEL_PYTHON_DISABLED_INSTRUMENTATIONS`                                          |
| -------- | ---------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| HTTP     | `http` removes request and response details while keeping HTTP spans and summaries. Use `host` to also hide the hostname and port. | `urllib3` disables HTTP spans, summaries and trace header injection by Renamarr. |
| Commands | `commands` hides command details while keeping wait timings.                                                                       | `renamarr_polling` disables wait spans. HTTP polls can still carry command IDs.  |
| Media    | `titles,paths,ids` removes media details from item and HTTP spans.                                                                 | `renamarr_items` disables item spans. HTTP spans can still carry media details.  |

## Hide media and server details

This example keeps timings, HTTP status codes, route templates and batch counts while removing media titles, paths, IDs, hostnames, instance names and error details.

```yaml
environment:
  OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: http://alloy:4318/v1/traces
  RENAMARR_TRACE_EXCLUDE: titles,paths,ids,host,instance,errors
```

## Combine both settings

To investigate slow commands, keep wait timings and individual HTTP polls. Disable item spans and hide media details and command IDs on the remaining spans.

```yaml
environment:
  OTEL_EXPORTER_OTLP_TRACES_ENDPOINT: http://alloy:4318/v1/traces
  RENAMARR_TRACE_DETAIL: full
  OTEL_PYTHON_DISABLED_INSTRUMENTATIONS: renamarr_items
  RENAMARR_TRACE_EXCLUDE: titles,paths,ids
```

For example, a poll still shows `GET /api/v3/command/{id}` and its status code. The `ids` exclusion removes the actual request path, query string and `renamarr.command_id`. The wait span still shows the poll count.

## Field categories

**Exclusions remove whole fields.** A title can still appear in `renamarr.media.path` when you exclude only `titles`. Use `titles,paths` together to hide both. If your reverse proxy includes the instance name in the URL path, use `instance,paths` to remove both the name and the path from traces.

| Category   | Fields removed from traces                                                                   |
| ---------- | -------------------------------------------------------------------------------------------- |
| `titles`   | Media titles and batch descriptions, which can also contain titles                           |
| `paths`    | Media folder paths, batch root folders, and HTTP request paths                               |
| `ids`      | Media, file, and command IDs, plus request paths and query strings that can contain IDs      |
| `host`     | Arr hostnames or IP addresses and ports                                                      |
| `instance` | Configured Arr instance name                                                                 |
| `batches`  | Batch descriptions, root folders, counts, and ID lists                                       |
| `commands` | Command category, ID, poll count, and request paths that can contain command IDs             |
| `query`    | HTTP query parameters                                                                        |
| `http`     | URL scheme, request path, query, protocol version, body sizes, content types, and user agent |
| `errors`   | Error type, exception message, and command failure reason                                    |

Categories are case-insensitive. Renamarr ignores surrounding whitespace and rejects unknown categories at startup when tracing is enabled. Any exclusion also removes free-form exception messages because they can repeat excluded values.

Exclusions preserve span names, trace and span IDs, outcomes, HTTP methods, status codes and route templates. SDK attribute limits can still drop fields or shorten text on any span, including HTTP spans.

## Exported data

**Arr API keys are always excluded.** Renamarr removes API key query parameters and redacts the active key from text fields. Exported spans omit raw request and response bodies, complete headers, URL credentials and stack traces.

- **Media.** Item spans and their HTTP requests carry `renamarr.media.title`, `renamarr.media.path`, and `renamarr.media.id`. The path is the current movie or series folder. Compact traces retain these fields on slow or failed item requests.
- **Batches and commands.** Submissions, waits, and status requests share `renamarr.batch.*` fields for the affected items and files. Command waits and polls share the command kind (`renamarr.command`) and the integer ID assigned by the Arr instance (`renamarr.command_id`). Command metrics use only the kind to identify the command.
- **HTTP.** Item and HTTP spans identify the configured host in `server.address`. HTTP spans include `server.port`, `url.scheme`, `url.path`, and `url.query` when available. For example, a poll can have the route template `/api/v3/command/{id}` and the actual path `/api/v3/command/42`. Body sizes describe byte counts only.
- **Errors.** Failed operations can include `error.type` and `exception.message`. For Arr API failures, Renamarr uses the response reason when available.

## Logs and resources

Scan spans and summary logs include `renamarr.dry_run`, `renamarr.file_renames.planned` and `renamarr.folder_renames.planned`. Dry runs keep proposed names and file paths local. Existing exclusions still apply to item spans.

Trace exclusions leave logs, metrics and resource attributes unchanged. OTLP logs include operational messages, service and instance names, phases and numeric counters. They omit media titles, paths, free-form `error` details and tracebacks. Renamarr redacts the active Arr API key and URL credentials from exported log attributes.

Every [metric](metrics.md) includes the service and configured instance name (`renamarr.instance`), even if you exclude `instance` from traces. Set `OTEL_METRICS_EXPORTER: none` to stop sending metrics.

Choose non-sensitive instance names and resource attributes. Check [local logs](../logging/output-formats.md#update-failure-alerts) for troubleshooting details. If you collect stdout or run a separate instrumentation agent, review its capture and export settings independently.
