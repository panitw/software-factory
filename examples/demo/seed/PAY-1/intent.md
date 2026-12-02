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

## Edge-Case Matrix

| EC | Given | When | Then | Refines | Origin |
|---|---|---|---|---|---|
| EC-1 | order 42, paid on 2026-11-28 | the reference is built | it is `PAY-20261128-000042` | AC-1 | source |
| EC-2 | order 999999, the largest allowed | the reference is built | it is `PAY-<date>-999999`, six digits | AC-1 | assumed |
| EC-3 | order number 0 | the reference is built | `ValueError` naming `order_number` | AC-2 | source |
| EC-4 | order number 1000000 | the reference is built | `ValueError` naming `order_number` | AC-2 | source |
| EC-5 | an existing payment | `GET /payments/{id}` is called | the body has `reference` | AC-3 | source |

## Out of scope

Storing references; changing existing payment ids.

## Assumptions

- The payment date is the date the payment was made (`paid_on`), not the date of the request.

## Answers

(none needed)

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|
