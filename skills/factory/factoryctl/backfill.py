"""Test Backfill (v2.13, ADR-0017): an Intent that adds End-to-End Suite tests for behaviour an App already has, and
changes no App repository. Its plan has no repos, only the workspace's suite paths and the Apps it tests; its
Edge-Case Matrix describes the behaviour as it is; a Bug's backfill names the earlier fix instead of a root cause."""
from __future__ import annotations

import re
from typing import Any

from . import gitutil
from .config import Config, e2e_configured
from .trail import EVIDENCE_RE, WORKSPACE, Trail, _parse_matrix, _section, all_intents, without_history
from .util import FactoryError, read_json
from .workspace import manifest_branch

COVERS_RE = re.compile(r"([A-Z][A-Z0-9]*-\d+(?:\.\d+)*)/(EC-\d+)")
EARLIER_FIX = "Earlier fix"


def is_backfill(state: dict[str, Any]) -> bool:
    return bool(state.get("backfill"))


def check_can_start(cfg: Config) -> None:
    if not e2e_configured(cfg):
        raise FactoryError("a Test Backfill adds End-to-End Suite tests, but factory.toml has no [e2e]: run /factory "
                           "init to set up the suite, and merge factory/e2e into the workspace's Base Branch first")


def plan_apps(t: Trail) -> list[str]:
    plan = read_json(t.file("plan.json"), {})
    apps = plan.get("apps") if isinstance(plan, dict) else None
    return sorted({a for a in apps if isinstance(a, str)}) if isinstance(apps, list) else []


def apps_of(cfg: Config, state: dict[str, Any]) -> list[str]:
    """The Apps an Intent was delivered to: those of the repos it built in, or for a Test Backfill, plan.json's
    "apps"."""
    if is_backfill(state):
        return plan_apps(Trail(cfg, state["id"]))
    return sorted({cfg.app_of(r) for r in state.get("repos", {}) if r in cfg.repos})


def plan_problems(t: Trail, plan: dict[str, Any], state: dict[str, Any]) -> list[str]:
    """A backfill's plan: no App repo, the workspace's suite paths, the Apps it tests, and tasks only on workspace.
    Any other Intent names no "apps": its repos say which Apps it changes."""
    if not is_backfill(state):
        return ["plan.json 'apps' is for a Test Backfill, which changes no App repo: this Intent's repos give its Apps"] \
            if "apps" in plan else []
    problems = []
    if plan.get("repos"):
        problems.append("a Test Backfill changes no App repo: plan.json 'repos' must be empty. To change an App, "
                        "use a Story or Task that isn't a backfill")
    if WORKSPACE not in plan:
        problems.append("a Test Backfill needs plan.json 'workspace': {\"paths\": [\"tests/...\"]}, the suite files it writes")
    apps = plan.get("apps")
    known = {a["name"] for a in t.cfg.apps}
    if not (isinstance(apps, list) and apps and all(isinstance(a, str) for a in apps)):
        problems.append("a Test Backfill needs plan.json 'apps': the Apps whose behaviour its tests cover, such as [\"PAY\"]")
    else:
        problems += [f"plan.json 'apps' names {a!r}, which is not an App in factory.toml" for a in apps if a not in known]
    for task in plan.get("tasks", []):
        if isinstance(task, dict) and any(r != WORKSPACE for r in task.get("repos") or []):
            problems.append(f"Development Task {task.get('id')} names {task.get('repos')}: a Test Backfill's tasks "
                            "change only the workspace's tests/")
    return problems


def matrix_problems(t: Trail, state: dict[str, Any]) -> list[str]:
    """Origin `code` (a row read from the code, citing repo/path:line) and the Covers column are a backfill's."""
    rows, problems = _parse_matrix(t)
    if problems:
        return []
    backfill = is_backfill(state)
    out = []
    for row in rows:
        origin = row["origin"].split(" ")[0].lower()
        if origin == "code" and not backfill:
            out.append(f"{row['ec']} Origin 'code' is for a Test Backfill, which describes behaviour as it is")
        elif origin == "code" and not EVIDENCE_RE.search(row["origin"]):
            out.append(f"{row['ec']} Origin 'code' must cite where it was read, as code repo/path:line")
        covers = row.get("covers", "")
        if covers and not backfill:
            out.append(f"{row['ec']}: the Covers column is for a Test Backfill")
        elif covers:
            out += _covers_problems(t, row["ec"], covers)
    return out


