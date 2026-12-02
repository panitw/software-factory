| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | Goal / user value | OK | Background, Expected outcome |
| 2 | Acceptance criteria | OK | AC 1–3 in the story |
| 3 | Scope boundary | OK | Out of scope written from Business logic |
| 4 | Target system | OK | pay-api `src/pay/payments.py` |
| 5 | API contract | OK | `api/openapi.json` GET /payments/{id} |
| 6 | Data | ASSUMED | Reference is derived on read, not stored; `paid_on` is the payment date |
| 7 | Business rules & validation | OK | Business logic: format and 1–999999 |
| 8 | Error & edge cases | OK | AC-2 |
| 9 | Dependencies | N/A | None |
| 10 | Non-functional | N/A | Pure function |
| 11 | UX reference | N/A | API only |
| 12 | Test data & verification | OK | AC-1 example |
| 13 | Contradictions | OK | None found |
| 14 | Unreadable inputs | OK | None |

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|
