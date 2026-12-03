# Technical Solution: {{ID}}

## Approach

{{One paragraph: how the change meets the Goal, and the main choice made.}}

## Changes per repo

### {{repo}}

1. {{file or component: the change, and the AC-n it serves}}

## Acceptance criteria coverage

| AC | How it is met | How it is tested |
|---|---|---|
| AC-1 | {{…}} | {{test name or kind, and the EC-n rows it covers}} |

## Development Tasks

The tasks themselves are in `plan.json` (`DT-1`, `DT-2`, …), ordered by dependency, each with its repos, files, action, rationale and the `AC-n` it serves. The DEV approves them with this solution, and build implements them as written.

| Task | Action | Serves |
|---|---|---|
| DT-1 | {{one line}} | AC-1 |

## Boundaries

Rules the implementation must follow inside the planned repos and paths. Code Review treats a broken Boundary as Blocking.

- **Always:** {{for example: reuse the existing `RetryPolicy`; log through the App's logger}}
- **Never:** {{for example: change the public `/v1` response shape; add a dependency}}

## Tech Gov KB

- {{rule or page}}: {{how the solution complies, or the approved exception}}

## Dependencies and read-repo changes

{{"None", or each one with its reason. Each also appears in plan.json and needs the DEV's approval.}}

## Diagrams

One row per `.mmd` file in `design/`, and no others; the helper checks both directions. Each file is named for its type (`sequence-`, `state-`, `activity-`, `component-`, `er-`). A component or ER diagram is the whole App's diagram after this change, named for the App (`component-<APP>.mmd`, `er-<APP>.mmd`), with its What changed list in `design/changes.md`. **API** ties a sequence diagram to the API method it shows, as `<repo> <METHOD> <path>`; leave it empty for a flow that isn't one call. Write "None: no trigger fires" when none is required.

| File | Type | Required because | Covers | API |
|---|---|---|---|---|
| `design/sequence-{{name}}.mmd` | sequence | {{the trigger that fired}} | {{AC-n, EC-n}} | {{repo METHOD /path, or empty}} |

## Design Artifacts

- `design/api/{{repo}}/{{file}}`: {{the full updated spec, committed at build}}
- the diagrams listed above, and `design/changes.md` for the whole-App ones
- `design/decisions.md`: {{the decisions recorded}}

## Alternatives considered

- {{alternative}}: {{why not}}

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|
