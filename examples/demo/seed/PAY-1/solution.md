# Technical Solution: PAY-1

1. Add `payment_reference(order_number: int, paid_on: date) -> str` to `src/pay/payments.py`.
   It raises `ValueError("order_number must be 1–999999")` outside the range (Tech Gov rule 3).
2. `get_payment` adds `"reference": payment_reference(order_number, paid_on)`.
3. Unit tests for AC-1, both AC-2 bounds (0 and 1000000), and AC-3 (Tech Gov rule 2).
4. `api/openapi.yaml`: add `reference: {type: string, example: PAY-20261128-000042}` to the response.

No dependencies (Tech Gov rule 1). Design Artifacts: `design/api/pay-api/openapi.yaml`, `design/sequence-reference.mmd`, `design/decisions.md`.
