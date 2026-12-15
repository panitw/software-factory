"""Factory Workspace: init, App repos as git submodules, add-app discovery, checkout.

Each App repo is a submodule at the workspace's top level (`<workspace>/<repo>/`). `.gitmodules`
is the list of repos: its `url`, and its `branch`, which is the repo's Base Branch. The workspace
never tracks the commit a submodule points at (`ignore = all`): what matters is the Base Branch.
"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import config as cfgmod
from . import gitutil
from .util import ConfigError, FactoryError, write_text

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
# The KB caches are local working state; Office lock files (~$Master.xlsx) must never reach a trail, and neither
# must the files a Source Issue attaches (ADR-0011: source.md records their hashes and the facts used).
GITIGNORE_REQUIRED = [".software-factory/cache/"]
GITIGNORE_OFFICE = "~$*"
GITIGNORE_ATTACHMENTS = ".software-factory/intents/*/attachments/"
# The same for the trails Housekeeping has archived (v2.7).
GITIGNORE_ARCHIVED_ATTACHMENTS = ".software-factory/intents/_archive/*/attachments/"
GITIGNORE_LINES = [*GITIGNORE_REQUIRED, GITIGNORE_OFFICE, GITIGNORE_ATTACHMENTS, GITIGNORE_ARCHIVED_ATTACHMENTS]
# Intent Trails are committed (ADR-0006); older workspaces ignored them, and init removes that line.
OLD_GITIGNORE_LINES = [".software-factory/intents/"]
GITMODULES = ".gitmodules"
REMOTE_URL = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|[\w.-]+@[\w.-]+:)", re.IGNORECASE)


@dataclass
class RepoLine:
    name: str
    branch: str
    url: str = ""


def read_manifest(root: Path) -> list[RepoLine]:
    """The App repos: every submodule in `.gitmodules`, named by its path."""
    path = root / GITMODULES
    if not path.exists():
        return []
    proc = subprocess.run(["git", "config", "--file", str(path), "--get-regexp", r"^submodule\..*\.(path|url|branch)$"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode not in (0, 1):  # 1: no matching keys
        raise ConfigError(f"cannot read {GITMODULES}: {proc.stderr.strip()[:300]}")
    found: dict[str, dict[str, str]] = {}
    for line in proc.stdout.splitlines():
        key, _, value = line.partition(" ")
        section, field = key[len("submodule."):].rsplit(".", 1)
        found.setdefault(section, {})[field] = value
    entries = []
    for section, info in found.items():
        name = info.get("path", "")
        if not name or "/" in name or not cfgmod.NAME_RE.match(name):
            raise ConfigError(f"{GITMODULES}: submodule '{section}' must sit at the workspace's top level (path = <repo>)")
        if not info.get("branch"):
            raise ConfigError(f"{GITMODULES}: submodule {name} has no branch (its Base Branch): "
                              f"git config -f {GITMODULES} submodule.{section}.branch <branch>")
        entries.append(RepoLine(name, info["branch"], info.get("url", "")))
    return sorted(entries, key=lambda e: e.name)


def init(root: Path) -> list[str]:
    """Add the factory's files to a workspace. Never overwrites anything."""
    created = []
    target = root / cfgmod.FACTORY_DIR / cfgmod.CONFIG_NAME
    if not target.exists():
        name = root.name.removesuffix("-workspace") or root.name
        text = (TEMPLATES / "factory.toml").read_text(encoding="utf-8").replace("{{name}}", name)
        write_text(target, text)
        created.append(str(target.relative_to(root)))
    gitignore = root / ".gitignore"
    existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    migrated = _drop_old_gitignore_lines(existing)
    if migrated != existing:
        write_text(gitignore, migrated)
        created.append(".gitignore (Intent Trails are now committed)")
        existing = migrated
    missing = [ln for ln in GITIGNORE_LINES if ln not in existing.splitlines()]
    if missing:
        block = ("" if not existing or existing.endswith("\n") else "\n")
        block += f"\n{GITIGNORE_COMMENT}\n" + "\n".join(missing) + "\n"
        write_text(gitignore, existing + block)
        created.append(".gitignore (factory block)")
    return created


