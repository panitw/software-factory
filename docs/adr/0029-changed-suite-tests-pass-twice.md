---
status: accepted
---

# Changed End-to-End Suite tests pass twice

The Quality Gate ran the End-to-End Suite once. A new API or UI test that passes only sometimes, or that leaves data behind that breaks its next run, got through whenever that one run was lucky, and then failed somebody else's Intent.

From v2.28, when an Intent changes tests under `tests/api/` or `tests/ui/`, `gate run` and `e2e run` run that level again after everything passed once, before `stop`: the same Apps, still running, with the first run's data in them. A failure in the second run fails the `e2e` check. The suite is told not to retry in either run.

- **The helper does it, not an instruction.** Whether a test is stable is measured, not judged.
- **Only the changed test files run again,** when the suite can narrow to them. The helper passes them in `FACTORY_SUITE_FILES`, and the factory's Playwright scaffold reads it. A suite that doesn't runs the whole level again.
- **Only after a first pass.** A failing suite costs no extra time.

## Considered Options

- **Tell the implementer to run its tests twice,** as BMAD 7.3 does. Rejected as the only safeguard: nothing would show that it was done.
- **Stop and start the Apps in between.** It hides the test that depends on what an earlier run left, which is half of what this looks for.
- **Mark a test that fails because of an App bug as expected to fail,** as BMAD 7.3 does. Rejected: a row of the approved Edge-Case Matrix would be delivered as not working, with a passing gate.

## Consequences

- Two passes make a flaky test less likely, not impossible.
- A test has to be repeatable on Apps that stay up: it creates its own data, or puts back what it changed.
- In a suite that can't narrow, an earlier Intent's test that isn't repeatable can fail the gate of an Intent that changes the same level. The way out is to make that test repeatable, or have the suite read `FACTORY_SUITE_FILES`.
