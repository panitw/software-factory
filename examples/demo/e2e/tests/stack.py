"""The demo's stand-in for a team's start and stop commands ([e2e] start and stop). It starts pay-api, as checked
out in the workspace, on the port in BASE_URL, and stops it. A real team starts its Apps with its own tooling, such
as docker compose. BASE_URL comes from [e2e] env when the gate runs this; run by hand, it is read from factory.toml."""
import os
import re
import signal
import subprocess
import sys
import time
import tomllib
import urllib.request
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[1]
PID = WORKSPACE / "tests" / ".stack.pid"


def base_url() -> str:
    if os.environ.get("BASE_URL"):
        return os.environ["BASE_URL"]
    config = tomllib.loads((WORKSPACE / ".software-factory" / "factory.toml").read_text(encoding="utf-8"))
    return config["e2e"]["env"]["BASE_URL"]


if sys.argv[1:] == ["start"]:
    url = base_url()
    # detached, its output to nothing: it outlives this command
    proc = subprocess.Popen([sys.executable, "-m", "src.pay.server"], cwd=WORKSPACE / "pay-api",
                            env={**os.environ, "BASE_URL": url}, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    PID.write_text(str(proc.pid))
    for _ in range(100):
        try:
            urllib.request.urlopen(url + "/health", timeout=1)
            sys.exit(0)
        except Exception:
            if proc.poll() is not None:
                port = re.sub(r"^.*:(\d+).*$", r"\1", url)
                sys.exit(f"pay-api exited at once: is port {port} ({url}) already in use?")
            time.sleep(0.1)
    sys.exit(f"pay-api did not answer at {url}")
elif sys.argv[1:] == ["stop"]:
    if PID.exists():
        try:
            os.kill(int(PID.read_text()), signal.SIGTERM)
        except ProcessLookupError:
            pass
        PID.unlink()
else:
    sys.exit("usage: stack.py start|stop")
