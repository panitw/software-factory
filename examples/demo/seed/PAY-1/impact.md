# Impact Analysis: PAY-1

## Read at

| Repo | Commit |
|---|---|
| pay-api | {{pay-api HEAD}} |
| pay-config | {{pay-config HEAD}} |

## Impact

| App | Repo | Impact |
|---|---|---|
| PAY | pay-api | `get_payment` (`pay-api/src/pay/payments.py:5`) gains `reference`; new `payment_reference()`; OpenAPI response schema (`pay-api/api/openapi.json`) |
| PAY | pay-config | none |

Technical Record read: the root `published/PAY/index.md`; no generated pages yet, as nothing has been published to PAY. Risks: none; the change is additive to the response.

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|
