---
story_key: PAY-1
epic: PAY-E1
jira_key:
source_link: demo
status: ready
actor: Finance officer
priority: 1-Must have
story_summary: Payments carry a readable reference
---

## Background

Finance officers reconcile bank statements by hand. Payments today have only an internal numeric id, which banks truncate.

## Expected outcome

Every payment gets a short reference that a person can read over the phone and that survives bank truncation.

## Business logic

The reference is `PAY-` followed by the payment date as `YYYYMMDD`, a hyphen, and the order number zero-padded to 6 digits. Order numbers are 1 to 999999.

## Acceptance criteria

1. Given order 42 paid on 2026-11-28, the reference is `PAY-20261128-000042`.
2. Given an order number outside 1–999999, no reference is produced and the error names `order_number`.
3. The reference is returned by `GET /payments/{id}` as `reference`.
