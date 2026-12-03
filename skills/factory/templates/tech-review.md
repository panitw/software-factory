# Technical Review: {{ID}}

## Round {{n}} · {{date}} · {{pass | fail | question}}

{{Only when the DEV asked for a change since the last round:}} DEV change request ({{who}}, {{date}}): {{their words}}

{{Only in the first round after a Reopen:}} Reopen {{n}} ({{date}}): {{the reason}}, at {{the decision}}

Reviewed: `solution.md`, `plan.json`, `design/` as of this round.

| # | Check | Result | Note (cite the rule or AC) |
|---|---|---|---|
| 1 | Every AC-n is met and tested | | |
| 2 | Tech Gov KB rules followed, or exception justified | | |
| 3 | Fits the existing code and the App's Technical Record (impact.md) | | |
| 4 | plan.json covers every changed path, and nothing more | | |
| 5 | Dependencies and read-repo changes justified | | |
| 6 | API contract, data and errors consistent with the Design Artifacts; the API spec file is well-formed (`plan check` parses JSON; for YAML, read it as a parser would: a value with commas inside an inline `{…}` mapping silently splits into extra keys. The repo's `api-spec` gate checks it for certain at build) | | |
| 7 | Security, PII and permissions | | |
| 8 | Ready for Development: every task in `plan.json` names its files and an action, the tasks are ordered by dependency, every AC-n is served by a task, and nothing is left as TBD | | |
| 9 | Boundaries are specific enough to check in Code Review, and don't contradict the Tech Gov KB | | |
| 10 | Every diagram trigger that fires has its diagram (sequence, state, activity, component, ER), and each diagram's `%% covers:` line names rows that exist. A component, ER or state diagram is the whole current diagram with this change applied: nothing in the Technical Record's current one is dropped without a line in `design/changes.md`. A sequence diagram's API column names the method it follows | | |
| 11 | Every Edge-Case Matrix row with Origin `design` cites its evidence (`repo/path:line`), and changes no outcome the Source Issue or an answer settled | | |
| 12 | After a Reopen: the solution resolves the Reopen reason at the decision `## Reopen <n>` in intent.md names; nothing else changed without a reason in solution.md; no acceptance criterion changed (that is a new Story); every changed markdown file has its `## Change history` row | | |

**Must change before it can pass:** {{numbered list, or "nothing"}}

**Notes (don't block):** {{anything build or Output Review should know, or "none"}}

{{Only in a question round, add:}} **Question for the DEV:** {{the decision needed, with options and their consequences}}
