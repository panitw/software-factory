"""Preflight: can this machine and this Factory Workspace run the factory?

Deterministic, local checks only. Checks that need the host agent's Atlassian MCP or its
installed skills are returned as `agent_checks` for the skill to run. Nothing is recorded:
every run looks at the machine and the files again.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import config as cfgmod
from . import e2e, gitutil, intentbranch, knowledge
from .gates import _run_command, run_suite
from .trail import DEPENDENCY_MET, Trail, all_intents
from .util import ConfigError, FactoryError, read_json
from .workspace import GITIGNORE_ATTACHMENT_LINES, GITIGNORE_PROOF_LINES, GITIGNORE_OFFICE, GITIGNORE_REQUIRED, GITMODULES, checkout_status, intent_branches, read_manifest

TIMEOUT = 30
SYMBOL = {"ok": "✓", "fail": "✗", "warn": "!", "skip": "–"}


def _run(argv: list[str], cwd: Path | None = None) -> tuple[int | None, str]:
    try:
        proc = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT)
    except FileNotFoundError:
        return None, f"{argv[0]} not found"
    except subprocess.TimeoutExpired:
        return None, f"timed out after {TIMEOUT}s"
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


class Report:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []
        self.agent_checks: list[dict[str, Any]] = []
        self.notes: list[str] = []

    def add(self, group: str, cid: str, ok: bool, detail: str = "", fix: str = "", required: bool = True) -> bool:
        status = "ok" if ok else ("fail" if required else "warn")
        self.checks.append({"group": group, "id": cid, "status": status, "required": required,
                            "detail": detail, "fix": "" if ok else fix})
        return ok

    def skip(self, group: str, cid: str, detail: str) -> None:
        self.checks.append({"group": group, "id": cid, "status": "skip", "required": False, "detail": detail, "fix": ""})

    def agent(self, cid: str, check: str, fix: str) -> None:
        self.agent_checks.append({"id": cid, "check": check, "fix": fix, "required": True})


def run(start: Path, deep: bool = False) -> dict[str, Any]:
    r = Report()
    try:
        root: Path | None = cfgmod.find_workspace(start)
    except ConfigError:
        root = None
    here = root or start.resolve()
    _machine(r, here)
    _workspace_files(r, here, root is not None)

    cfg = None
    if root is None:
        r.skip("config", "config", "no factory.toml yet")
    else:
        cfg = _config(r, root)
    if cfg is None:
        r.notes.append("checks that depend on factory.toml were not run")
    else:
        _git_host(r, cfg)
        _repos(r, cfg, deep)
        _suite(r, cfg, deep)
        _knowledge(r, cfg)
        _atlassian(r, cfg)

    failed = [c["id"] for c in r.checks if c["status"] == "fail"]
    return {
        "ready": not failed,
        "workspace": str(root) if root else None,
        "has_config": root is not None,
        "failed": failed,
        "checks": r.checks,
        "agent_checks": r.agent_checks,
        "notes": r.notes,
    }


def _machine(r: Report, here: Path) -> None:
    v = sys.version_info
    r.add("machine", "python", v >= (3, 11), f"Python {v.major}.{v.minor}.{v.micro}", "install Python 3.11 or newer")
    code, out = _run(["git", "--version"])
    has_git = r.add("machine", "git", code == 0, out if code == 0 else "git not found", "install git")
    if not has_git:
        r.skip("machine", "git-user", "needs git")
        return
    name = _run(["git", "config", "user.name"], cwd=here)
    email = _run(["git", "config", "user.email"], cwd=here)
    missing = [k for k, (c, o) in (("user.name", name), ("user.email", email)) if c != 0 or not o]
    r.add("machine", "git-user", not missing,
          f"{name[1]} <{email[1]}>" if not missing else f"git {' and '.join(missing)} not set",
          'git config --global user.name "Your Name" && git config --global user.email you@example.com '
          "(the Verdict is recorded under user.name)")


def _workspace_files(r: Report, here: Path, has_config: bool) -> None:
    r.add("workspace", "workspace-git", gitutil.is_repo(here), str(here),
          "this folder must be a git repo: git init, or clone the team's Factory Workspace")
    r.add("workspace", "factory-toml", has_config,
          f"{cfgmod.FACTORY_DIR}/{cfgmod.CONFIG_NAME}" + ("" if has_config else " missing"),
          "run /factory init (factoryctl workspace init)")
    gitignore = here / ".gitignore"
    lines = gitignore.read_text(encoding="utf-8").splitlines() if gitignore.is_file() else []
    missing = [ln for ln in GITIGNORE_REQUIRED if ln not in lines]
    ignored = gitutil.is_repo(here) and gitutil.ok(here, "check-ignore", "-q", f"{cfgmod.FACTORY_DIR}/intents/x/state.json")
    detail = (f".gitignore lacks {missing}" if missing else
              ".gitignore still ignores Intent Trails, which are now committed (ADR-0006)" if ignored else
              ".gitignore keeps KB caches out of git; Intent Trails are committed")
    r.add("workspace", "gitignore", not missing and not ignored, detail, "run /factory init (factoryctl workspace init)")
    office = GITIGNORE_OFFICE in lines
    r.add("workspace", "gitignore-office", office,
          ".gitignore keeps Office lock files out of git" if office else
          f".gitignore lacks ['{GITIGNORE_OFFICE}']: an open Office file's lock file (~$Master.xlsx) could be committed "
          "into a trail", "run /factory init (factoryctl workspace init)", required=False)
    lacking = [ln for ln in GITIGNORE_ATTACHMENT_LINES if ln not in lines]
    r.add("workspace", "gitignore-attachments", not lacking,
          ".gitignore keeps Source Issue attachments out of git (ADR-0011)" if not lacking else
          f".gitignore lacks {lacking}: a Source Issue's attachments could be committed into a trail, "
          "archived or not, in an Epic's folder or not, and they stay out of git (ADR-0011)", "run /factory init (factoryctl workspace init)",
          required=False)
    unkept = [ln for ln in GITIGNORE_PROOF_LINES if ln not in lines]
    r.add("workspace", "gitignore-proofs", not unkept,
          ".gitignore keeps Proof files out of git (ADR-0026)" if not unkept else
          f".gitignore lacks {unkept}: screenshots and videos of a Proof show as untracked files in a trail",
          "run /factory init (factoryctl workspace init)", required=False)
    _skills(r, here)


SKILL_FOLDERS = (".claude/skills", ".agents/skills", ".github/skills")


def _skills(r: Report, here: Path) -> None:
    """Skills installed in the workspace are folders. On Windows, git checks a symlink out as a small text file
    (core.symlinks=false), and the agent then has no such skill."""
    found = [p for base in SKILL_FOLDERS if (here / base).is_dir()
             for p in sorted((here / base).iterdir()) if p.name == "factory" or p.name.startswith("factory-")]
    if not found:
        return  # installed elsewhere: as a plugin, or in the user's own skills folder
    files = [p.relative_to(here).as_posix() for p in found if not p.is_dir()]
    r.add("workspace", "skills", not files,
          f"{', '.join(files)} {'is a file' if len(files) == 1 else 'are files'}, not a folder: a symlink that git "
          "checked out as a file (core.symlinks=false, as on Windows)" if files else
          f"{len(found)} factory skill folders in the workspace",
          "install the skills by copying the folders, not linking them: see 'Install on Windows' in the README")


def _config(r: Report, root: Path) -> cfgmod.Config | None:
    try:
        cfg = cfgmod.load(root)
    except ConfigError as exc:
        r.add("config", "config", False, str(exc), "fix .software-factory/factory.toml, then run /factory init again")
        return None
    problems = []
    try:
        cfg.gate_rules()
    except FactoryError as exc:
        problems.append(str(exc))
    if not cfg.checklist.is_file():
        problems.append(f"Definition of Ready checklist not found: {cfg.checklist}")
    r.add("config", "config", not problems, "; ".join(problems) or "factory.toml is valid",
          "fix .software-factory/factory.toml (factoryctl config check shows the details)")
    r.add("config", "apps", bool(cfg.apps), ", ".join(a["name"] for a in cfg.apps) or "no Apps configured",
          "add an App: /factory add-app NAME", required=False)
    return cfg


def _git_host(r: Report, cfg: cfgmod.Config) -> None:
    if cfg.get("workspace", "git_host") != "github":
        for cid in ("gh", "gh-auth", "gh-org"):
            r.skip("git-host", cid, "git_host = none")
        return
    org = cfg.get("workspace", "git_org")
    code, out = _run(["gh", "--version"])
    if not r.add("git-host", "gh", code == 0, out.splitlines()[0] if code == 0 and out else "gh not found",
                 "install the GitHub CLI: https://cli.github.com"):
        r.skip("git-host", "gh-auth", "needs gh")
        r.skip("git-host", "gh-org", "needs gh")
        return
    code, _ = _run(["gh", "auth", "status"])
    if not r.add("git-host", "gh-auth", code == 0, "signed in" if code == 0 else "not signed in", "gh auth login"):
        r.skip("git-host", "gh-org", "needs gh sign-in")
        return
    code, out = _run(["gh", "repo", "list", org, "--limit", "1"])
    r.add("git-host", "gh-org", code == 0, f"can see {org}" if code == 0 else f"cannot list {org}: {out[:200]}",
          f"check workspace.git_org, and that your GitHub account can see '{org}' (gh auth status)")


def _repos(r: Report, cfg: cfgmod.Config, deep: bool) -> None:
    try:
        manifest = {e.name: e for e in read_manifest(cfg.root)}
    except ConfigError as exc:
        r.add("repos", "gitmodules", False, str(exc), f"fix {GITMODULES}, or re-add the App with /factory add-app")
        return
    busy = intent_branches(cfg)
    planned = read_repos_planned(cfg)
    for name in sorted(set(manifest) - set(cfg.repos)):
        r.add("repos", f"repo:{name}", False, f"a submodule, but not in factory.toml",
              f"add it to factory.toml with /factory add-app, or remove the submodule", required=False)
    rules = None
    for name, repo in sorted(cfg.repos.items()):
        cid = f"repo:{name}"
        path = cfg.repo_path(name)
        entry = manifest.get(name)
        if entry is None:
            r.add("repos", cid, False, f"in factory.toml but not a submodule of the workspace",
                  f"add it with /factory add-app {repo['app']}")
            continue
        if not gitutil.is_repo(path):
            r.add("repos", cid, False, f"{name}/ is not cloned", "run /factory init (it clones every submodule)")
            continue
        try:
            gitutil.resolve_commit(path, entry.branch)
            has_branch = True
        except FactoryError:
            has_branch = False
        if not r.add("repos", cid, has_branch, f"{repo['mode']}, Base Branch {entry.branch}",
                     f"branch '{entry.branch}' not found: git -C {name} fetch, or fix the submodule's branch in {GITMODULES}"):
            continue
        status, current = checkout_status(cfg, name, entry.branch, busy.get(name, set()))
        if status in ("switch", "dirty"):
            where = "a detached HEAD" if current == "HEAD" else current
            r.add("repos", f"checkout:{name}", False,
                  f"on {where}, work starts from {entry.branch}" + (" (uncommitted changes)" if status == "dirty" else ""),
                  f"run /factory init: it puts {name} on {entry.branch} (factoryctl workspace checkout)" if status == "switch"
                  else f"commit or stash the changes in {name}, then run /factory init", required=False)
        if repo["mode"] != "write" and name in planned:
            rules = rules or cfg.gate_rules()
            lacking = cfgmod.missing_gate_kinds(repo, rules)
            r.add("repos", f"gates-needed:{name}", not lacking,
                  f"read repo that {', '.join(planned[name])} will change" + (f", with no gate of kind {lacking}" if lacking else ""),
                  f"run /factory init: it offers to set up the gates {name} lacks, so its changes can pass the gate")
        if repo["mode"] != "write" and name not in planned:
            continue
        missing = [g["run"][0] for g in repo["gates"] if not _executable(g["run"][0], path)]
        kinds = ", ".join(f"{g['kind']}: {g['run'][0]}" for g in repo["gates"])
        r.add("repos", f"gates:{name}", not missing, kinds if not missing else f"not found: {', '.join(missing)}",
              "install the tools the gate commands need, or fix the gate commands in factory.toml")
        if deep and not missing:
            rules = rules or cfg.gate_rules()
            _deep(r, cfg, name, repo, entry.branch, rules)
    if not deep and any(repo["mode"] == "write" for repo in cfg.repos.values()):
        r.notes.append("gate commands were looked up, not run: run /factory init --deep to run them once")


def read_repos_planned(cfg: cfgmod.Config) -> dict[str, list[str]]:
    """Read repos an unfinished Intent's plan.json will change (read_overrides), with those Intents."""
    out: dict[str, list[str]] = {}
    for state in all_intents(cfg):
        if state["state"] in DEPENDENCY_MET:  # merged: its changes are in
            continue
        plan = read_json(Trail(cfg, state["id"]).file("plan.json"), {}) or {}
        for o in plan.get("read_overrides", []) if isinstance(plan, dict) else []:
            if isinstance(o, dict) and o.get("repo") in cfg.repos:
                out.setdefault(o["repo"], []).append(state["id"])
    return out


