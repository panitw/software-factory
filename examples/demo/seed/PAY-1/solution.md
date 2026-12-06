# Technical Solution: PAY-1

## Approach

Add a pure `payment_reference(order_number, paid_on)` function to `src/pay/payments.py` and return its result from `get_payment` as `reference`. The function owns the format and the range check, so the endpoint only calls it.

## Changes per repo

### pay-api

1. `src/pay/payments.py`: `payment_reference(order_number: int, paid_on: date) -> str`. It raises `ValueError("order_number must be 1–999999")` outside the range (Tech Gov rule 3). Serves AC-1 and AC-2.
2. `src/pay/payments.py`: `get_payment` adds `"reference": payment_reference(order_number, paid_on)`. Serves AC-3.
3. `api/openapi.json`: add `"reference": {"type": "string", "example": "PAY-20261128-000042"}` to the response. Serves AC-3.

## Acceptance criteria coverage

| AC | How it is met | How it is tested |
|---|---|---|
| AC-1 | `payment_reference` formats `PAY-<yyyymmdd>-<6-digit order>` | `test_reference_format` (EC-1), `test_reference_largest_order` (EC-2) |
| AC-2 | range check raises `ValueError` naming `order_number` | `test_reference_rejects_zero` (EC-3), `test_reference_rejects_too_large` (EC-4) |
| AC-3 | `get_payment` returns `reference`; OpenAPI updated | `test_get_payment_has_reference` (EC-5) |

## Development Tasks

| Task | Action | Serves |
|---|---|---|
| DT-1 | Add `payment_reference` with the range check, and its unit tests | AC-1, AC-2 |
| DT-2 | Return `reference` from `get_payment` and the OpenAPI response, with a test | AC-3 |

## Boundaries

- **Always:** raise `ValueError` naming the field for invalid input (Tech Gov rule 3); test the normal case and each documented error (rule 2).
- **Never:** add a dependency (rule 1); change or remove any existing field of the `GET /payments/{id}` response.

## Errors

None: no API or caller-visible error changes. The change adds a field to the `GET /payments/{id}` response.

## Tech Gov KB

- Rule 1 (standard library only): no dependencies.
- Rule 2 (unit tests): tests for the normal case, both range errors and the endpoint field.
- Rule 3 (`ValueError` naming the field): `order_number` is named in the message.
- Rule 4 (money as integer minor units): not affected.

## Dependencies and read-repo changes

None.

## Diagrams

None: no trigger fires. The reference is computed inside the one endpoint that returns it, so no flow crosses components, no status or schema changes, and no rule has three or more branches.

## Field Mappings

None: no trigger fires. `pay-api` keeps no tables: the reference is computed from the order number and the payment date.

## Design Artifacts

- `design/api/pay-api/openapi.json`: the full updated spec, committed at build
- `design/decisions.md`: why the reference is computed, not stored

## Alternatives considered

- Store the reference in a column: rejected, because it duplicates data derivable from the order number and date.

## Change history

<!-- One row for each Reopen that changed this file (ADR-0007), added by the stage that changes it.
     The helper refuses to move on while a file changed since a Reopen has no row for it. -->

| Reopen | Date | Reported by | Reason | What changed in this file |
|---|---|---|---|---|
