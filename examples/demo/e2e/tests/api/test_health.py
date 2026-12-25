import os
import unittest
import urllib.request


class Health(unittest.TestCase):
    def test_the_app_answers(self):
        with urllib.request.urlopen(os.environ["BASE_URL"] + "/health") as r:
            self.assertEqual(r.status, 200)