def _executable(cmd: str, repo: Path) -> bool:
    if os.sep in cmd or "/" in cmd:
        path = Path(cmd) if Path(cmd).is_absolute() else repo / cmd
        return path.is_file() and os.access(path, os.X_OK)
    return shutil.which(cmd) is not None


def _deep(r: Report, cfg: cfgmod.Config, name: str, repo: dict[str, Any], branch: str, rules: dict[str, Any]) -> None:
    cid = f"deep:{name}"
    path = cfg.repo_path(name)
    current = gitutil.current_branch(path)
    if current != branch:
        r.skip("repos", cid, f"on branch {current}, not {branch}: switch to {branch} to run its gates")
        return
    if gitutil.has_tracked_changes(path):
        r.skip("repos", cid, "has uncommitted changes: commit or stash them to run its gates")
        return
    failed = []
    for gate in repo["gates"]:
        timeout = min(gate.get("timeout_seconds", rules["gate_timeout_seconds"]), rules["gate_timeout_seconds"])
        result = _run_command(path, gate["run"], timeout)
        if not result["passed"]:
            failed.append(f"{gate['kind']} ({result['reason']})")
    r.add("repos", cid, not failed,
          f"gates pass on {branch}" if not failed else f"fails on {branch} before any change: {', '.join(failed)}",
          f"fix the gates on {branch} first; until then the Quality Gate fails for every Intent in {name}",
          required=False)


