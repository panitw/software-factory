---
id: PAY-1
source: stories/PAY-1.md
source_kind: story
parent:
complexity:
title: Payment reference
---

## Goal

Every payment carries a human-readable reference that survives bank truncation, so finance officers can reconcile statements.

## Acceptance criteria

- **AC-1** Given order 42 paid on 2026-11-28, the reference is `PAY-20261128-000042`.
- **AC-2** Given an order number outside 1–999999, a `ValueError` naming `order_number` is raised.
- **AC-3** `GET /payments/{id}` returns the reference as `reference` (OpenAPI updated).

## Out of scope

Storing references; changing existing payment ids.

## Assumptions

- The payment date is the date the payment was made (`paid_on`), not the date of the request.

## Answers

(none needed)
