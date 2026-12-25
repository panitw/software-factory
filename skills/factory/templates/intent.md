---
id: {{ID}}
source: {{Jira key or path}}
source_kind: {{story | jira-task | bug}}
parent: {{parent ID or empty}}
complexity:
title: {{title}}
sr: {{SR-<digits>, or empty}}
sr_title: {{the Service Request's title, or empty}}
sr_url: {{the Service Request's link, or empty}}
squad: {{the Squad / Team, or empty}}
---

## Goal

{{Who needs what, and why, in 1–2 sentences.}}

## Acceptance criteria

- **AC-1** {{an observable, testable business statement, in the PO's words}}

## Edge-Case Matrix

For QA. Each row is one concrete input or state and its expected outcome, and refines at least one `AC-n`. Every `AC-n` needs at least one row. Origin is `source`, `answer <n>` (row `n` of Answers), `assumed` (also listed under Assumptions), `design` (added by design, citing `repo/path:line`) or, until its question is answered, `open` (refused at verification).

A **Test Backfill** (v2.13) describes the behaviour as it is: Origin may also be `code repo/path:line`, a row read from the code, which QA confirms at Output Review. It may add a column, `Covers`, naming the earlier published rows a row tests, such as `PAY-1/EC-5`. Any other Intent has neither. Its `code` rows are also listed under Assumptions.

When this Intent changes the outcome of a row an earlier published Intent delivered (v2.14), the row with the new outcome names it in a last column, `Supersedes`, such as `PAY-1/EC-3`. Only a row with Origin `source` or `answer <n>` may; its Then is the whole new outcome. Leave the column out when no row supersedes one.

| EC | Given | When | Then | Refines | Origin |
|---|---|---|---|---|---|
| EC-1 | {{input or state}} | {{action}} | {{expected outcome}} | AC-1 | source |

## Out of scope

- {{explicitly excluded}}

## Assumptions

- {{ASSUMED item, assumed EC-n row, or a Test Backfill's code EC-n row with its repo/path:line: the assumption, and why it is safe. Confirmed at Output Review.}}

## Answers

| # | Question | Role | Answered by | Date | Answer |
|---|---|---|---|---|---|

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|
