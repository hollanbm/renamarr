# Trace exclusions

Use `RENAMARR_TRACE_EXCLUDE` to remove fields from exported spans while keeping their timings. It applies to both [compact and full traces](trace-detail.md). By default, the exclusion list is empty.

## Excluding fields or disabling instrumentation

Choose an exclusion to hide data across spans. Choose an [instrumentation identifier](instrumentation.md) to stop recording a feature.

| Area     | `RENAMARR_TRACE_EXCLUDE`                                                                                                           | `OTEL_PYTHON_DISABLED_INSTRUMENTATIONS`                                          |
| -------- | ---------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| HTTP     | `http` removes request and response details while keeping HTTP spans and summaries. Use `host` to also hide the hostname and port. | `urllib3` disables HTTP spans, summaries and trace header injection by Renamarr. |
| Commands | `commands` hides command details while keeping wait timings.                                                                       | `renamarr_polling` disables wait spans. HTTP polls can still carry command IDs.  |
| Media    | `titles,paths,ids` removes media details from item and HTTP spans.                                                                 | `renamarr_items` disables item spans. HTTP spans can still carry media details.  |

## Hide media and server details

This example keeps timings, HTTP status codes, route templates and batch counts while removing media titles, paths, IDs, hostnames, instance names and error details.

```yaml
environment:
  OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
  RENAMARR_TRACE_EXCLUDE: titles,paths,ids,host,instance,errors
```

## Combine both settings

To investigate slow commands, keep wait timings and individual HTTP polls. Disable item spans and hide media details and command IDs on the remaining spans.

```yaml
environment:
  OTEL_EXPORTER_OTLP_ENDPOINT: http://alloy:4318
  RENAMARR_TRACE_DETAIL: full
  OTEL_PYTHON_DISABLED_INSTRUMENTATIONS: renamarr_items
  RENAMARR_TRACE_EXCLUDE: titles,paths,ids
```

For example, a poll still shows `GET /api/v3/command/{id}` and its status code. The `ids` exclusion removes the actual request path, query string and `renamarr.command.id`. The wait span still shows the poll count.

## Field categories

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

Categories are case-insensitive. Renamarr ignores surrounding whitespace and rejects unknown categories at startup when tracing is enabled. Any exclusion also removes free-form exception messages because they can repeat excluded values. Span names, trace and span IDs, outcomes, HTTP methods, status codes, and route templates remain available.

## Exported data

**Arr API keys are always excluded.** Renamarr removes API key query parameters and redacts the active key from text fields. It does not capture raw request or response bodies, complete headers, URL credentials, or stack traces.

- **Media.** Item spans and their HTTP requests carry `renamarr.media.title`, `renamarr.media.path`, and `renamarr.media.id`. The path is the current movie or series folder. Compact traces retain these fields on slow or failed item requests.
- **Batches and commands.** Submissions, waits, and status requests share `renamarr.batch.*` fields for the affected items and files. Command waits and polls also include `renamarr.command.id`.
- **HTTP.** Item and HTTP spans identify the configured host in `server.address`. HTTP spans include `server.port`, `url.scheme`, `url.path`, and `url.query` when available. For example, a poll can have the route template `/api/v3/command/{id}` and the actual path `/api/v3/command/42`. Body sizes describe byte counts only.
- **Errors.** Failed operations can include `error.type` and `exception.message`. For Arr API failures, Renamarr uses the response reason when available.

## Logs and resources

Trace exclusions do not change local logs, OTLP logs, or resource attributes. OTLP logs contain operational messages, instance and service names, phases, and numeric counters. Local logs can include troubleshooting details. Choose non-sensitive instance names and resource attributes. If you run a separate instrumentation agent, review its capture and export settings independently.
