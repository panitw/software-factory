# Breakdown: {{ID}} {{title}}

Complexity: **Complicated** · rules that fired: {{new-integration, new-data-store, multiple-outcomes, too-large}}

{{One or two sentences per rule that fired: what in the Intent triggered it, citing AC-n or the code.}}

## Child Intents

Every `AC-n` of {{ID}} appears in at least one row; list each one (no ranges). A child may depend only on rows above it, and is built after those have merged. Write `–` for no dependency.

| Child | Title | Apps and repos | Acceptance criteria | Depends on |
|---|---|---|---|---|
| {{ID}}.1 | {{short title}} | {{APP: repo, repo}} | {{AC-1, AC-2}} | – |
| {{ID}}.2 | {{short title}} | {{APP: repo}} | {{AC-3}} | {{ID}}.1 |

## Why this split

- **{{ID}}.1:** {{what ships on its own, and why it comes first}}
- **{{ID}}.2:** {{…}}

## DEV decision

{{Proposed by the factory on <date>. After the DEV answers: "Approved as proposed by <name>, <date>", or what they changed.}}

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|
