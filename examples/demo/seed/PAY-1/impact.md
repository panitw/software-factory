# Impact Analysis: PAY-1

## Read at

| Repo | Commit |
|---|---|
| pay-api | {{pay-api HEAD}} |
| pay-config | {{pay-config HEAD}} |

## Impact

| App | Repo | Impact |
|---|---|---|
| PAY | pay-api | `get_payment` (`pay-api/src/pay/payments.py:5`) gains `reference`; new `payment_reference()`; OpenAPI response schema (`pay-api/api/openapi.yaml`) |
| PAY | pay-config | none |

App page read: `published/PAY.md`. Risks: none; the change is additive to the response.
