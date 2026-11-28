"""Factory Workspace: init, repos.txt manifest, add-app discovery, sync."""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import config as cfgmod
from . import gitutil
from .util import ConfigError, FactoryError, write_text

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
GITIGNORE_LINES = [".software-factory/intents/", ".software-factory/cache/"]


@dataclass
class RepoLine:
    name: str
    branch: str
    url: str = ""


def read_manifest(root: Path) -> list[RepoLine]:
    path = root / "repos.txt"
    if not path.exists():
        return []
    entries = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            raise ConfigError(f"repos.txt line needs '<repo> <branch> [url]': {raw!r}")
        entries.append(RepoLine(parts[0], parts[1], parts[2] if len(parts) > 2 else ""))
    return entries


def init(root: Path) -> tuple[list[str], dict]:
    """Add the factory's files to a workspace. Never overwrites anything.

    Returns the files created, and what happened to the editor workspace file.
    """
    created = []
    target = root / cfgmod.FACTORY_DIR / cfgmod.CONFIG_NAME
    if not target.exists():
        name = root.name.removesuffix("-workspace") or root.name
        text = (TEMPLATES / "factory.toml").read_text(encoding="utf-8").replace("{{name}}", name)
        write_text(target, text)
        created.append(str(target.relative_to(root)))
    manifest = root / "repos.txt"
    if not manifest.exists():
        write_text(manifest, (TEMPLATES / "repos.txt").read_text(encoding="utf-8"))
        created.append("repos.txt")
    gitignore = root / ".gitignore"
    existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    missing = [ln for ln in GITIGNORE_LINES if ln not in existing.splitlines()]
    if missing:
        block = ("" if not existing or existing.endswith("\n") else "\n")
        block += "\n# Software Factory: Intent Trails and KB caches are local working state\n" + "\n".join(missing) + "\n"
        write_text(gitignore, existing + block)
        created.append(".gitignore (factory block)")
    editor = sync_editor_file(root)
    if editor["created"]:
        created.append(editor["file"])
    return created, editor


def editor_file(root: Path) -> Path:
    return root / f"{root.name}.code-workspace"


def editor_folders(root: Path) -> list[str]:
    """Folders the editor workspace should list: the workspace, then each repo in repos.txt."""
    try:
        repo_root = cfgmod.load(root).repo_root
    except ConfigError:
        repo_root = (root / "..").resolve()
    return ["."] + [Path(os.path.relpath(repo_root / e.name, root)).as_posix() for e in read_manifest(root)]


def sync_editor_file(root: Path) -> dict:
    """Create or extend `<folder>.code-workspace` so an editor shows the App repos beside the workspace.

    Only adds folders; never removes one or changes settings. A file that isn't plain JSON
    (comments, trailing commas) is left alone and the folders to add are reported.
    """
    path = editor_file(root)
    wanted = editor_folders(root)
    if not path.exists():
        write_text(path, json.dumps({"folders": [{"path": f} for f in wanted], "settings": {}}, indent="\t") + "\n")
        return {"file": path.name, "created": True, "added": wanted[1:], "problem": ""}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        folders = data["folders"]
        listed = {Path(f["path"]).as_posix().rstrip("/") for f in folders}
    except (json.JSONDecodeError, KeyError, TypeError):
        missing = [f for f in wanted if f"\"{f}\"" not in path.read_text(encoding="utf-8")]
        return {"file": path.name, "created": False, "added": [],
                "problem": f"{path.name} isn't plain JSON, so it was left alone" + (f"; add these folders: {missing}" if missing else "")}
    added = [f for f in wanted if f not in listed]
    if added:
        folders.extend({"path": f} for f in added)
        write_text(path, json.dumps(data, indent="\t", ensure_ascii=False) + "\n")
    return {"file": path.name, "created": False, "added": added, "problem": ""}


def editor_missing(root: Path) -> list[str] | None:
    """Folders the editor file lacks; None when the file is missing or unreadable."""
    path = editor_file(root)
    try:
        listed = {Path(f["path"]).as_posix().rstrip("/") for f in json.loads(path.read_text(encoding="utf-8"))["folders"]}
    except (OSError, json.JSONDecodeError, KeyError, TypeError):
        return None
    return [f for f in editor_folders(root) if f not in listed]