def _suite(r: Report, cfg: cfgmod.Config, deep: bool) -> None:
    """[e2e] (v2.12): its commands can be found; with --deep, the End-to-End Suite passes on the Base Branch."""
    steps = e2e.suite_steps(cfg)
    if not steps:
        return
    missing = sorted({argv[0] for _, argv in steps if not _executable(argv[0], cfg.root)})
    found = r.add("e2e", "e2e-commands", not missing,
                  ", ".join(f"{step}: {argv[0]}" for step, argv in steps) if not missing else f"not found: {', '.join(missing)}",
                  "install the tools the [e2e] commands need (such as Node.js for Playwright: cd tests && npm ci), "
                  "or fix [e2e] in factory.toml")
    setup = e2e.setup_state(cfg)
    if setup != "none":
        r.add("e2e", "e2e-setup", setup == "ok",
              {"ok": "the suite's dependencies are installed", "never": "the suite's dependencies were never installed "
               "on this machine", "stale": "tests/ dependencies or [e2e] setup changed since they were installed"}[setup],
              "run /factory init (factoryctl e2e setup); until then the e2e check fails", required=False)
    if not deep or not found:
        return
    if setup in ("never", "stale"):
        r.skip("e2e", "deep:e2e", "the suite's dependencies aren't installed: run factoryctl e2e setup first")
        return
    base = intentbranch.base(cfg) if intentbranch.active(cfg) else ""
    here = gitutil.current_branch(cfg.root) if base else ""
    if base and here != base:
        r.skip("e2e", "deep:e2e", f"the workspace is on {here}, not {base}: switch to {base} to run the suite")
        return
    failed = [f"{x['kind'].removeprefix('e2e-')} ({x['reason']})" for x in run_suite(cfg, cfg.gate_rules(), [])
              if not x["passed"]]
    r.add("e2e", "deep:e2e", not failed,
          "the End-to-End Suite passes" + (f" on {base}" if base else "") if not failed
          else f"fails before any change: {', '.join(failed)}",
          "fix the suite (or the Apps) first; until then the Quality Gate fails for every Intent", required=False)


