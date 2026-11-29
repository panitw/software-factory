# Impact Analysis: PAY-1

## Read at

| Repo | Commit |
|---|---|
| pay-api | {{pay-api HEAD}} |
| pay-config | {{pay-config HEAD}} |

## Impact

| App | Repo | Impact |
|---|---|---|
| PAY | pay-api | `get_payment` gains `reference`; new `payment_reference()`; OpenAPI response schema |
| PAY | pay-config | none |

App page read: `published/PAY.md`. Risks: none; the change is additive to the response.
