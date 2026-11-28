"""Codex is a proposal generator; its filesystem mounts are read-only."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

Path("/tmp/codex").mkdir(mode=0o700, exist_ok=True)
shutil.copyfile("/auth/auth.json", "/tmp/codex/auth.json")
Path("/tmp/codex/auth.json").chmod(0o600)

command = ["node", "/opt/codex/node_modules/@openai/codex/bin/codex.js", "exec",
           "--ignore-user-config", "--ignore-rules", "--ephemeral",
           "--skip-git-repo-check", "--sandbox", "read-only",
           "--disable", "shell_tool", "--disable", "shell_snapshot",
           "-c", 'web_search="disabled"', "-c", "project_doc_max_bytes=0",
           "-c", "features.multi_agent=false", "-c", "features.apps=false",
           "--output-schema", "/input/proposal.schema.json",
           "--output-last-message", "/tmp/proposal.json", "-"]
result = subprocess.run(command, input=sys.stdin.read(), text=True, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, cwd="/workspace")
# Do not persist raw model/CLI logs: they may contain credentials or source content.
if result.returncode:
    print(json.dumps({"error": "Codex CLI failed", "exit_code": result.returncode,
                      "detail": result.stderr[-2000:]}))
    sys.exit(result.returncode)
sys.stdout.write(Path("/tmp/proposal.json").read_text())
