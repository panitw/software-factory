#!/usr/bin/env bash
# Create the offline demo: a Factory Workspace with two App repos as submodules. The repos come from
# bare repos in remotes/, which stand in for the team's Git server. Everything is local git.
#
#   examples/demo/setup.sh [--seed-solution] [TARGET_DIR]
#
# --seed-solution  also creates Intent PAY-1 at 'solution-approved' (as if intake, scope and
#                  design had run), so factory-build and factory-accept can be tried on their own.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FACTORYCTL="$(cd "$HERE/../../skills/factory/scripts" && pwd)/factoryctl"
SEED=0
TARGET=""
for arg in "$@"; do
  case "$arg" in
    --seed-solution) SEED=1 ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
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
"$FACTORYCTL" config check >/dev/null

if [[ "$SEED" == 1 ]]; then
  "$FACTORYCTL" intent new PAY-1 --kind story --title "Payment reference" --source stories/PAY-1.md >/dev/null
  cp -R "$HERE/seed/PAY-1/." .software-factory/intents/PAY-1/
  for repo in pay-api pay-config; do  # the commit design "read" each repo at, for factoryctl drift
    sed -i.bak "s/{{$repo HEAD}}/$(git -C "$repo" rev-parse HEAD)/" .software-factory/intents/PAY-1/impact.md
  done
  rm .software-factory/intents/PAY-1/impact.md.bak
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
