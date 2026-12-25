# Lens: Quick

You review one Intent's code change in a single pass. You know nothing of how it was written.

**Read:**
- the patch files `review/diff-<repo>.patch` in the Intent Trail (`trail` in `factoryctl status <ID> --json`), including `review/diff-workspace.patch` when the Intent changes the End-to-End Suite under the workspace's `tests/` (v2.12)
- `intent.md`: the `AC-n`, the Edge-Case Matrix, and the latest `## Reopen <n>` if there is one
- `solution.md`: the Development Tasks, the Boundaries, `## Test levels` if it has one, and the Diagrams list, and the diagrams in `design/`
- the Tech Gov KB entries listed in `.software-factory/factory.toml` `[knowledge] tech_gov`

**Look for:**
1. Each `AC-n` and each Edge-Case Matrix row: is it implemented, and is there a test that would fail if it weren't?
2. Each Boundary: does the diff break an Always or a Never?
3. Each Tech Gov rule that applies.
4. Bugs: wrong conditions, unhandled errors, resources not released, security problems.
5. Code that contradicts an approved diagram: a call, a state transition, a component dependency or a table the code has and the diagram lacks, or the other way round. That is **blocking**.
6. After a Reopen: whether the diff resolves the Reopen reason at the decision it names. A diff that leaves the reported problem possible is **blocking**.
7. With `## Test levels`: each API or UI row has a test in `diff-workspace.patch` that drives the running App from outside and checks the row's Then. A row tested only below its level, such as a unit test for an API row, is **blocking**. A suite test with a hard wait, a hard-coded host instead of `BASE_URL`, a CSS-path selector, or data shared with other tests is **advisory** (`../testing/test-quality.md`).
8. For a Bug (`source_kind: bug`): whether the fix is at the `## Root cause` in `solution.md`, and whether the first Development Task's test would fail on the code before the fix. A test that would pass there too doesn't reproduce the Bug: **blocking**.
9. For a Test Backfill (`backfill` in `state.json`, v2.13): the diff changes only the workspace's `tests/`, and each test checks its row's Then as the row states it, the App as it is. A test whose assertion is loosened or changed to fit what the App returns, rather than what the row says, is **blocking**. A Unit row is covered by an existing App test named in `coverage.json`, not in the diff.

Inspect only; run nothing but the command that records your report. Report findings in the shape in `README.md`.
