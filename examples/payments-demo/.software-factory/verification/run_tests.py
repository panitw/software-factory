"""Trusted test launcher, mounted read-only outside the agent workspace."""
import importlib.util
import sys
import unittest
from pathlib import Path


class PaymentAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("subject", "/workspace/sample-app/app.py")
        cls.app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.app)

    def test_health_preserved(self):
        self.assertEqual(self.app.health(), {"status": "ok"})

    def test_reference_contract(self):
        for value in ("ABC123", "A12345", "ABCDEF", "123456", "ABCDEFGHIJKL"):
            with self.subTest(value=value):
                self.assertIs(self.app.validate_payment_reference(value), True)
        for value in ("abc123", "ABC-123", "", "A" * 13, "A" * 5, " ABC123", "ABC123\n",
                      "ＡBC123", "ABC١٢٣", None, 123456, [], {}, True):
            with self.subTest(value=value):
                self.assertIs(self.app.validate_payment_reference(value), False)


if __name__ == "__main__":
    if sys.argv[1] == "unit":
        suite = unittest.defaultTestLoader.discover("/workspace/sample-app/tests")
    else:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(PaymentAcceptance)
    if suite.countTestCases() == 0:
        print("FAIL: no tests discovered", file=sys.stderr)
        sys.exit(1)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
