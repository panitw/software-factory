# Review Pack: {{ID}} {{title}}

<!-- The layout `factoryctl draft <ID> review` writes (v2.30, ADR-0034), with what each part holds. -->

Source Issue: {{source}} · Service Request: {{SR-<n> and its title, or "none found: <ID> stands in for one"}} · Branch: `{{branch}}` · Prepared: {{date}}

Each section below is for one audience. Send each role its section; the whole pack is also the PR description.

{{Only when a Proof failed (v2.24):}} **A Proof failed.** {{AC-n: what its Then says, and what the App did instead.}} Reject, or accept and say why.

## Changes since the last review

{{Only after a reject; otherwise write "None: this is the first review."}} F-00n "<reason>" → <what changed, commit>

## For PO

### Acceptance criteria

| AC | Criterion | Status | Evidenced by |
|---|---|---|---|
| AC-1 | {{as in intent.md}} | {{met / not met}} | EC-1, EC-2 (see For QA) |

### Proof

{{The table `factoryctl proof report <ID>` prints, as it is but without the `files:` line (v2.24).}} {{Only when the table names files:}} The DEV has the files{{, and can attach them to <issue>}}. They were made with test data on the DEV's machine, from the code Quality Gate round {{n}} passed. {{Only when a row says so:}} One marked "captured by the agent, not a test" shows the App once; no test repeats it. {{Only when the table names no files (v2.30):}} There are no pictures or recordings to look at. What shows each criterion holds is its tests, which Quality Gate round {{n}} passed: see For QA.

| AC | Proof | Rows shown | What it shows | Files |
|---|---|---|---|---|
| AC-1 | shown by a gated test | EC-1 | {{the row's Then}} | `PAY-1-r01-EC-1-retries-once-video.webm` |

{{Only when `flaky` lists rows:}} {{EC-n}} failed on the first recording and passed on the second.

### Behaviour this changes

{{v2.14; leave this part out when no row has a Supersedes.}} What earlier delivered Stories promised that this one replaces, as you asked for it:

- {{earlier ID/EC-n}}: {{its Given and When, in plain terms}}: was "{{its Then, from the Test Coverage page}}", now {{EC-n}} "{{the new Then}}"

### Deferred Work

Work the review found worth doing outside this Intent, as candidate Stories for you to decide on. The factory creates no tickets.

#### {{candidate Story title}}

- App: {{APP}}
- Why: {{why it matters, in plain terms: the candidate Story's `why`}}
- Evidence: `{{repo/path:line}}`
- Suggested acceptance criterion: {{…}}

(or "None")

## For QA

### Edge-Case Matrix and its tests

{{The table `factoryctl coverage report <ID>` prints, as it is (v2.12).}} Each row's test level and priority, and the tests that cover it by kind. Unit tests are in the App repos. API and UI tests are in the workspace's End-to-End Suite (`tests/api/`, `tests/ui/`). {{On GitHub:}} Each link opens the test on its Base Branch, where it lands once the PRs merge. The passing gate round `gates/round-{{NN}}.json` ran every repo's test command and the suite: it records commands and exit codes, not individual tests.

| EC | Case | Level | Priority | Unit | API | UI | Supersedes |
|---|---|---|---|---|---|---|---|
| EC-1 | Given …, when …, then … | API | P1 | [tests/test_app.py · test_run](…) | [tests/api/retry.spec.ts · retries once](…) | — | — |

Origin of each row (source, answer, assumed, design, or code in a Test Backfill): see intent.md's Edge-Case Matrix; the assumed ones are below. A Covers column names the earlier rows a Test Backfill's row also tests; a Supersedes column, the earlier rows whose outcome a row replaces (v2.14). Without GitHub, each test is named by its repo and file, to open on the branch.

### Rows this replaces

{{v2.14; leave this part out when no row has a Supersedes.}}

| Earlier row | Its case | Its outcome | Replaced by | New outcome | Earlier tests |
|---|---|---|---|---|---|
| {{PAY-1/EC-3}} | {{its Given and When}} | {{its Then}} | {{EC-n}} | {{the new Then}} | {{changed or removed, from coverage report}} |

Confirm that each earlier outcome no longer holds, or reject with the one you expect.

### Tests outside the matrix

- `<repo>/<file>::<test>`: {{what it checks}} (or "None")

### Assumed rows to confirm

- EC-n: {{the outcome that was assumed, or in a Test Backfill the outcome read from the code, with its repo/path:line}} (confirm, or reject with the outcome you expect)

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

Depth: {{quick | thorough}} ({{the reason from state.json review_depth}}) · Lenses run: {{names from review_depth.lenses}} · Files a lens skipped: {{none, or each file, the lens and its reason}} · Findings raised: {{n}} · Triage: {{n}} false, {{n}} patched, {{n}} deferred, {{n}} escalated.

{{the table `factoryctl review reports <ID>` prints, as it is}}

### Settled by an answer

{{v2.30; each Finding that was escalated this Delivery Cycle, with the DEV's answer. Leave this part out when there is none.}}

- F-00n: {{the question, in one line}} → "{{the answer}}" ({{who, date}}): {{what changed, or "nothing had to change"}}

### Advisory Findings

- F-00n {{lens}}: … (not blocking)

### Quality Gate

Gate round {{n}} passed · failed gate rounds: {{count of gates/round-NN.json with passed: false}} · Output Review rejections so far: {{rejections}}.
Checks: repo-gates, scope, secrets, dependencies, coverage, review, findings, up-to-date, and e2e when the workspace has an End-to-End Suite.

### Earlier Intents' tests this changes

{{v2.14; from `factoryctl coverage report <ID>`, "Earlier Intents' tests this Intent changes". Leave this part out when it lists none.}}

- `<repo>/<file>` {{test}} ({{changed / gone}}): proves {{ID/EC-n}}, {{superseded by EC-n / still holds: why the change keeps it}}

### What changed

| Repo | Files | Lines (tests excluded) | Summary |
|---|---|---|---|
| `<repo>` | n | n | … |

{{In a Test Backfill, the one row is `workspace`, and its column is "Suite lines": the suite files are the work.}}

### Try it locally

```
git -C <repo> switch {{branch}}
<commands>
```

{{With an End-to-End Suite: `factoryctl e2e run <ID>` runs it against the Apps as the branches have them, with the settings in factory.toml [e2e]. In a Test Backfill, that is the whole of it: switch the workspace to its Intent Branch and run it.}}

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|
