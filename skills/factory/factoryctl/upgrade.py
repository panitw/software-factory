"""Upgrade (v2.11): bring a Factory Workspace's factory skills, and the Tech Gov KB it reads from elsewhere, to their
latest versions. Every command is an argv array built here from validated config and the workspace's
skills-lock.json, never a shell. The helper never commits: the DEV commits the skill folders on a branch that isn't
an Intent Branch."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import config as cfgmod
from . import gitutil, intentbranch, knowledge, paths
from .util import ConfigError, FactoryError

FACTORY_SOURCE = "panitw/software-factory"
FACTORY_SKILLS = ("factory", "factory-intake", "factory-scope", "factory-design", "factory-build", "factory-accept")
LOCK_FILE = "skills-lock.json"
SKILL_PATHS = (".agents/skills", ".claude/skills", LOCK_FILE)
HELPER_VERSION_FILE = Path(__file__).resolve().parent.parent / "VERSION"


def installed_version(cfg: cfgmod.Config) -> str:
    """The version of the factory installed in the workspace; "" when there is none, or it predates v2.11."""
    for d in knowledge.WORKSPACE_SKILL_DIRS:
        path = cfg.root / d / "factory" / "VERSION"
        if path.is_file():
            return path.read_text(encoding="utf-8").strip()
    return ""


def version(cfg: cfgmod.Config) -> str:
    """The factory's version: the workspace's installed copy when there is one, else the helper's own."""
    if installed_version(cfg):
        return installed_version(cfg)
    return HELPER_VERSION_FILE.read_text(encoding="utf-8").strip() if HELPER_VERSION_FILE.is_file() else ""


def changes_link(ver: str) -> str:
    parts = ver.split(".")
    if len(parts) < 2:
        return ""
    return (f"https://github.com/{FACTORY_SOURCE}/blob/main/docs/spec/v{parts[0]}.{parts[1]}-development-loop.md"
            f"#what-changed-in-v{parts[0]}{parts[1]}")


def _lock(cfg: cfgmod.Config) -> dict[str, dict[str, Any]]:
    path = cfg.root / LOCK_FILE
    if not path.is_file():
        return {}
    try:
        skills = json.loads(path.read_text(encoding="utf-8")).get("skills", {})
    except (json.JSONDecodeError, AttributeError) as exc:
        raise FactoryError(f"{LOCK_FILE} can't be read: {exc}") from exc
    return skills if isinstance(skills, dict) else {}


def _check_branch(cfg: cfgmod.Config) -> None:
    if not intentbranch.active(cfg):
        return
    here = intentbranch.current(cfg)
    if here and here != intentbranch.base(cfg) and intentbranch.pattern(cfg).match(here):
        raise FactoryError(f"the workspace is on {here}, an Intent Branch: upgrade on the Base Branch "
                           f"({intentbranch.base(cfg)}) or a branch of its own, so the new skills reach every Intent")
    proc = intentbranch._run(cfg.root, "status", "--porcelain", "--", *SKILL_PATHS)
    if proc.stdout.strip():
        raise FactoryError("the skill folders have uncommitted changes: commit or discard them first, so the upgrade "
                           "is a change of its own:\n" + proc.stdout.rstrip())


def _step(item: str, status: str, detail: str = "", command: list[str] | None = None) -> dict[str, Any]:
    return {"item": item, "status": status, "detail": detail, "command": command or []}


def _factory(cfg: cfgmod.Config, lock: dict[str, dict[str, Any]], migrate: bool) -> tuple[list[dict], dict | None]:
    """The factory's own skills, from FACTORY_SOURCE. A workspace that installed them from elsewhere migrates first,
    on the DEV's yes (--migrate)."""
    installed = {n: lock[n].get("source", "") for n in FACTORY_SKILLS if n in lock}
    if not installed:
        copy = "copy skills/ from a fresh clone of the repository again, as the README's copy install says"
        return [_step("factory", "manual", f"not installed with npx skills (no entry in {LOCK_FILE}): {copy}")], None
    old = sorted({s for s in installed.values() if s != FACTORY_SOURCE})
    if old and not migrate:
        return [], {"from": old, "to": FACTORY_SOURCE, "skills": sorted(installed)}
    if old:
        steps = []
        remove = ["npx", "skills", "remove", *sorted(installed), "-y"]
        error = knowledge.run_npx(cfg, remove)
        if error:
            return [_step("factory", "failed", error, remove)], None
        add = ["npx", "skills", "add", FACTORY_SOURCE, "-p", "-y"]
        error = knowledge.run_npx(cfg, add)
        steps.append(_step("factory", "failed" if error else "migrated",
                           error or f"from {', '.join(old)} to {FACTORY_SOURCE}", add))
        return steps, None
    argv = ["npx", "skills", "update", "-p", "-y", "--source", FACTORY_SOURCE, "--discover", "--prune"]
    error = knowledge.run_npx(cfg, argv)
    return [_step("factory", "failed" if error else "updated", error, argv)], None


