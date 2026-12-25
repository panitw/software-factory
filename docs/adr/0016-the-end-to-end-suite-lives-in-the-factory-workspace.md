---
status: accepted
---

# The End-to-End Suite lives in the Factory Workspace

An App's unit tests stay in its own repository, next to its code, and run in that repo's `test` gate. The API and UI tests that exercise the Apps from outside form the **End-to-End Suite**. It lives at the top of the Factory Workspace, under `tests/`, with `tests/api/` and `tests/ui/`. The Quality Gate runs it through the `e2e` check, after every repo gate passes. The commands come from `factory.toml` `[e2e]`: `start`, `api`, `ui` and `stop`, as argv arrays run at the workspace's top level. `stop` always runs.

Build writes and commits an Intent's suite tests on its Intent Branch, in the workspace. They reach the Base Branch with the workspace pull request, after Publish (ADR-0012), not with the App PRs.

Design picks each Edge-Case Matrix row's test level (Unit, API or UI) and its priority (P0–P3) in `solution.md` `## Test levels`. It takes the lowest level that proves the row. The helper checks the table, and checks that `coverage.json` names a test under `tests/api/` or `tests/ui/` for each API or UI row.

## Considered Options

- **The suite in each App repo,** next to its unit tests. Rejected because an end-to-end test exercises several Apps at once and belongs to none of them. Its framework, data and environment are shared across Apps, and it would land in whichever repo happened to change first.
- **The suite in a repository of its own,** added as one more submodule. This was considered because it would merge with the App PRs and be reviewed like code. It was rejected because the suite is the workspace's own: the workspace already holds what spans the Apps, and a separate repository would need its own Base Branch, access and setup in every workspace. A team that wants that can still keep `tests/` as a submodule.
- **Merge the suite tests with the App PRs** instead of after Publish. Rejected because the workspace's Intent Branch already merges after Publish, and a second workspace merge point would split the trail from the tests it records. As a result, a later Intent's gate doesn't run this Intent's suite tests until the workspace pull request merges. Its App code is already on the Base Branch by then, so those tests would pass once they land.

## Consequences

- The `e2e` check runs the whole suite, not only the Intent's own tests, so an Intent that breaks another Intent's tests fails the gate.
- The gate checks the suite files under `tests/` for scope, secrets and dependencies, like App repo files. plan.json names them under `"workspace": {"paths": [...]}`, Development Tasks name the repo `workspace`, and `coverage.json` entries use `"repo": "workspace"`. Files elsewhere in the workspace are not an Intent's scope.
- Starting the Apps is the team's choice, such as Docker Compose, and the factory only runs the commands it is given. A suite that can't start fails the gate, and the DEV sees the start command's output.
- `factoryctl coverage report` shows QA which tests cover each Edge-Case Matrix row, by kind: Unit in an App repo, API or UI in the suite. The Review Pack, the Delivery Record and the Technical Record's Intent page include it.
- The level and priority rules and the test-writing patterns are adapted from the Test Architect knowledge base under its MIT licence (`skills/factory/references/testing/NOTICE.md`).
