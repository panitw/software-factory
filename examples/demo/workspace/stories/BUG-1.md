---
story_key: BUG-1
issue_type: bug
tested: [PAY-1]
epic: PAY-E1
jira_key:
source_link: demo
status: open
actor: QA
priority: 2-Should have
story_summary: Reference is not zero-padded for short order numbers
---

## Problem

Found in SIT while testing PAY-1. For orders with fewer than 6 digits, `GET /payments/{id}` returns a reference whose order number isn't padded, so the bank truncates it differently from other payments.

## Expected

The order number in the reference is always 6 digits, zero-padded: order 7 paid on 2026-11-28 gives `PAY-20261128-000007`.

## Actual

Order 7 paid on 2026-11-28 gives `PAY-20261128-7`.

## Steps to reproduce

Environment: SIT. Test data: payment 3, for order 7, paid on 2026-11-28, 5000 satang.

1. Call `GET /payments/3`.
2. Read `reference` in the response.

## Acceptance criteria

1. Given order 7 paid on 2026-11-28, the reference is `PAY-20261128-000007`.
2. Given order 999999 paid on 2026-11-28, the reference is `PAY-20261128-999999`.

## Evidence

Response from step 1:

```json
{"id": 3, "order_number": 7, "paid_on": "2026-11-28", "amount_satang": 5000, "reference": "PAY-20261128-7"}
```