def _knowledge(r: Report, cfg: cfgmod.Config) -> None:
    entries = cfg.get("knowledge", "tech_gov")
    if not entries:
        r.add("knowledge", "tech-gov", False, "no Tech Gov KB configured",
              "add your standards to [knowledge] tech_gov, so designs are checked against them", required=False)
    for idx, entry in enumerate(entries):
        cid = f"tech-gov[{idx}]"
        if entry["kind"] == "skill":
            r.agent(f"tech-gov-skill:{entry['name']}", f"the '{entry['name']}' skill is installed in this agent",
                    knowledge.fix_hint(entry))
            if knowledge.installable(entry.get("source")):
                here = knowledge.in_workspace(cfg, entry["name"])
                r.add("knowledge", f"tech-gov-installed:{entry['name']}", here,
                      "in the workspace" if here else "not installed in the workspace, so a clone of it lacks the skill",
                      f"run /factory init to install it into the workspace from {entry['source']}", required=False)
            continue
        try:
            path = cfgmod.resolve_location(cfg, entry)
            ok, detail = path.exists(), str(path)
        except ConfigError as exc:
            ok, detail = False, str(exc)
        where = entry.get("url") or entry.get("path")
        r.add("knowledge", cid, ok, detail if ok else f"{where}: {detail}",
              f"check that {where} exists and you can read it")
    local_pages = cfg.get("knowledge", "existing_apps") == "local"
    if local_pages:
        rel = cfg.get("publish", "local_dir")
        exists = (cfg.root / rel).is_dir()
        r.add("knowledge", "app-pages", exists,
              f"{rel}/" if exists else f"{rel}/ doesn't exist yet: design writes an App overview from the code",
              f"write each App's overview at {rel}/<APP>/index.md, the root of its SDS, or let Publish "
              "create the rest", required=False)


