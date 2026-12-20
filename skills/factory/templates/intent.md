---
id: {{ID}}
source: {{Jira key or path}}
source_kind: {{story | jira-task | bug}}
parent: {{parent ID or empty}}
complexity:
title: {{title}}
---

## Goal

{{Who needs what, and why, in 1–2 sentences.}}

## Acceptance criteria

- **AC-1** {{an observable, testable business statement, in the PO's words}}

## Edge-Case Matrix

For QA. Each row is one concrete input or state and its expected outcome, and refines at least one `AC-n`. Every `AC-n` needs at least one row. Origin is `source`, `answer <n>` (row `n` of Answers), `assumed` (also listed under Assumptions), `design` (added by design, citing `repo/path:line`) or, until its question is answered, `open` (refused at verification).

| EC | Given | When | Then | Refines | Origin |
|---|---|---|---|---|---|
| EC-1 | {{input or state}} | {{action}} | {{expected outcome}} | AC-1 | source |

## Out of scope

- {{explicitly excluded}}

## Assumptions

- {{ASSUMED item or assumed EC-n row: the assumption, and why it is safe. Confirmed at Output Review.}}

## Answers

| # | Question | Role | Answered by | Date | Answer |
|---|---|---|---|---|---|

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|
