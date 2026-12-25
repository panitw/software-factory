# Breakdown: {{ID}} {{title}}

Complexity: **Complicated** · rules that fired: {{new-integration, new-data-store, multiple-outcomes, too-large}}

{{One or two sentences per rule that fired: what in the Intent triggered it, citing AC-n or the code.}}

## Child Intents

Every `AC-n` of {{ID}} appears in at least one row; list each one (no ranges). A child may depend only on rows above it, and is built after those have merged. Write `–` for no dependency.

Each child is worth its own loop (v2.17, ADR-0020): Tasks is its estimated Development Tasks, a whole number, and ~Lines the rough size of its change. Min size is `ok` at 3 tasks or more. Below that it is `integration` or `data-store` (the child does the parent's new integration or store), `release: <reason>` (the DEV's reason it releases apart) or `DEV: <reason>` (the DEV asked for it as a child of its own).

| Child | Title | Apps and repos | Acceptance criteria | Tasks | ~Lines | Min size | Depends on |
|---|---|---|---|---|---|---|---|
| {{ID}}.1 | {{short title}} | {{APP: repo, repo}} | {{AC-1, AC-2}} | {{6}} | {{~400}} | {{ok}} | – |
| {{ID}}.2 | {{short title}} | {{APP: repo}} | {{AC-3}} | {{4}} | {{~150}} | {{ok}} | {{ID}}.1 |

## Why this split

- **{{ID}}.1:** {{what ships on its own, and why it comes first; and any small outcome it also carries, with its ACs, tasks and lines, and why that isn't a child of its own}}
- **{{ID}}.2:** {{…}}
- {{With more than 4 children: why they can't be fewer.}}

## DEV decision

{{Proposed by the factory on <date>. After the DEV answers: "Approved as proposed by <name>, <date>", or what they changed.}}

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|
