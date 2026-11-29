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

## Design Artifacts

- `design/api/{{repo}}/{{file}}`: {{the full updated spec, committed at build}}
- `design/sequence-{{name}}.mmd`: {{the flow it shows}}
- `design/decisions.md`: {{the decisions recorded}}

## Alternatives considered

- {{alternative}}: {{why not}}
