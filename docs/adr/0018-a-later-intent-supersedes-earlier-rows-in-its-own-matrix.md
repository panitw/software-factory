---
status: accepted
---

# A later Intent supersedes earlier rows in its own matrix

Intent A is published, and its Edge-Case Matrix rows and their tests are on the App's Tests page. A later Intent B changes what should happen: the Source Issue raises a limit, or takes a behaviour away. A's row `EC-3` no longer holds, and A's tests of it fail in B's Quality Gate. Before v2.14 nothing recorded that A/EC-3 had been replaced: build could change A's test to pass without a trace, or change B's code back, and the Tests page kept showing A/EC-3 as current.

From v2.14, the row of B with the new outcome names the row it replaces in a last `Supersedes` column of B's Edge-Case Matrix, such as `PAY-1/EC-3`. That row is a **Superseded Row**.

- Only a row whose outcome the Source Issue or an answer gave (Origin `source` or `answer <n>`) may supersede one. Intake drafts it when the Source Issue changes the behaviour, and QA confirms it under Definition of Ready item 13. A conflict design finds on its own is a question for the DEV, never superseded on the AI's reading.
- The helper refuses a Supersedes that doesn't name a current row of a published Intent of the same Apps: a row already superseded is named by the row that replaced it. It checks at `verified`, at `solution-proposed` and again at `publish plan`, where another Intent may have superseded the same row first.
- A Bug supersedes nothing: it fixes the code to the rows that hold. A Test Backfill may only by the DEV's answer, when the App changed before v2.14 without a record.

## Considered Options

- **Edit the earlier Intent's trail**, marking A/EC-3 as replaced in A's `intent.md`. Rejected because A's trail is the record of what was delivered and approved then, and was right for its time. Changing it would also need A's Intent Branch, A's Change history and a republish of A's pages for someone else's change.
- **Reopen A.** Rejected because Reopen is for a technical decision that proved wrong; here the requirement changed, which is new work from a Source Issue.
- **Let the Quality Gate fail until someone deletes the earlier test.** Rejected because nothing would say why the test went, and the Tests page would still count A/EC-3 as covered by a test that no longer exists.

## Consequences

- The Quality Gate's `coverage` check fails when an Intent removes or renames an earlier published Intent's test while any row the test proves still holds. A changed test is for the Verification Gap lens, as the helper can't tell an edit's meaning; `factoryctl coverage report <ID>` lists the earlier tests in the files the Intent changed, for the Review Pack.
- Build triages a failing earlier test whose row isn't superseded as an `intent-gap`: the DEV either has the row superseded through design, or keeps the earlier behaviour.
- The Tests page and `test-coverage.md` show A/EC-3 with "Superseded by B/EC-n" and no tests, and count only rows that hold. A's own Intent page isn't republished: it shows what A delivered.
- A Reopen of A can't change a row a later Intent superseded.
- The Review Pack shows PO and QA each earlier outcome and the one replacing it.
