---
status: accepted
---

# A Bug is its own Intent

QA raises a **Bug** when testing software that is already deployed for testing (SIT or later). The Bug is often in its own Jira project, such as a test-management project, and links to the Story it blocks. The factory takes a Bug as a **Source Issue** like a Story or a Jira Task. It becomes an Intent of its own, which starts from the latest Base Branch and is gathered, designed, built, accepted and published by itself. The Intent of the Story that delivered the behaviour plays no part: the helper doesn't look it up, wait for it or change it.

A Bug Intent differs from a Story Intent only where the work is different. Intake maps the Bug's Problem, Expected, Actual and Steps to reproduce into the usual sections. Design names the root cause at a `repo/path:line`. The first Development Task is a regression test that reproduces the Bug. The Delivery Record goes to the Bug itself and has a Root cause section. The lifecycle doesn't change.

## Considered Options

- **Reopen the Intent that delivered the behaviour.** Rejected because Reopen is the DEV's correction of a technical decision, made with no new Source Issue (ADR-0007). A Bug is a new Source Issue, and Jira expects it to be closed with a record of its own.
- **Treat the Bug as a Finding, or as the reason for a rejecting Verdict, on that Intent.** Rejected because Bugs come from testing deployed software, after the Intent's own review. Folding the Bug into that Intent would leave no record on the Bug for Jira.
- **Make the Bug Intent depend on that Intent (`depends_on`), or refuse it until that Intent has merged.** This was considered because a Bug against unmerged work would be fixing code that isn't there yet. It was rejected because Bugs only come from deployed software, so the code is already merged. A link check would also rely on Jira links that most Bugs don't have.

## Consequences

- Each Bug has its own Intent Branch, PR, Delivery Record and page in the Technical Record. The page shows that it is a Bug, so readers can tell fixes from new behaviour.
- If a Bug fix and work in progress touch the same files, for example a Reopen of the Story's Intent, the existing drift check at `branch create` and the merge catch it. There is no new mechanism.
- Intake still finds the Story whose testing found the Bug, from its links or by asking QA: it is a Definition of Ready item for a Bug, with clear reproduce steps, an expected result and evidence of the actual result. Intake and design read that Story's acceptance criteria as context, to check the Bug's expected result agrees with them. The helper doesn't keep the link; it stays in the `source.md` snapshot and `readiness.md`.
- A Bug whose fix fires a Complexity rule is new work. Scope stops it, and the DEV tells the PO to raise a Story.