def unit_only_acs(t: Trail) -> set[str]:
    """The AC-n whose every Edge-Case Matrix row is Unit in '## Test levels': in a backfill, existing unit tests in
    the App repos prove them, named in coverage.json, so no Development Task writes anything for them (v2.13.1)."""
    from .e2e import test_levels
    from .trail import AC_RE
    levels = test_levels(t) or {}
    rows, problems = _parse_matrix(t)
    if problems:
        return set()
    by_ac: dict[str, list[str]] = {}
    for row in rows:
        for n in AC_RE.findall(row["refines"]):
            by_ac.setdefault(f"AC-{n}", []).append(levels.get(row["ec"], {}).get("level", ""))
    return {ac for ac, kinds in by_ac.items() if kinds and all(k == "unit" for k in kinds)}


def covers(t: Trail) -> dict[str, list[tuple[str, str]]]:
    """EC-n -> the earlier Intents' rows it covers, as (Intent, EC-n), from the Covers column."""
    rows, problems = _parse_matrix(t)
    if problems:
        return {}
    return {row["ec"]: COVERS_RE.findall(row.get("covers", "")) for row in rows if row.get("covers")}


def _covers_problems(t: Trail, ec: str, text: str) -> list[str]:
    named = COVERS_RE.findall(text)
    if not named or COVERS_RE.sub("", text).strip(" ,;") != "":
        return [f"{ec} Covers {text!r} must name earlier rows as <Intent>/EC-n, such as PAY-1/EC-5"]
    apps = set(plan_apps(t))
    published = {s["id"]: s for s in all_intents(t.cfg) if s["state"] == "published"}
    out = []
    for iid, row in named:
        state = published.get(iid)
        if state is None:
            out.append(f"{ec} covers {iid}/{row}, but {iid} is not a published Intent")
            continue
        if apps and not apps & set(apps_of(t.cfg, state)):
            out.append(f"{ec} covers {iid}/{row}, but {iid} was delivered to {apps_of(t.cfg, state) or 'no App'}, "
                       f"not to plan.json 'apps' {sorted(apps)}")
            continue
        earlier, _ = _parse_matrix(Trail(t.cfg, iid))
        if row not in {r["ec"] for r in earlier}:
            out.append(f"{ec} covers {iid}/{row}, which is not a row of {iid}'s Edge-Case Matrix")
            continue
        from .supersede import covered_problem  # v2.14: a superseded row no longer holds
        problem = covered_problem(t.cfg, ec, iid, row, skip=t.id)
        if problem:
            out.append(problem)
    return out


def earlier_fix_text(t: Trail) -> str:
    path = t.file("solution.md")
    return (_section(without_history(path.read_text(encoding="utf-8")), EARLIER_FIX) or "").strip() if path.exists() else ""


def bug_problems(t: Trail) -> list[str]:
    """A Bug's backfill: the Bug is already fixed, so design names the earlier fix, and no task reproduces it."""
    problems = []
    if not earlier_fix_text(t):
        problems.append("a Bug's Test Backfill needs '## Earlier fix' in solution.md: the Intent, pull request or "
                        "commit that fixed it, and why the Bug happened, in plain terms")
    for task in read_json(t.file("plan.json"), {}).get("tasks", []):
        if isinstance(task, dict) and task.get("reproduces"):
            problems.append(f"Development Task {task.get('id')} has reproduces, but a Test Backfill's Bug is already "
                            "fixed: its test passes on the current code")
    return problems


def base_text(cfg: Config, repo: str, rel: str) -> str | None:
    """A file of an App repo as it is on its Base Branch (origin's when the repo has one), or None."""
    root = cfg.repo_path(repo)
    branch = manifest_branch(cfg, repo)
    for ref in ([f"origin/{branch}"] if gitutil.has_origin(root) else []) + [branch]:
        if gitutil.ok(root, "cat-file", "-e", f"{ref}:{rel}"):
            return gitutil.git(root, "show", f"{ref}:{rel}", check=False)
    return None


def existing_test_problem(cfg: Config, repo: str, rel: str, test: str) -> str:
    """A backfill's Unit row names a unit test that already exists in an App repo on its Base Branch."""
    if repo not in cfg.repos:
        return f"{repo} is not a repo in factory.toml"
    text = base_text(cfg, repo, rel)
    if text is None:
        return f"{repo}/{rel} is not on {repo}'s Base Branch"
    if not re.search(r"(?<!\w)" + re.escape(test) + r"(?!\w)", text):
        return f"{test!r} is not in {repo}/{rel} on its Base Branch"
    return ""
