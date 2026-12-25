---
status: accepted
---

# A Test Backfill is delivered by its workspace pull request

A **Test Backfill** is an Intent that adds End-to-End Suite tests for behaviour an App already has, and changes no App repository. Its Source Issue is a Story, a Jira Task or a Bug that was already fixed but has no end-to-end test. The DEV starts one with `/factory tests <KEY>`, and the helper records it with `intent new --backfill`. The issue's text never decides it. It needs `[e2e]`. Its `plan.json` has no `repos`: it has `"workspace": {"paths": [...]}` for its suite files, and `"apps"` for the Apps it tests, because no App repo names them.

It goes through the same states and stages as any Intent. Because there are no App pull requests, the workspace's own Intent Branch is what merges:

1. At accept, `pr open` opens the workspace pull request. It holds the suite tests and the trail up to then.
2. `pr status` reports `merged` once that pull request merges.
3. Publish then commits the ledgers on the Intent Branch, and `pr workspace` opens a second pull request for them, as for every Intent.

## Considered Options

- **One pull request, after Publish,** as other Intents' workspace pull requests are. Rejected because a backfill is `merged` only once its tests merge, and Publish follows `merged`. Publishing first would change the order of the lifecycle states, which is a major version (spec §1).
- **A lifecycle path of its own** for backfills. Rejected for the same reason, and because every stage still applies: the Definition of Ready, the Edge-Case Matrix, Test levels, the Quality Gate and Output Review.
- **A stage skill of its own.** Rejected because a backfill differs from other Intents in only a few rules, and a second skill would repeat Triage, Repair Rounds, the Review Pack and Publish.

## Consequences

- The Edge-Case Matrix describes the behaviour as it is. Rows read from the code have Origin `code`, cite `repo/path:line`, and QA confirms them at Output Review.
- A test that fails on the current code means the App or the row is wrong, so it is an `intent-gap`, never something build fixes. The DEV either corrects the row in design, or raises a Bug as Deferred Work and drops the row.
- Every row is Unit, API or UI, with at least one API or UI row. A Unit row names a unit test that already exists in an App repo, even though that repo isn't in the plan. The gate checks that the test exists on the repo's Base Branch, but doesn't run it.
- For a Bug, `solution.md` has `## Earlier fix` instead of `## Root cause`, and no task reproduces the Bug. The test passes on the current code by following the Bug's steps to reproduce to its expected outcome.
- The gate's `up-to-date` check also requires the workspace's Intent Branch to contain its Base Branch. The review depth counts the suite's lines as code.
- The Technical Record writes the Intent to the Apps in `plan.json` `"apps"`.
- A row that tests behaviour an earlier published Intent specified names it in a `Covers` column (`PAY-1/EC-5`). Each App's Technical Record has an `<APP> · Tests` page of every delivered Intent's rows and tests, which shows the backfill's tests under those earlier rows too. The workspace keeps the same view in `.software-factory/technical-record/test-coverage.md`, so the coverage a backfill adds is visible where the earlier Intent is.
