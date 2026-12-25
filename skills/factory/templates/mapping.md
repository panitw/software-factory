# Field Mapping: {{repo}} {{METHOD}} {{path}}

The whole method after this change: one row for each request and response field, not only the fields this Intent changes. Publish shows this table, without its AC column, as the method's current Field Mapping on its page under 4.6.

- **Field:** where the field sits: `request.path.<name>`, `request.query.<name>`, `request.header.<name>`, `request.body.<path>` or `response.body.<path>`.
- **Column:** `table.column`, an attribute of the App's ER diagram (several, comma-separated, when the field goes to more than one). For a field that comes from no column, write `computed: <how>` or `external: <system>`.
- **Rule:** the validation or transformation in between, or leave it empty.
- **AC:** the `AC-n` this field serves in this Intent; leave it empty for a field this Intent doesn't touch.

| Field | Column | Rule | AC |
|---|---|---|---|
| `request.body.{{field}}` | `{{table}}.{{column}}` | {{validation or transformation}} | {{AC-n}} |
| `response.body.{{field}}` | `computed: {{how}}` | | |

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|
