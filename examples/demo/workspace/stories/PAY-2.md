---
story_key: PAY-2
epic: PAY-E1
jira_key:
source_link: demo
status: ready
actor: Customer service agent
priority: 2-Should have
story_summary: Refund a payment
---

## Background

Customer service refunds payments today by asking finance to do it by hand, which takes days.

## Expected outcome

A customer service agent can refund a payment through pay-api.

## Business logic

Refunds go back to the original payment method. Large refunds need approval.

## Acceptance criteria

1. The agent can refund a payment.
2. Refunds should work properly for all payments.

## Comments

- 2026-11-20, Finance lead: partial refunds must also be possible.
- 2026-11-22, PO: only full refunds for the first release.
