#!/usr/bin/env bash
# Create the offline demo: a Factory Workspace with two App repos as submodules. The repos come from
# bare repos in remotes/, which stand in for the team's Git server. Everything is local git.
#
#   examples/demo/setup.sh [--seed-solution] [--with-e2e] [TARGET_DIR]
#
# --seed-solution  also creates Intent PAY-1 at 'solution-approved' (as if intake, scope and
#                  design had run), so factory-build and factory-accept can be tried on their own.
# --with-e2e       also gives the workspace an End-to-End Suite under tests/ and its [e2e] table:
#                  a stand-in in Python's standard library, so the gate's e2e check and a Test
#                  Backfill (/factory tests stories/PAY-4.md) run offline. DEMO_E2E_PORT sets its
#                  port (default 28765).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FACTORYCTL="$(cd "$HERE/../../skills/factory/scripts" && pwd)/factoryctl"
SEED=0
E2E=0
TARGET=""
for arg in "$@"; do
  case "$arg" in
    --seed-solution) SEED=1 ;;
    --with-e2e) E2E=1 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) TARGET="$arg" ;;
  esac
done
TARGET="${TARGET:-${TMPDIR:-/tmp}/factory-demo}"

if [[ -e "$TARGET" && -n "$(ls -A "$TARGET" 2>/dev/null)" ]]; then
  echo "setup: $TARGET exists and is not empty; choose another folder" >&2
  exit 1
fi
mkdir -p "$TARGET"
TARGET="$(cd "$TARGET" && pwd)"

init_repo() {  # <source dir> <dest dir>
  cp -R "$1" "$2"
  git -C "$2" init --quiet --initial-branch main
  git -C "$2" config user.name "${DEMO_GIT_NAME:-Demo Developer}"
  git -C "$2" config user.email "${DEMO_GIT_EMAIL:-demo@example.com}"
  git -C "$2" add -A
  git -C "$2" commit --quiet -m "initial"
}

make_remote() {  # <source dir> <name>: a bare repo in remotes/
  init_repo "$1" "$TARGET/.seed/$2"
  git clone --quiet --bare "$TARGET/.seed/$2" "$TARGET/remotes/$2.git"
  rm -rf "$TARGET/.seed/$2"
}

mkdir -p "$TARGET/.seed" "$TARGET/remotes"
make_remote "$HERE/repos/pay-api" pay-api
make_remote "$HERE/repos/pay-config" pay-config
rmdir "$TARGET/.seed"
init_repo "$HERE/workspace" "$TARGET/demo-workspace"

cd "$TARGET/demo-workspace"
for repo in pay-api pay-config; do
  git -c protocol.file.allow=always submodule add --quiet -b main "$TARGET/remotes/$repo.git" "$repo"
  git config --file .gitmodules "submodule.$repo.ignore" all
  git -C "$repo" config user.name "${DEMO_GIT_NAME:-Demo Developer}"
  git -C "$repo" config user.email "${DEMO_GIT_EMAIL:-demo@example.com}"
done
git add -A
git commit --quiet -m "App repos as submodules"

if [[ "$E2E" == 1 ]]; then  # as /factory init's factory/e2e branch would, once merged
  cp -R "$HERE/e2e/tests" tests
  PORT="${DEMO_E2E_PORT:-28765}"
  python3 - "$PORT" <<'PY'
import sys
from pathlib import Path
p = Path(".software-factory/factory.toml")
table = (
    "[e2e]  # the demo's stand-in suite (setup.sh --with-e2e): Python's standard library, no Node.js\n"
    'start = ["python3", "tests/stack.py", "start"]\n'
    'stop = ["python3", "tests/stack.py", "stop"]\n'
    'api = ["python3", "-m", "unittest", "discover", "-s", "tests/api", "-t", "tests/api"]\n'
    f'env = {{ BASE_URL = "http://localhost:{sys.argv[1]}" }}\n\n'
)
p.write_text(p.read_text().replace("[publish]\n", table + "[publish]\n", 1))
PY
  git add -A
  git commit --quiet -m "End-to-End Suite (demo stand-in) and [e2e]"
fi
"$FACTORYCTL" config check >/dev/null

if [[ "$SEED" == 1 ]]; then
  # the trail goes in its Epic's folder (v2.18): intent new says where
  TRAIL="$("$FACTORYCTL" intent new PAY-1 --kind story --title "Payment reference" --source stories/PAY-1.md --json \
    | python3 -c 'import json, sys; print(json.load(sys.stdin)["trail"])')"
  cp -R "$HERE/seed/PAY-1/." "$TRAIL/"
  if [[ "$E2E" == 1 ]]; then  # with an End-to-End Suite, the solution picks each row's test level
    python3 - "$TRAIL" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1]) / "solution.md"
why = ["decided inside payment_reference"] * 4 + ["get_payment adds the field, inside pay-api"]
rows = "".join(f"| EC-{n} | Unit | {'P2' if n == 2 else 'P1'} | {w} |\n" for n, w in enumerate(why, start=1))
levels = "## Test levels\n\n| EC | Level | Priority | Why |\n|---|---|---|---|\n" + rows + "\n"
p.write_text(p.read_text().replace("## Change history", levels + "## Change history", 1))
PY
  fi
  for repo in pay-api pay-config; do  # the commit design "read" each repo at, for factoryctl drift
    sed -i.bak "s/{{$repo HEAD}}/$(git -C "$repo" rev-parse HEAD)/" "$TRAIL/impact.md"
  done
  rm "$TRAIL/impact.md.bak"
  "$FACTORYCTL" intent advance PAY-1 verified --note "seeded" >/dev/null
  "$FACTORYCTL" intent set PAY-1 --complexity simple --note "no new integration or store; one shippable outcome" >/dev/null
  "$FACTORYCTL" intent advance PAY-1 analysed >/dev/null
  "$FACTORYCTL" intent advance PAY-1 solution-proposed >/dev/null
  "$FACTORYCTL" tech-review PAY-1 pass --note "seeded" >/dev/null
  "$FACTORYCTL" intent advance PAY-1 solution-approved --by dev --note "seeded" >/dev/null
fi

cat <<MSG
Demo ready in $TARGET
  demo-workspace/              Factory Workspace (open this folder, start your agent here)
    pay-api/                   App PAY, write repo (submodule)
    pay-config/                App PAY, read repo (submodule)
  remotes/                     stand-ins for the team's Git server

  cd $TARGET/demo-workspace
  $FACTORYCTL status
MSG