def discover(cfg: cfgmod.Config, prefix: str) -> list[dict[str, str]]:
    """Candidate repos for an App: `<prefix>*`, skipping workspaces and archived repos."""
    host = cfg.get("workspace", "git_host")
    base = cfg.get("workspace", "base_branch")
    found: list[dict[str, Any]] = []
    if host == "github":
        org = cfg.get("workspace", "git_org")
        proc = subprocess.run(
            ["gh", "repo", "list", org, "--limit", "1000", "--json", "name,isArchived,defaultBranchRef"],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise FactoryError(f"gh repo list {org} failed: {proc.stderr.strip()[:300]}")
        for repo in json.loads(proc.stdout):
            name = repo["name"]
            if name.startswith(prefix) and not name.endswith("-workspace") and not repo.get("isArchived"):
                default = (repo.get("defaultBranchRef") or {}).get("name") or "main"
                has_base = bool(base) and (base == default or _gh_has_branch(org, name, base))
                found.append({"name": name, "branch": base if has_base else default, "default_branch": default,
                              "on_base": has_base or not base})
    else:
        root = cfg.repo_root
        for path in sorted(root.iterdir()) if root.is_dir() else []:
            if path.name.startswith(prefix) and not path.name.endswith("-workspace") and path != cfg.root and gitutil.is_repo(path):
                default = gitutil.current_branch(path)
                has_base = bool(base) and gitutil.has_ref(path, base)
                found.append({"name": path.name, "branch": base if has_base else default, "default_branch": default,
                              "on_base": has_base or not base})
    return sorted(found, key=lambda r: r["name"])


def _gh_has_branch(org: str, repo: str, branch: str) -> bool:
    proc = subprocess.run(["gh", "api", f"repos/{org}/{repo}/branches/{branch}", "--silent"],
                          capture_output=True, text=True)
    return proc.returncode == 0


def add_app(cfg: cfgmod.Config, app: str, prefix: str | None, repos: list[str] | None, write: list[str],
            page_id: str = "") -> dict:
    prefix = prefix or next((a["prefix"] for a in cfg.apps if a["name"] == app), app.lower() + "-")
    candidates = {c["name"]: c for c in discover(cfg, prefix)}
    chosen = repos if repos is not None else sorted(candidates)
    unknown = [r for r in chosen if r not in candidates]
    if unknown:
        raise FactoryError(f"not found with prefix '{prefix}': {unknown}")
    bad_write = [w for w in write if w not in chosen]
    if bad_write:
        raise FactoryError(f"--write names repos that are not being added: {bad_write}")
    if not chosen:
        raise FactoryError(f"no repos found with prefix '{prefix}'")
    if page_id and not page_id.isdigit():
        raise FactoryError(f"--page-id must be a Confluence page ID (digits), got {page_id!r}")
    if page_id and any(a["name"] == app for a in cfg.apps):
        raise FactoryError(f"App {app} already exists: set its confluence_page_id in {cfgmod.CONFIG_NAME}")

    manifest = read_manifest(cfg.root)
    listed = {e.name for e in manifest}
    new_lines = [f"{r} {candidates[r]['branch']}" for r in chosen if r not in listed]
    if new_lines:
        path = cfg.root / "repos.txt"
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        write_text(path, text + ("" if not text or text.endswith("\n") else "\n") + "\n".join(new_lines) + "\n")

    blocks = []
    if not any(a["name"] == app for a in cfg.apps):
        page = f'"{page_id}"' if page_id else '""   # required for Confluence App pages'
        blocks.append(f'[[apps]]\nname = "{app}"\nprefix = "{prefix}"\nconfluence_page_id = {page}\n')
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

    cloned = sync(cfgmod.Config(cfg.root, cfg.data), only=set(chosen))
    editor = sync_editor_file(cfg.root)
    base = cfg.get("workspace", "base_branch")
    off_base = [r for r in chosen if r in [ln.split()[0] for ln in new_lines] and not candidates[r]["on_base"]]
    return {"app": app, "prefix": prefix, "repos": chosen, "write": write, "manifest_added": new_lines,
            "config_repos_added": added_repos, "cloned": cloned, "editor_file": editor,
            "not_on_base_branch": {r: candidates[r]["branch"] for r in off_base}, "base_branch": base,
            "next": "fill in gate commands for write repos" + ("" if page_id else " and confluence_page_id")
                    + ", then run 'factoryctl config check'"}


def sync(cfg: cfgmod.Config, only: set[str] | None = None) -> list[str]:
    cloned = []
    for entry in read_manifest(cfg.root):
        if only is not None and entry.name not in only:
            continue
        dest = cfg.repo_root / entry.name
        if dest.exists():
            continue
        if entry.url:
            cmd = ["git", "clone", "--quiet", "--branch", entry.branch, entry.url, str(dest)]
        elif cfg.get("workspace", "git_host") == "github":
            org = cfg.get("workspace", "git_org")
            cmd = ["gh", "repo", "clone", f"{org}/{entry.name}", str(dest), "--", "--quiet", "--branch", entry.branch]
        else:
            raise FactoryError(f"{entry.name} is not cloned and has no URL (git_host = 'none')")
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise FactoryError(f"cloning {entry.name} failed: {proc.stderr.strip()[:300]}")
        cloned.append(entry.name)
    return cloned


def checkout_status(cfg: cfgmod.Config, name: str, base: str, intent_branches: set[str]) -> tuple[str, str]:
    """('ok' | 'intent' | 'switch' | 'dirty', current branch) for a cloned repo."""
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
    """Switch clean clones that sit on another branch to their Base Branch (repos.txt)."""
    unknown = sorted(set(only or []) - {e.name for e in read_manifest(cfg.root)})
    if unknown:
        raise FactoryError(f"not in repos.txt: {unknown}")
    busy = intent_branches(cfg)
    switched, skipped = [], {}
    for entry in read_manifest(cfg.root):
        if only is not None and entry.name not in only:
            continue
        path = cfg.repo_path(entry.name)
        if not gitutil.is_repo(path):
            skipped[entry.name] = "not cloned"
            continue
        status, current = checkout_status(cfg, entry.name, entry.branch, busy.get(entry.name, set()))
        if status == "ok":
            continue
        if status == "intent":
            skipped[entry.name] = f"on Intent branch {current}"
        elif status == "dirty":
            skipped[entry.name] = f"on {current} with uncommitted changes"
        elif not gitutil.has_ref(path, entry.branch):
            skipped[entry.name] = f"has no branch {entry.branch}, locally or on origin"
        else:
            gitutil.git(path, "switch", "--quiet", entry.branch)
            switched.append(f"{entry.name}: {current} → {entry.branch}")
    return {"switched": switched, "skipped": skipped}


def manifest_branch(cfg: cfgmod.Config, repo: str) -> str:
    for entry in read_manifest(cfg.root):
        if entry.name == repo:
            return entry.branch
    raise ConfigError(f"repo '{repo}' is not listed in repos.txt")
