import unittest
from datetime import date

from src.pay.payments import get_payment


class GetPaymentTests(unittest.TestCase):
    def test_returns_payment_fields(self):
        payment = get_payment(7, 42, date(2026, 11, 28), 125000)
        self.assertEqual(payment["order_number"], 42)
        self.assertEqual(payment["amount_satang"], 125000)


if __name__ == "__main__":
    unittest.main()
