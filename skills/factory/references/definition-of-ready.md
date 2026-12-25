# Definition of Ready

An **Intent** passes Intent Verification only when every item below is `OK`, `ASSUMED` or `N/A`. A workspace can replace this file through `factory.toml` `[readiness] checklist = "<path>"`. A replacement must keep the same table shape, because the helper reads the statuses.

## Statuses

| Status | Meaning | Passes? |
|---|---|---|
| `OK` | Settled, and the evidence is cited (issue text, comment, attachment, `repo/path:line`, KB page) | yes |
| `ASSUMED` | A low-risk choice nobody would notice in the result, such as naming, file layout or log wording. It is listed in the Intent and **confirmed at Output Review** | yes, except items 2 and 7 |
| `N/A` | Genuinely does not apply, for example UX for a batch job. Give a one-line reason; never use `OK` for this | yes |
| `GAP-CLARIFY` | Missing, but a safe, reversible default exists. State the default in the question | no, until answered |
| `GAP-BLOCKER` | Building without it means guessing something the PO or QA would notice, or something expensive to undo: schema, public API contract, money or limits, security, data deletion | no, until answered |

**When in doubt, use `GAP-BLOCKER`.** Items 2 (Acceptance criteria) and 7 (Business rules & validation) can **never** be `ASSUMED`. The helper refuses `verified` if they are, or if any item has no status.

**`ASSUMED` or `GAP-CLARIFY`?** Ask yourself: *would the PO or QA notice or care if the guess were different?* If no, it's `ASSUMED`, and the row says what you assumed. If yes, it's `GAP-CLARIFY` with your proposed default, and somebody decides. An assumption belongs to the item it concerns, for example an error-message wording under item 8. A row may carry several assumptions.

## Items

| # | Item | Ready when… | Usually settled by | Severity if missing |
|---|---|---|---|---|
| 1 | Goal / user value | Who needs what, and why, fits in 1–2 sentences | Summary, description or Background, parent Epic | BLOCKER |
| 2 | Acceptance criteria | Each criterion is an observable, testable business statement the PO would recognise. No "works properly". The precise inputs and outcomes go in the Edge-Case Matrix | Acceptance criteria field or section, comments | BLOCKER |
| 3 | Scope boundary | What's in and what's explicitly out is clear. No "etc." hiding work | Description, linked issues | CLARIFY (BLOCKER if an AC depends on it) |
| 4 | Target system | It's known which Apps and repos change | Components and labels, the Apps' SDSs, a code search | CLARIFY; the code usually settles it |
| 5 | API contract | For API work: method, path, request and response fields with types, error codes, auth, or a pointer to an OpenAPI spec | Attachments, the repo's existing OpenAPI files | BLOCKER for new or changed public endpoints |
| 6 | Data | The source and target of every field are known (table and column, or upstream system). Schema changes are identified | DB migration repo, existing models | BLOCKER if a schema change or data source is unknown |
| 7 | Business rules & validation | Calculations, thresholds, statuses and validation rules are written down, with examples. A rule that covers a group in reference data (a code list, a master table, a package type) covers **every** member of the group, not only the examples the Source Issue gives | Business logic section, description, BRS, comments | BLOCKER |
| 8 | Error & edge cases | Behaviour for invalid input, not-found, duplicates, upstream failure and empty results is defined, as rows of the Edge-Case Matrix in `intent.md`. Cite the rows as evidence | Description, AC, the existing code | CLARIFY; propose defaults that follow the existing code |
| 9 | Dependencies | Blocking issues are done (or the plan doesn't need them). Required access, secrets and environments exist | Issue links and their status | BLOCKER if a blocking link is open |
| 10 | Non-functional | Only when relevant: performance target, permissions, audit logging, PII handling | Description, Tech Gov KB | CLARIFY; BLOCKER for permission or PII rules |
| 11 | UX reference | For UI work: a mockup, HTML or screenshot exists and matches the AC | Attachments, links | BLOCKER for UI work |
| 12 | Test data & verification | QA can tell how to verify it: sample inputs and expected outputs, or an environment | AC, comments, QA sub-tasks | CLARIFY |
| 13 | Contradictions | Description, AC, comments and attachments agree. A later comment doesn't silently override the AC. Where this Intent changes behaviour an earlier published Intent specified, each row it changes is named in `Supersedes` and the Source Issue says so (v2.14) | Everything above; `sds/test-coverage.md` for the earlier rows | BLOCKER; quote both sides |
| 14 | Unreadable inputs | Every referenced link and attachment was opened and read | Your own gathering log | CLARIFY (BLOCKER if it's the spec or BRS itself) |

## Items for a Bug

A **Bug** is checked against items 1–14 and these too (v2.8). QA raised the Bug, so QA owns all four. Items B1, B2 and B3 can **never** be `ASSUMED`, and B1 is never `N/A`: a Bug always comes from testing a Story. The helper refuses `verified` for a Bug while any of them has no status.

| # | Item | Ready when… | Usually settled by | Severity if missing |
|---|---|---|---|---|
| B1 | Tested story | The Story (or Jira Task) whose testing found the Bug is known. It is a linked issue of either type, whatever the link type, or the Story a linked QA Task tests. Name every one you find; ask if it isn't clear which | Issue links; for a markdown Bug, its `tested` front matter | BLOCKER; propose the likeliest Story under the same Epic |
| B2 | Reproduce steps | Someone could follow them and see the Bug: where it starts (the screen or menu, or the API method and path), the data used (user, record, input values), the steps in order, and the environment | Steps to reproduce, test data, the environment field; the code, for which screen or method is meant | BLOCKER |
| B3 | Expected result | What should happen is an observable outcome ("Task IDs listed newest first"). "As the requirement says" or "works correctly" passes only when B1's Story has the acceptance criterion that says it: cite it | Expected result, the tested Story's acceptance criteria | BLOCKER |
| B4 | Evidence | At least one artifact shows the actual result: a screenshot, a request and response, a log or an output file. It is saved in `attachments/` and `source.md` says what it shows. One you can't open is item 14 | Attachments, Actual result | CLARIFY: QA may answer that there is none and the steps reproduce it, which settles it. BLOCKER if the actual result isn't written down either |

The Bug's expected result must agree with the tested Story's acceptance criteria. If it doesn't, that is item 13, for the PO.

## Check the code before asking anyone

Settle **facts** from the code and the KBs, with a `repo/path:line` or page citation. "Which table stores the vendor status?" is a code search, not a question for the PO. Ask people only about **intent**, meaning what *should* happen.

## Who owns which question

| Role | Typically owns items |
|---|---|
| PO | 1, 2 (QA's for a Bug), 3, 7, 13, and 10 for *who may* do something (permissions, PII rules) |
| BA | 11, and 7 when a BRS exists |
| DEV | 4, 5, 6, 9, and 10 for performance and audit mechanics |
| QA | 8, 12, and for a Bug 2, B1, B2, B3 and B4 |

## Writing a good question

Bad: "Please clarify the validation rules."

Good: "**[PO · BLOCKER · DoR 7]** When `vendor_code` already exists, should the API (a) reject with 409, or (b) update the existing vendor? (a) is safer. (b) needs an audit-trail decision."
