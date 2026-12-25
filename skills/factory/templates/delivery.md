# Delivery Record: {{ID}} {{title}}

<!-- The layout `factoryctl draft <ID> delivery` writes (v2.30, ADR-0034), with what each part holds. -->

| | |
|---|---|
| Source Issue | {{source}} ({{issue type: Story, Jira Task or Bug}}) |
| Verdict | accepted by {{name}}, {{date}} |
| Complexity | {{complexity}} ({{complexity_rules, or complexity_note for Simple}}) |
| PRs | {{pr links; for a Test Backfill (v2.13), the workspace pull request that merged its tests}} |
| Reopen | {{only after a Reopen: "Reopen <n> of <ID>: <reason>, reported by <who>; earlier delivery: <date>, <PR links>"}} |

## Intent

{{The Goal from intent.md, as a paragraph.}}

{{The final acceptance criteria, as enriched, one per line:}}

- AC-1 …

Assumptions confirmed at Output Review: {{`verdict.note` in state.json, the DEV's words at accept; "none recorded" without one}}

## Root cause

{{For a Bug only (v2.8); delete this section otherwise. Why the Bug happened and what now prevents it, in plain terms for PO and QA, from solution.md's root cause but without file paths or line numbers: those stay in solution.md and the SDS. Publish refuses a Bug's Delivery Record without it. A Test Backfill of a Bug (v2.13) has `## Earlier fix` instead: what fixed it, from solution.md's Earlier fix, in the same plain terms.}}

## Technical Solution (summary)

…

## Development Tasks

- DT-1 … (`<repo>@<sha>`)

## Test coverage

Which tests cover each Edge-Case Matrix row: unit tests in the App repos, and API and UI tests in the workspace's End-to-End Suite.

{{The table `factoryctl coverage report <ID>` prints, as it is (v2.12).}}

## Proof

What showed each acceptance criterion at Output Review. Files marked "attached" are on this Jira issue; the DEV has the others.

{{The table `factoryctl proof report <ID>` prints, as it is but without the `files:` line (v2.24); leave the section out for an Intent reviewed before v2.24.}}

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
