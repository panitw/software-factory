# End-to-End Suite (demo)

The demo's stand-in for a Playwright suite, in Python's standard library so it runs offline.

- `api/test_*.py`: API tests, `unittest` cases that call `BASE_URL` with `urllib`. A test's name is its method name, such as `test_get_payment_7`.
- `stack.py start|stop`: starts and stops pay-api as the workspace has it checked out (`pay-api/src/pay/server.py`), on the port in `BASE_URL`: `[e2e] env` when the gate runs it, else the same value read from `factory.toml`. pay-api's test data has payment 7 (order 42, as in PAY-1 and PAY-4) and payment 3 (order 7, as in BUG-1).

The App's code and its test data are pay-api's, not the suite's: a Test Backfill writes only the files here.
