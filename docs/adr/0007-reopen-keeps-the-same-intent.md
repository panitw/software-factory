---
status: accepted
---

# Reopen keeps the same Intent

Sometimes a technical decision behind a merged or published Intent proves wrong after delivery. For example, an auditor or a UAT tester finds that the approved Technical Solution breaks a Tech Gov rule. The team wants to correct it without a new Story in Jira. **Reopen** sends that same Intent, with the same ID and the same Intent Trail, back to design (`merged` or `published` → `analysed`). The Intent then runs design, build, accept and publish again.

Reopen is only for a wrong technical decision. A wrong business decision, such as a Story rule or a PO answer, changes acceptance criteria that the PO owns. The PO corrects it as a new Story.

The earlier delivery stays traceable in three places:
- `state.json` keeps each earlier delivery in `deliveries`: its PRs, Verdict, publish date and gate rounds.
- Every markdown file in the trail that a Reopen changes gets a `## Change history` row for it. The helper checks these rows. The exceptions are the Source Issue snapshot and the append-only `tech-review.md`, whose rounds record each Reopen.
- The trail's git commits hold every earlier version.

## Considered Options

- **A Revision Intent (`PAY-123.r2`) from the same Source Issue.** The published Intent would stay untouched as the record of the first delivery, and every guard would see a fresh Intent. This was rejected because:
  - The team thinks of it as the same piece of work.
  - Publishing under the same ID replaces this Intent's items on the App's Confluence page instead of duplicating them.
  - The change-history sections give readers the history inside the documents themselves, rather than across two folders.

## Consequences

- **Reopen is a lifecycle change, so a major version.** It adds the transitions `merged → analysed` and `published → analysed`. A Complicated parent goes back from `published` to `broken-down` when one of its children is reopened. A parent can't be reopened directly.
- **Re-running the loop on the same Intent means resetting it.** The helper clears:
  - the approval fingerprints
  - the round counters
  - the Verdict
  - drift
  - the publish targets

  Findings from earlier cycles are kept with their cycle number. New branches get a `-r<n>` suffix, because the merged branch may still exist.
- **The DEV always approves the corrected Technical Solution,** even with `confirm_solution = false`.
- **A correction that fires a Complexity rule isn't continued as a Reopen.** Design stops and the DEV raises a new Story.
