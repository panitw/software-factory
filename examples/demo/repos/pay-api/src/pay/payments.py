"""Payment operations for the demo pay-api."""
from datetime import date


def get_payment(payment_id: int, order_number: int, paid_on: date, amount_satang: int) -> dict:
    """The payment as returned by GET /payments/{id}."""
    return {"id": payment_id, "order_number": order_number, "paid_on": paid_on.isoformat(),
            "amount_satang": amount_satang}
