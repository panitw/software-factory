---
story_key: PAY-4
epic: PAY-E1
jira_key:
source_link: demo
status: done
actor: Finance officer
priority: 2-Should have
story_summary: Look up a payment by id
---

## Background

Finance officers look up a payment while reconciling a bank statement.

## Expected outcome

`GET /payments/{id}` returns the payment.

## Business logic

The response has the payment id, the order number, the payment date as `YYYY-MM-DD`, the amount in satang, and the payment reference.

## Acceptance criteria

1. Given payment 7 for order 42, paid on 2026-11-28 for 123450 satang, `GET /payments/7` returns its id, order number, date, amount and reference `PAY-20261128-000042`.
2. `GET /payments/{id}` for a payment that does not exist returns 404.
