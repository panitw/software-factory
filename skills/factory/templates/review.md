# Review Pack: {{ID}} {{title}}

Source Issue: {{source}} · Branch: `{{branch}}` · Prepared: {{date}}

Each section below is for one audience. Send each role its section; the whole pack is also the PR description.

## Changes since the last review

(only after a reject) F-00n "<reason>" → <what changed, commit>

## For PO

### Acceptance criteria

| AC | Criterion | Status | Evidenced by |
|---|---|---|---|
| AC-1 | {{as in intent.md}} | {{met / not met}} | EC-1, EC-2 (see For QA) |

### Deferred Work

Work the review found worth doing outside this Intent, as candidate Stories for you to decide on. The factory creates no tickets.

#### {{candidate Story title}}

- App: {{APP}}
- Why: {{the Finding}} ({{F-00n}})
- Evidence: `{{repo/path:line}}`
- Suggested acceptance criterion: {{…}}

(or "None")

## For QA

### Edge-Case Matrix and its tests

Generated from `coverage.json` and the passing gate round `gates/round-{{NN}}.json`, which ran each repo's test command (it records commands and exit codes, not individual tests).

| EC | Given | When | Then | Test | Origin |
|---|---|---|---|---|---|
| EC-1 | … | … | … | `<repo>/<file>::<test>` | source |

### Tests outside the matrix

- `<repo>/<file>::<test>`: {{what it checks}} (or "None")

### Assumed rows to confirm

- EC-n: {{the outcome that was assumed}} (confirm, or reject with the outcome you expect)

### Other assumptions

- … (from intent.md `## Assumptions`; confirm or reject)

## For DEV / BA

### Reopen

{{Only after a Reopen; otherwise leave this part out. For the reviewer who found the problem, too.}}

- **Reopen {{n}}:** {{the reason, verbatim from intent.md}}, reported by {{who}}, {{date}}
- **The decision that proved wrong:** {{pointer}}, and what it is now
- **What changed:** in the solution ({{solution.md, Boundaries, design/ files}}) and in the code ({{repos and files}})
- **Earlier delivery:** {{PR links from state.json deliveries}}

### Approved diagrams

#### `design/{{file}}` ({{type}}; covers {{AC-n, EC-n}})

```mermaid
{{the diagram as approved}}
```

### Boundaries

- **Always:** … · **Never:** … (from solution.md)

### Review summary

Depth: {{quick | thorough}} ({{the reason from state.json review_depth}}) · Lenses run: {{names}} · Findings raised: {{n}} · Triage: {{n}} false, {{n}} patched, {{n}} deferred, {{n}} escalated.

### Advisory Findings

- F-00n {{lens}}: … (not blocking)

### Quality Gate

Gate round {{n}} passed · failed gate rounds: {{count of gates/round-NN.json with passed: false}} · Output Review rejections so far: {{rejections}}.
Checks: repo-gates, scope, secrets, dependencies, coverage, findings.

### What changed

| Repo | Files | Lines (tests excluded) | Summary |
|---|---|---|---|
| `<repo>` | n | n | … |

### Try it locally

```
git -C <repo> switch {{branch}}
<commands>
```

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|
