"""Factory Workspace: init, repos.txt manifest, add-app discovery, sync."""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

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


def init(root: Path) -> list[str]:
    """Add the factory's files to a workspace. Never overwrites anything."""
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
    return created


def discover(cfg: cfgmod.Config, prefix: str) -> list[dict[str, str]]:
    """Candidate repos for an App: `<prefix>*`, skipping workspaces and archived repos."""
    host = cfg.get("workspace", "git_host")
    found: list[dict[str, str]] = []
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
                branch = (repo.get("defaultBranchRef") or {}).get("name") or "main"
                found.append({"name": name, "branch": branch})
    else:
        root = cfg.repo_root
        for path in sorted(root.iterdir()) if root.is_dir() else []:
            if path.name.startswith(prefix) and not path.name.endswith("-workspace") and path != cfg.root and gitutil.is_repo(path):
                found.append({"name": path.name, "branch": gitutil.current_branch(path)})
    return sorted(found, key=lambda r: r["name"])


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
    return {"app": app, "prefix": prefix, "repos": chosen, "write": write, "manifest_added": new_lines,
            "config_repos_added": added_repos, "cloned": cloned,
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


def manifest_branch(cfg: cfgmod.Config, repo: str) -> str:
    for entry in read_manifest(cfg.root):
        if entry.name == repo:
            return entry.branch
    raise ConfigError(f"repo '{repo}' is not listed in repos.txt")