GITIGNORE_COMMENT = ("# Software Factory: KB caches, Office lock files and source attachments stay out of git "
                     "(Intent Trails are committed)")


def _drop_old_gitignore_lines(text: str) -> str:
    """Remove the lines an older factory block used to ignore Intent Trails; nothing outside the block."""
    out, in_block = [], False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("# Software Factory:"):
            in_block = True
            if "Intent Trails and KB caches are local working state" in stripped:
                line = GITIGNORE_COMMENT + "\n"
        elif not stripped:
            in_block = False
        elif in_block and stripped in OLD_GITIGNORE_LINES:
            continue
        out.append(line)
    return "".join(out)


def is_local(url: str) -> bool:
    return not REMOTE_URL.match(url)


def _file_ok(url: str) -> list[str]:
    """Git refuses submodules from local paths by default; allow it only for a path the DEV gave."""
    return ["-c", "protocol.file.allow=always"] if is_local(url) else []


def remote_branches(url: str, base: str) -> tuple[str, bool]:
    """(default branch, whether `base` exists) for a repo URL or path, without cloning it."""
    refs = ["HEAD"] + ([f"refs/heads/{base}"] if base else [])
    proc = subprocess.run(["git", *_file_ok(url), "ls-remote", "--symref", url, *refs], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise FactoryError(f"cannot read {url}: {proc.stderr.strip()[:300]}")
    default, has_base = "main", False
    for line in proc.stdout.splitlines():
        if line.startswith("ref: refs/heads/") and line.endswith("\tHEAD"):
            default = line[len("ref: refs/heads/"):-len("\tHEAD")]
        elif base and line.endswith(f"\trefs/heads/{base}"):
            has_base = True
    return default, has_base or base == default


def github_url(org: str, name: str) -> str:
    return f"https://github.com/{org}/{name}.git"


def discover(cfg: cfgmod.Config, prefix: str) -> list[dict[str, Any]]:
    """GitHub repos named `<prefix>*`, skipping workspaces and archived repos."""
    if cfg.get("workspace", "git_host") != "github":
        raise FactoryError("without GitHub there is nothing to list: give the repos as URLs or paths with --repos")
    org = cfg.get("workspace", "git_org")
    base = cfg.get("workspace", "base_branch")
    proc = subprocess.run(["gh", "repo", "list", org, "--limit", "1000", "--json", "name,isArchived,defaultBranchRef"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise FactoryError(f"gh repo list {org} failed: {proc.stderr.strip()[:300]}")
    found = []
    for repo in json.loads(proc.stdout):
        name = repo["name"]
        if name.startswith(prefix) and not name.endswith("-workspace") and not repo.get("isArchived"):
            default = (repo.get("defaultBranchRef") or {}).get("name") or "main"
            has_base = bool(base) and (base == default or _gh_has_branch(org, name, base))
            found.append({"name": name, "url": github_url(org, name), "branch": base if has_base else default,
                          "default_branch": default, "on_base": has_base or not base})
    return sorted(found, key=lambda r: r["name"])


def _gh_has_branch(org: str, repo: str, branch: str) -> bool:
    proc = subprocess.run(["gh", "api", f"repos/{org}/{repo}/branches/{branch}", "--silent"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.returncode == 0


def _from_specs(cfg: cfgmod.Config, specs: list[str]) -> dict[str, dict[str, Any]]:
    """Candidates from repo URLs or local paths (no GitHub)."""
    base = cfg.get("workspace", "base_branch")
    out = {}
    for spec in specs:
        url = str((cfg.root / spec).resolve()) if is_local(spec) else spec
        name = Path(spec.rstrip("/")).name.removesuffix(".git")
        if not cfgmod.NAME_RE.match(name):
            raise FactoryError(f"cannot name a repo from {spec!r}")
        default, has_base = remote_branches(url, base)
        out[name] = {"name": name, "url": url, "branch": base if has_base else default,
                     "default_branch": default, "on_base": has_base or not base}
    return out


def add_app(cfg: cfgmod.Config, app: str, prefix: str | None, repos: list[str] | None, write: list[str],
            root: str = "") -> dict:
    prefix = prefix or next((a["prefix"] for a in cfg.apps if a["name"] == app), app.lower() + "-")
    if cfg.get("workspace", "git_host") == "github":
        candidates = {c["name"]: c for c in discover(cfg, prefix)}
        chosen = repos if repos is not None else sorted(candidates)
        unknown = [r for r in chosen if r not in candidates]
        if unknown:
            raise FactoryError(f"not found in {cfg.get('workspace', 'git_org')} with prefix '{prefix}': {unknown}")
    else:
        if not repos:
            raise FactoryError("without GitHub, give the App's repos as URLs or paths: --repos <url-or-path>,...")
        candidates = _from_specs(cfg, repos)
        chosen = list(candidates)
    bad_write = [w for w in write if w not in chosen]
    if bad_write:
        raise FactoryError(f"--write names repos that are not being added: {bad_write}")
    if not chosen:
        raise FactoryError(f"no repos found with prefix '{prefix}'")
    page_id = cfgmod.page_id(root) if root else ""
    if root and not page_id:
        raise FactoryError(f"--root must be a Confluence page link or ID: the root of the App's Technical Record, "
                           f"got {root!r}")
    if page_id and any(a["name"] == app for a in cfg.apps):
        raise FactoryError(f"App {app} already exists: set its confluence_root in {cfgmod.CONFIG_NAME}")
    if not gitutil.is_repo(cfg.root):
        raise FactoryError("the Factory Workspace must be a git repo before repos can be added (git init)")

    listed = {e.name for e in read_manifest(cfg.root)}
    added = []
    for name in chosen:
        if name in listed:
            continue
        c = candidates[name]
        if (cfg.root / name).exists():
            raise FactoryError(f"{name}/ already exists in the workspace and isn't a submodule: move it away first")
        proc = subprocess.run(["git", *_file_ok(c["url"]), "-C", str(cfg.root), "submodule", "add", "--quiet",
                               "-b", c["branch"], c["url"], name], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise FactoryError(f"adding {name} failed: {proc.stderr.strip()[:300]}" + _auth_hint(cfg, c["url"]))
        gitutil.git(cfg.root, "config", "--file", GITMODULES, f"submodule.{name}.ignore", "all")
        gitutil.git(cfg.root, "add", GITMODULES)
        added.append(name)

    blocks = []
    if not any(a["name"] == app for a in cfg.apps):
        page = f'"{page_id}"' if page_id else '""   # the root page of its Technical Record: required for Confluence'
        blocks.append(f'[[apps]]\nname = "{app}"\nprefix = "{prefix}"\nconfluence_root = {page}\n')
    added_repos = [r for r in chosen if r not in cfg.repos]
    for r in added_repos:
        mode = "write" if r in write else "read"
        gates = (
            '\ngates = [\n  # { kind = "test", run = ["make", "test"] },\n  # { kind = "lint", run = ["make", "lint"] },\n]'
            if mode == "write"
            else ""
        )
        blocks.append(f'[repos.{r}]\napp = "{app}"\nmode = "{mode}"{gates}\n')
    if blocks:
        path = cfg.root / cfgmod.FACTORY_DIR / cfgmod.CONFIG_NAME
        text = path.read_text(encoding="utf-8")
        write_text(path, text.rstrip("\n") + "\n\n" + "\n".join(blocks))

    base = cfg.get("workspace", "base_branch")
    off_base = {r: candidates[r]["branch"] for r in added if not candidates[r]["on_base"]}
    return {"app": app, "prefix": prefix, "repos": chosen, "write": write, "submodules_added": added,
            "config_repos_added": added_repos, "not_on_base_branch": off_base, "base_branch": base,
            "next": "fill in gate commands for write repos" + ("" if page_id else " and confluence_root")
                    + ", run 'factoryctl config check', then commit .gitmodules, the new repos and factory.toml"}


def _auth_hint(cfg: cfgmod.Config, url: str) -> str:
    if url.startswith("https://github.com/"):
        return " (if git asked for a password: gh auth setup-git)"
    return ""


def checkout_status(cfg: cfgmod.Config, name: str, base: str, intent_branches: set[str]) -> tuple[str, str]:
    """('ok' | 'intent' | 'switch' | 'dirty', current branch or 'HEAD') for a cloned repo."""
    path = cfg.repo_path(name)
    current = gitutil.current_branch(path)
    if current == base:
        return "ok", current
    if current in intent_branches:
        return "intent", current
    if gitutil.has_tracked_changes(path):
        return "dirty", current
    return "switch", current


def intent_branches(cfg: cfgmod.Config) -> dict[str, set[str]]:
    """Intent branches per repo, from every Intent Trail, so a repo mid-Intent is never switched away."""
    from .trail import all_intents  # local import: trail imports this module's callers

    out: dict[str, set[str]] = {}
    for state in all_intents(cfg):
        for repo, info in (state.get("repos") or {}).items():
            out.setdefault(repo, set()).add(info["branch"])
    return out


def checkout(cfg: cfgmod.Config, only: list[str] | None = None) -> dict:
    """Clone missing submodules, then put each clean repo on its Base Branch, fast-forwarded to origin.

    Never touches a repo with uncommitted changes or on an Intent branch; reports it instead.
    """
    manifest = read_manifest(cfg.root)
    unknown = sorted(set(only or []) - {e.name for e in manifest})
    if unknown:
        raise FactoryError(f"not in {GITMODULES}: {unknown}")
    busy = intent_branches(cfg)
    result: dict[str, Any] = {"cloned": [], "switched": [], "updated": [], "skipped": {}}
    for entry in manifest:
        if only is not None and entry.name not in only:
            continue
        path = cfg.repo_path(entry.name)
        if not gitutil.is_repo(path):
            proc = subprocess.run(["git", *_file_ok(entry.url), "-C", str(cfg.root), "submodule", "update", "--init",
                                   "--quiet", "--", entry.name], capture_output=True, text=True, encoding="utf-8", errors="replace")
            if proc.returncode != 0:
                result["skipped"][entry.name] = (f"cannot clone {entry.url}: {proc.stderr.strip()[:200]}"
                                                 + _auth_hint(cfg, entry.url))
                continue
            result["cloned"].append(entry.name)
        status, current = checkout_status(cfg, entry.name, entry.branch, busy.get(entry.name, set()))
        where = "a detached HEAD" if current == "HEAD" else current
        if status == "intent":
            result["skipped"][entry.name] = f"on Intent branch {current}"
            continue
        if status == "dirty":
            result["skipped"][entry.name] = f"on {where} with uncommitted changes"
            continue
        if gitutil.has_origin(path):
            fetch = subprocess.run(["git", *_file_ok(entry.url), "-C", str(path), "fetch", "--quiet", "origin",
                                    entry.branch], capture_output=True, text=True, encoding="utf-8", errors="replace")
            if fetch.returncode != 0:
                result["skipped"][entry.name] = f"cannot fetch {entry.branch}: {fetch.stderr.strip()[:200]}"
                continue
        if status == "switch":
            if not gitutil.has_ref(path, entry.branch):
                result["skipped"][entry.name] = f"has no branch {entry.branch}, locally or on origin"
                continue
            gitutil.git(path, "switch", "--quiet", entry.branch)
            result["switched"].append(f"{entry.name}: {where} → {entry.branch}")
        if gitutil.has_origin(path) and gitutil.ok(path, "rev-parse", "--verify", "--quiet",
                                                   f"refs/remotes/origin/{entry.branch}"):
            before = gitutil.head(path)
            if not gitutil.ok(path, "merge", "--ff-only", "--quiet", f"origin/{entry.branch}"):
                result["skipped"][entry.name] = (f"local {entry.branch} has commits that aren't on origin/{entry.branch}; "
                                                 "push them, or reset the branch, then run /factory init again")
                continue
            if gitutil.head(path) != before:
                result["updated"].append(entry.name)
    return result


def manifest_branch(cfg: cfgmod.Config, repo: str) -> str:
    for entry in read_manifest(cfg.root):
        if entry.name == repo:
            return entry.branch
    raise ConfigError(f"repo '{repo}' is not a submodule of the workspace (see {GITMODULES})")
