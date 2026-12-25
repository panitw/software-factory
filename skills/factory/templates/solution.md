# Technical Solution: {{ID}}

## Approach

{{One paragraph: how the change meets the Goal, and the main choice made.}}

## Root cause

{{For a Bug only (v2.8); delete this section otherwise. Why the Bug happens, citing the code at fault as `repo/path:line`. The helper refuses the solution for a Bug without it. A Test Backfill of a Bug (v2.13) has `## Earlier fix` here instead: the Intent, pull request or commit that fixed it, and why the Bug happened. Its test passes on the current code.}}

## Changes per repo

### {{repo}}

1. {{file or component: the change, and the AC-n it serves}}

## Acceptance criteria coverage

| AC | How it is met | How it is tested |
|---|---|---|
| AC-1 | {{…}} | {{test name or kind, and the EC-n rows it covers}} |

## Test levels

{{When factory.toml has [e2e] (v2.12); delete this section otherwise.}} One row per Edge-Case Matrix row: the lowest level that proves it, and how much it matters (`../factory/references/test-design.md`). Unit tests live in the App repo. API tests live in the workspace's `tests/api/` and UI tests in its `tests/ui/`, the End-to-End Suite. A P0 row is also proven at API or UI level. Each API or UI row needs a Development Task on `workspace` that writes it. The DEV approves this table with the solution.

| EC | Level | Priority | Why |
|---|---|---|---|
| EC-1 | {{Unit, API or UI}} | {{P0–P3}} | {{why this level is the lowest that proves it}} |

## Development Tasks

The tasks themselves are in `plan.json` (`DT-1`, `DT-2`, …), ordered by dependency, each with its repos, files, action, rationale and the `AC-n` it serves. The DEV approves them with this solution, and build implements them as written.

| Task | Action | Serves |
|---|---|---|
| DT-1 | {{one line}} | AC-1 |

A task that writes End-to-End Suite tests names the repo `workspace`, with files under `tests/api/` or `tests/ui/` (v2.12). plan.json then has `"workspace": {"paths": ["tests/api/**", …]}` next to `repos`.

For a Bug, DT-1 is the regression test that reproduces it: in `plan.json` it has `"reproduces": ["EC-n"]`, the matrix rows with Origin `source` its test fails on before the fix.

## Boundaries

Rules the implementation must follow inside the planned repos and paths. Code Review treats a broken Boundary as Blocking.

- **Always:** {{for example: reuse the existing `RetryPolicy`; log through the App's logger}}
- **Never:** {{for example: change the public `/v1` response shape; add a dependency}}

## Errors

{{"None: no API or caller-visible error changes", or when the repo has no `api_spec`, or the error isn't returned through an API (an event, a batch result): every error the changed method or flow returns, not only the new ones. An error of a repo with an `api_spec` goes in the spec's `responses` instead, with its HTTP status, business code and when it is returned.}}

| API or flow | HTTP | Code | Detail message | When | EC |
|---|---|---|---|---|---|
| {{repo METHOD /path}} | {{400}} | {{business code}} | {{the exact text returned}} | {{condition}} | {{EC-n}} |

## Tech Gov KB

- {{rule or page}}: {{how the solution complies, or the approved exception}}

## Dependencies and read-repo changes

{{"None", or each one with its reason. Each also appears in plan.json and needs the DEV's approval.}}

## Diagrams

One row per `.mmd` file in `design/`, and no others; the helper checks both directions. Each file is named for its type: `sequence-`, `state-`, `dataflow-` (type `data flow`), `activity-`, `component-`, `er-`. A component or ER diagram is the whole App's diagram after this change, named for the App (`component-<APP>.mmd`, `er-<APP>.mmd`), with its What changed list in `design/changes.md`. **API** ties a sequence diagram to the API method it shows, as `<repo> <METHOD> <path>`; leave it empty for a flow that isn't one call. Write "None: no trigger fires" when none is required.

| File | Type | Required because | Covers | API |
|---|---|---|---|---|
| `design/sequence-{{name}}.mmd` | sequence | {{the trigger that fired}} | {{AC-n, EC-n}} | {{repo METHOD /path, or empty}} |

## Field Mappings

One row per `design/mapping-<name>.md`, and no others; the helper checks both directions. A Field Mapping is required when the Intent adds or changes an API method that reads or writes tables. It describes the whole method after the change (`../factory/templates/mapping.md`), and every column it names is an attribute of the App's ER diagram. **API** is the method, as `<repo> <METHOD> <path>`. Write "None: no trigger fires" when none is required.

| File | API | Covers |
|---|---|---|
| `design/mapping-{{name}}.md` | {{repo METHOD /path}} | {{AC-n, EC-n}} |

## Design Artifacts

- `design/api/{{repo}}/{{file}}`: {{the full updated spec, committed at build}}
- the diagrams listed above, and `design/changes.md` for the whole-App ones
- the Field Mappings listed above
- `design/decisions.md`: {{the decisions recorded}}

## Alternatives considered

- {{alternative}}: {{why not}}

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|
