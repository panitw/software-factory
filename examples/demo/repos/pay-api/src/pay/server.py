"""pay-api over HTTP: GET /payments/{id} and GET /health, on the port in BASE_URL.

The demo has no database: PAYMENTS is the test environment's data, as a real App's test database would hold it.
Run it from the repo's top: python3 -m src.pay.server"""
import json
import os
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse

from src.pay.payments import get_payment

# The test environment's payments: id -> (order number, paid on, amount in satang)
PAYMENTS = {3: (7, date(2026, 11, 28), 5000), 7: (42, date(2026, 11, 28), 123450)}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            return self._send(200, {"ok": True})
        parts = self.path.strip("/").split("/")
        if len(parts) == 2 and parts[0] == "payments" and parts[1].isdigit() and int(parts[1]) in PAYMENTS:
            return self._send(200, get_payment(int(parts[1]), *PAYMENTS[int(parts[1])]))
        self._send(404, {"error": "payment not found"})

    def _send(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    url = urlparse(os.environ.get("BASE_URL", "http://localhost:8000"))
    HTTPServer((url.hostname or "localhost", url.port or 8000), Handler).serve_forever()
