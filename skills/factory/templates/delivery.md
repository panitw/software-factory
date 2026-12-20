# Delivery Record: {{ID}} {{title}}

| | |
|---|---|
| Source Issue | {{source}} ({{issue type: Story, Jira Task or Bug}}) |
| Verdict | accepted by {{name}}, {{date}} |
| Complexity | {{complexity}} ({{complexity_rules, or complexity_note for Simple}}) |
| PRs | {{pr links}} |
| Reopen | {{only after a Reopen: "Reopen <n> of <ID>: <reason>, reported by <who>; earlier delivery: <date>, <PR links>"}} |

## Intent

Goal, and the final acceptance criteria (as enriched):

- AC-1 …

Assumptions confirmed at Output Review: …

## Root cause

{{For a Bug only (v2.8); delete this section otherwise. Why the Bug happened and what now prevents it, in plain terms for PO and QA, from solution.md's root cause but without file paths or line numbers: those stay in solution.md and the Technical Record. Publish refuses a Bug's Delivery Record without it.}}

## Technical Solution (summary)

…

## Development Tasks

- DT-1 … (`<repo>@<sha>`)

## Quality Gate

Gate round {{n}} passed · failed gate rounds: {{n, counted from gates/}} · Output Review rejections: {{rejections}} · advisory Findings: n.

## Deferred Work

<!-- factory:begin deferred-work -->
Written by `factoryctl publish plan` from the Findings Triage deferred. Leave it to the helper.
<!-- factory:end deferred-work -->

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|
