# Technical Review: {{ID}}

## Round {{n}} · {{date}} · {{pass | fail | question}}

{{Only when the DEV asked for a change since the last round:}} DEV change request ({{who}}, {{date}}): {{their words}}

{{Only in the first round after a Reopen:}} Reopen {{n}} ({{date}}): {{the reason}}, at {{the decision}}

Reviewed: `solution.md`, `plan.json`, `design/` as of this round.

| # | Check | Result | Note (cite the rule or AC) |
|---|---|---|---|
| 1 | Every AC-n is met and tested | | |
| 2 | Tech Gov KB rules followed, or exception justified | | |
| 3 | Fits the existing code and the App's SDS (impact.md) | | |
| 4 | plan.json covers every changed path, and nothing more, apart from each plan repo's `api_spec` files, which `plan check` always requires even when it doesn't change | | |
| 5 | Dependencies and read-repo changes justified | | |
| 6 | API contract, data and errors consistent with the Design Artifacts. Every error a caller sees is in the spec's `responses` with its HTTP status, business code and when it is returned, or, for a repo without an `api_spec` or an error not returned through an API, in `## Errors` of solution.md with every error of the changed method; the API spec file is well-formed (`plan check` parses JSON; for YAML, read it as a parser would: a value with commas inside an inline `{…}` mapping silently splits into extra keys. The repo's `api-spec` gate checks it for certain at build) | | |
| 7 | Security, PII and permissions | | |
| 8 | Ready for Development: every task in `plan.json` names its files and an action, the tasks are ordered by dependency, every AC-n is served by a task, and nothing is left as TBD. Every Edge-Case Matrix row's Given has the concrete values its test uses, and a row whose test needs reference data (master rows, lookup values) has a task that creates the seed or fixture | | |
| 9 | Boundaries are specific enough to check in Code Review, and don't contradict the Tech Gov KB | | |
| 10 | Every diagram parses as Mermaid (render it with `mmdc` when it is installed; `plan check` catches a `;` in sequence or state text). Every diagram trigger that fires has its diagram (sequence, state, data flow, activity, component, ER), and each diagram's `%% covers:` line names rows that exist. Branches of a flow that has a sequence diagram are drawn in it as `alt`/`else`, not in an activity diagram. A data flow diagram shows a business flow of two or more processes, not one API call. A component, ER, state or data flow diagram is the whole current diagram with this change applied: nothing in the SDS's current one is dropped without a line in `design/changes.md`. A sequence diagram's API column names the method it follows. An ER diagram is required when the Intent reads or writes the App's tables and the SDS has no ER diagram yet, even if the schema doesn't change; its attributes (type, key, a comment giving the meaning, `null:` for a nullable column) match the code or migration. A Field Mapping is required for every API method the Intent adds or changes that reads or writes tables, and maps every field of the whole method | | |
| 11 | Every Edge-Case Matrix row with Origin `design` cites its evidence (`repo/path:line`), and changes no outcome the Source Issue or an answer settled | | |
| 12 | After a Reopen: the solution resolves the Reopen reason at the decision `## Reopen <n>` in intent.md names; nothing else changed without a reason in solution.md; no acceptance criterion changed (that is a new Story); every changed markdown file has its `## Change history` row | | |
| 13 | With an End-to-End Suite (v2.12): each row of `## Test levels` is at the lowest level that proves it, and isn't tested again at a higher level without a reason; each priority follows `references/test-design.md`, and a P0 row is proven at API or UI level; API and UI tests are planned in the workspace's `tests/api/` and `tests/ui/`, unit tests in the App repo; each task that writes UI tests says where its rows' Then shows, for the Proof (v2.24) | | |
| 14 | For a Test Backfill (v2.13): plan.json has no `repos`, and its `apps` are the Apps the tests check; every task writes only the workspace's `tests/`; `## Test levels` has at least one API or UI row; each Unit row names a unit test that already exists in an App repo and proves the row; each row with Origin `code` cites where the code decides it; each row with Origin `code` is under `## Assumptions`; each `Covers` names an earlier row whose Then this row's test would fail without (the same rule and outcome, even with other inputs), and a Unit row naming the earlier row's own test has none; for a Bug, `## Earlier fix` names what fixed it, and no task reproduces it | | |
| 15 | Earlier rows (v2.14): no row of an earlier published Intent on the App's Test Coverage page is made untrue by this design unless a row of this Intent with Origin `source` or `answer <n>` names it in `Supersedes`, with the whole new outcome in its Then; each superseded row's tests are changed or removed by a task that names their files, and no other earlier Intent's test is removed | | |

**Must change before it can pass:** {{numbered list, or "nothing"}}

**Notes (don't block):** {{anything build or Output Review should know, or "none"}}

{{Only in a question round, add:}} **Question for the DEV:** see escalations.md, round {{m}}