def _tech_gov_skills(cfg: cfgmod.Config, lock: dict[str, dict[str, Any]]) -> list[dict]:
    """The Tech Gov skills installed in the workspace, from their source as the lock records it."""
    by_source: dict[str, list[str]] = {}
    for entry in cfg.get("knowledge", "tech_gov"):
        name = entry["name"] if entry["kind"] == "skill" else ""
        if not name or not knowledge.installable(entry.get("source")) or not knowledge.in_workspace(cfg, name):
            continue
        source = lock.get(name, {}).get("source") or entry["source"]
        if knowledge.installable(source) and knowledge.SKILL_NAME_RE.match(name):
            by_source.setdefault(source, []).append(name)
    steps = []
    for source, names in by_source.items():
        argv = ["npx", "skills", "update", "-p", "-y", "--source", source, *names]
        error = knowledge.run_npx(cfg, argv)
        steps.append(_step(f"tech-gov skills from {source}: {', '.join(names)}", "failed" if error else "updated",
                           error, argv))
    return steps


def _git_caches(cfg: cfgmod.Config) -> list[dict]:
    """The git clones in the cache: Tech Gov KB entries of kind git, and the enterprise Gate Rules."""
    entries = [e for e in cfg.get("knowledge", "tech_gov") if e["kind"] == "git"]
    rules = cfg.data["knowledge"].get("gate_rules")
    if isinstance(rules, dict) and rules.get("kind") == "git":
        entries.append(rules)
    steps, seen = [], set()
    for entry in entries:
        key = (entry["url"], entry.get("ref", ""))
        if key in seen:
            continue
        seen.add(key)
        item = f"git {entry['url']}" + (f" ({entry['ref']})" if entry.get("ref") else "")
        try:
            path = cfgmod.resolve_location(cfg, entry, refresh=True)
            steps.append(_step(item, "updated", str(path)))
        except ConfigError as exc:
            steps.append(_step(item, "failed", str(exc)))
    return steps


def _move_ledgers(cfg: cfgmod.Config) -> list[dict]:
    """v2.16 (ADR-0019): the SDS ledgers move from .software-factory/technical-record/ to sds/, staged with git mv
    for the DEV to commit with the upgrade. A file already in sds/ stays, and its old copy is left for the DEV."""
    old = cfg.factory_dir / "technical-record"
    new = cfg.factory_dir / "sds"
    files = sorted(p for p in old.iterdir() if p.is_file()) if old.is_dir() else []
    if not files:
        return []
    steps = []
    new.mkdir(parents=True, exist_ok=True)
    for path in files:
        rel_old = path.relative_to(cfg.root).as_posix()
        rel_new = (new / path.name).relative_to(cfg.root).as_posix()
        if (new / path.name).exists():
            steps.append(_step(f"move {rel_old}", "manual", f"{rel_new} is there already: keep one of them"))
            continue
        tracked = gitutil.is_repo(cfg.root) and intentbranch._run(cfg.root, "ls-files", "--error-unmatch", "--",
                                                                  rel_old).returncode == 0
        argv = ["git", "mv", rel_old, rel_new]
        if tracked:
            done = intentbranch._run(cfg.root, "mv", rel_old, rel_new)
            steps.append(_step(f"move {rel_old}", "failed" if done.returncode else "moved",
                               done.stderr.strip()[:300] or f"to {rel_new}, staged", argv))
        else:
            path.rename(new / path.name)
            steps.append(_step(f"move {rel_old}", "moved", f"to {rel_new}"))
    if old.is_dir() and not any(old.iterdir()):
        old.rmdir()
    return steps


def _release(version: str | None) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in (version or "").split(".")[:3])
    except ValueError:
        return ()


def children_held(cfg: cfgmod.Config, before: str | None, after: str | None) -> bool:
    """v2.19 (ADR-0022): an upgrade across 2.19 on Confluence, where Child Intents' pages now wait for the last
    sibling by default. The skill says so once, with how to keep the earlier behaviour."""
    return (_release(before) < (2, 19) <= _release(after) and cfg.get("publish", "target") == "confluence"
            and cfg.get("publish", "children") == "with-parent")


def run(cfg: cfgmod.Config, migrate: bool = False) -> dict[str, Any]:
    _check_branch(cfg)
    before = installed_version(cfg)
    lock = _lock(cfg)
    steps, migration = _factory(cfg, lock, migrate)
    if migration:
        return {"version_before": before, "version_after": before, "needs_migration": migration, "steps": [],
                "_exit": 0}
    moved = _move_ledgers(cfg)
    steps += _tech_gov_skills(cfg, _lock(cfg)) + _git_caches(cfg) + moved
    after = installed_version(cfg)
    failed = [s for s in steps if s["status"] == "failed"]
    changed = gitutil.is_repo(cfg.root) and bool(
        intentbranch._run(cfg.root, "status", "--porcelain", "--", *SKILL_PATHS).stdout.strip())
    ledgers = [".software-factory/technical-record", ".software-factory/sds"] \
        if any(s["status"] == "moved" for s in moved) else []
    # v2.16: every App has a space of its own; the skill asks for the missing ones, one App at a time
    spaces = [a["name"] for a in cfg.apps if not a.get("confluence_space")]
    # v2.18: trails still in the layout from before Epic folders, which Housekeeping moves (ADR-0021)
    legacy = [t.name for t in paths.all_trails(cfg) if paths.is_legacy(cfg, t)]
    return {"children_held": children_held(cfg, before, after), "legacy_trails": legacy, "version_before": before, "version_after": after, "changes": changes_link(after) if after != before else "",
            "needs_migration": None, "steps": steps, "to_commit": (list(SKILL_PATHS) if changed else []) + ledgers,
            "apps_without_space": spaces, "_exit": 1 if failed else 0}