def atlassian_needed(cfg: cfgmod.Config) -> dict[str, bool]:
    jira = cfg.get("sources", "tracker") == "jira"
    confluence = cfg.get("knowledge", "existing_apps") == "confluence" or cfg.get("publish", "target") == "confluence"
    return {"jira": jira, "confluence": confluence}


def _atlassian(r: Report, cfg: cfgmod.Config) -> None:
    need = atlassian_needed(cfg)
    if not (need["jira"] or need["confluence"]):
        r.skip("atlassian", "atlassian", "markdown Source Issues and local SDSs: no Jira or Confluence")
        return
    uses = " and ".join(k.capitalize() for k, v in need.items() if v)
    site = cfg.get("sources", "atlassian_site")
    r.add("atlassian", "atlassian-site", bool(site), site or "[sources] atlassian_site is not set",
          "run /factory init to choose the site")
    r.agent("atlassian-signin", f"the Atlassian MCP is connected and signed in (needed for {uses})",
            "connect the official Atlassian MCP in your agent and sign in")
    if site:
        r.agent("atlassian-site-access", f"{site} is among the sites this account can reach",
                f"ask your Atlassian admin for access to {site}, or fix [sources] atlassian_site")
    if need["jira"] and cfg.get("sources", "jira_ac_field"):
        field = cfg.get("sources", "jira_ac_field")
        r.agent("jira-ac-field", f"Jira has a field named '{field}'",
                "fix [sources] jira_ac_field, or remove it to read ACs from the description")
    if need["confluence"]:
        missing = [a["name"] for a in cfg.apps if not cfg.root_page(a["name"]) or not cfg.space(a["name"])]
        r.add("atlassian", "confluence-roots", not missing,
              "every App has its space and the root page of its SDS" if not missing
              else f"no confluence_space or confluence_root for {', '.join(missing)}",
              "run /factory init (or /factory upgrade) to choose each App's space and root page")
        for app in cfg.apps:
            if cfg.root_page(app["name"]):
                where = f" in space {cfg.space(app['name'])}" if cfg.space(app["name"]) else ""
                r.agent(f"confluence-root:{app['name']}",
                        f"Confluence page {cfg.root_page(app['name'])}, the root of {app['name']}'s SDS, "
                        f"is readable{where}",
                        f"fix confluence_root or confluence_space for {app['name']}, or ask for access to the page")
    r.notes.append("write access to Jira and Confluence is not checked: it is first used at Publish")


def render(result: dict[str, Any]) -> str:
    lines = []
    group = None
    for c in result["checks"]:
        if c["group"] != group:
            group = c["group"]
            lines.append(f"{group}:")
        lines.append(f"  {SYMBOL[c['status']]} {c['id']:<22} {c['detail']}")
        if c["fix"]:
            lines.append(f"      fix: {c['fix']}")
    if result["agent_checks"]:
        lines.append("to check in the agent (Atlassian MCP, skills):")
        lines += [f"  ? {a['id']:<22} {a['check']}" for a in result["agent_checks"]]
    lines += [f"note: {n}" for n in result["notes"]]
    failed = result["failed"]
    lines.append("ready" if not failed else f"not ready: {len(failed)} required check(s) failed: {', '.join(failed)}")
    return "\n".join(lines)
