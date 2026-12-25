---
story_key: PAY-5
epic: PAY-E1
jira_key:
source_link: demo
status: ready
actor: Finance officer
priority: 1-Must have
story_summary: References for order numbers up to 9,999,999
---

## Background

The shop's order numbers passed 999,999 this month. Payments for those orders get no reference today, so finance officers can't reconcile them.

## Expected outcome

Payments for order numbers up to 9,999,999 get a reference too.

## Business logic

Order numbers are now 1 to 9,999,999. The order number in the reference is still zero-padded to 6 digits; an order number of 7 digits is written in full. The rest of the reference stays as it is.

## Acceptance criteria

1. Given order 1000000 paid on 2026-11-28, the reference is `PAY-20261128-1000000`.
2. Given order 42 paid on 2026-11-28, the reference is still `PAY-20261128-000042`.
3. Given an order number outside 1–9,999,999, no reference is produced and the error names `order_number`.
