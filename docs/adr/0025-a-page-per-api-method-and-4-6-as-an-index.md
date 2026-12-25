---
status: accepted
amends: 0009, 0024
---

# A page per API method, and 4.6 as an index

ADR-0009 gave each App's SDS a service page per repo, with the whole spec, and a page per API path, with each method's text, sequence diagram and Field Mapping. In a walkthrough of v2.21 with a real workspace, Publish refused the service page of pay-api at 184 KB: it held both whole specs, `inbound-v1.yaml` (103 KB) and `test-v1.yaml` (24 KB). That is over `max_page_kb`, more than the agent can carry to Confluence in one call. `inbound-v1.yaml` alone would have been about 150 KB, so a single large spec could already hit this before v2.21. The path pages showed each method as written, with its `$ref`s, and the schemas behind them were only in the whole spec on the service page. The DEV used to write these pages by hand. Each one held one API's spec, tables of its parameters and fields, and its sequence diagram, which is what readers use to understand how an API works.

- **4.6 is an index.** It has one table per micro service, the template's `No | API Spec / Swagger | Description | Link | Remark`. Each row is a method with its summary, linked to the method's page, and the spec file on GitHub at the commit it was read at. It holds no detail.
- **`Micro Service <repo>` is short.** It has the repo's spec files and the same table, one per file, and lists the methods removed. It no longer holds the whole spec.
- **One page per method and path**, `<repo> <METHOD> <path>`. It holds the method's summary and description, a table of its parameters (path, query, header and cookie, the path item's included), its request body and each response as a table of fields (a table shared by several responses shown once), its sequence diagrams (every Intent's view of the method, newest first), its current Field Mapping, and the method as written in an expand. A field table follows the schema's `$ref`s, `allOf`, arrays (`a[].b`) and nested objects. It gives each field's type, whether it is required, its rules (values, lengths, ranges, pattern, default) and its description. A schema met again inside itself is named, not opened again.
- **The helper reads the spec as data.** JSON is parsed. Block-style YAML is read by a small reader in the standard library, which covers mappings, sequences, plain, quoted and block scalars, flow collections and comments. It refuses anchors, aliases, tags and merge keys, so the spec is not read wrong. When a file can't be read as data, its method pages show the method as written, without tables.
- **Pages from before keep their IDs.** At the first Publish after v2.21, each path page becomes the page of the path's first method: same page ID, new title, which Accept lists for the DEV once as a renamed page. The path's other methods get new pages. A path no longer in the spec keeps its `[DELETED]` page, as before.

## Considered Options

- **The schemas each method uses, as written, on its page.** Rejected after the walkthrough: they repeated the field tables, and made `POST /api/v1/createTask` 112 KB. The tables show the same fields, and the file's link shows it as written.
- **One page per path.** Rejected because a path with several methods then holds them all, and the DEV found one API per page the useful size.
- **The whole spec on a page of its own per file.** Rejected because `inbound-v1.yaml` alone is over `max_page_kb`. The spec is linked on GitHub instead.
- **A YAML library.** Rejected because the helper uses the standard library only. The reader was checked against PyYAML on 49 OpenAPI files from the team's repos. They matched, except for timestamps, which the reader keeps as text.

## Consequences

- The ledger records a repo's `endpoints` (`GET /payments`) and their slugs and removals, instead of `paths`. A ledger from before v2.21 is converted at the next Publish to the App, and keeps its removed paths under `legacy`.
- Intent pages link "Current" and "Whole method" to the method's page.
- A sequence diagram reaches a method's page only through the API column of its Intent's Diagrams table. Diagrams drawn while the repo had no `api_spec` are tied afterwards by the DEV with `factoryctl sds tie`, which records them in the ledger. The trail is left as it was.
- The spec file link names GitHub only when the repo's `origin` is on GitHub. The link is built from the host and the repo's path, never with a user name or token from the URL.
- A large method can still be over `warn_page_kb`. One App's largest is 82 KB. Its request body table and its Field Mapping are both long.
