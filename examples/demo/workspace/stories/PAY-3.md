---
story_key: PAY-3
epic: PAY-E1
jira_key:
source_link: demo
status: ready
actor: Customer
priority: 2-Should have
story_summary: Customers can get a payment receipt, and have it emailed
---

## Background

Customers call the contact centre for proof of payment. Staff copy the payment details into an email by hand, which is slow and error-prone.

## Expected outcome

pay-api produces a receipt for any payment, and can email it to the customer through the company Notification service. Contact-centre staff stop writing receipts by hand. PDF receipts and automatic sending on payment are out of scope.

## Business logic

- A receipt contains the payment id, the order number, the payment date as `YYYY-MM-DD`, and the amount in baht with a thousands separator and two decimals. For example, 123450 satang is `1,234.50`.
- Receipts are emailed through the Notification service, which pay-api does not call today. The call is `POST {NOTIFY_URL}/v1/messages` with the JSON body `{"to": "<email>", "template": "payment-receipt", "data": <receipt>}`. The service answers `202` when it accepts the message.
- The Notification service needs no credentials inside the internal network. The `payment-receipt` template already exists and is owned by the Notification team.
- `NOTIFY_URL` is a new setting in pay-config: `https://notify.example.com` in production, `https://notify.test.example.com` elsewhere. Ops has reviewed and agreed to the new setting.
- Only contact-centre staff call these endpoints, through the existing internal gateway, which already restricts access. They may send a receipt to whatever address the customer gives on the call. The address is not stored, and is not written to logs.
- An email address is valid when it has exactly one `@` with text on both sides.
- Errors are returned as JSON `{"error": "<message>"}`.

## Acceptance criteria

1. Given payment 7 for order 42, paid on 2026-11-28 for 123450 satang, `GET /payments/7/receipt` returns `{"payment_id": 7, "order_number": 42, "paid_on": "2026-11-28", "amount": "1,234.50"}`.
2. Given 5 satang, the receipt amount is `0.05`.
3. `GET /payments/{id}/receipt` for a payment that does not exist returns 404.
4. `POST /payments/7/receipt/email` with `{"email": "a@example.com"}` calls the Notification service once, with template `payment-receipt` and the receipt from criterion 1 as `data`, and returns 202.
5. `POST /payments/7/receipt/email` with `{"email": "a.example.com"}` returns 400 with an error naming `email`, and the Notification service is not called.
6. When the Notification service answers anything other than 202, or does not answer within 5 seconds, pay-api returns 502 and does not retry.
7. `POST /payments/{id}/receipt/email` for a payment that does not exist returns 404, and the Notification service is not called.
8. `POST /payments/7/receipt/email` with no `email`, or with a body that is not JSON, returns 400 with an error naming `email`.
