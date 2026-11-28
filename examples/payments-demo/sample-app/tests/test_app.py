"""Initial tests, to be extended by the implementation agent."""
import importlib.util
from pathlib import Path
import unittest

MODULE_FILE = Path(__file__).resolve().parents[1] / "app.py"
spec = importlib.util.spec_from_file_location("sample_app", MODULE_FILE)
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class HealthTests(unittest.TestCase):
    def test_health(self):
        self.assertEqual(app.health(), {"status": "ok"})


class PaymentReferenceTests(unittest.TestCase):
    def test_valid_reference(self):
        self.assertTrue(app.validate_payment_reference("ABC123"))

    def test_lowercase_rejected(self):
        self.assertFalse(app.validate_payment_reference("abc123"))
