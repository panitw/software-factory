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
# The same in an Epic's folder, archived or not (v2.18): intents/<EPIC>/<ID>/ and intents/_archive/<EPIC>/<ID>/.
GITIGNORE_EPIC_ATTACHMENTS = ".software-factory/intents/*/*/attachments/"
GITIGNORE_ARCHIVED_EPIC_ATTACHMENTS = ".software-factory/intents/_archive/*/*/attachments/"
GITIGNORE_ATTACHMENT_LINES = [GITIGNORE_ATTACHMENTS, GITIGNORE_ARCHIVED_ATTACHMENTS, GITIGNORE_EPIC_ATTACHMENTS,
                              GITIGNORE_ARCHIVED_EPIC_ATTACHMENTS]
# Proof files (v2.24, ADR-0026) stay out of git the same way; proofs.json, beside the folder, is committed.
GITIGNORE_PROOF_LINES = [ln.replace("/attachments/", "/proofs/") for ln in GITIGNORE_ATTACHMENT_LINES]
GITIGNORE_LINES = [*GITIGNORE_REQUIRED, GITIGNORE_OFFICE, *GITIGNORE_ATTACHMENT_LINES, *GITIGNORE_PROOF_LINES]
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


def init(root: Path) -> tuple[list[str], list[str]]:
    """Add the factory's files to a workspace. Never overwrites anything. Returns the files it created, and those it
    added lines to or migrated (v2.22: a .gitignore that was there is updated, not created)."""
    created: list[str] = []
    updated: list[str] = []
    target = root / cfgmod.FACTORY_DIR / cfgmod.CONFIG_NAME
    if not target.exists():
        name = root.name.removesuffix("-workspace") or root.name
        text = (TEMPLATES / "factory.toml").read_text(encoding="utf-8").replace("{{name}}", name)
        write_text(target, text)
        created.append(str(target.relative_to(root)))
    gitignore = root / ".gitignore"
    had = gitignore.exists()
    existing = gitignore.read_text(encoding="utf-8") if had else ""
    migrated = _drop_old_gitignore_lines(existing)
    if migrated != existing:
        write_text(gitignore, migrated)
        updated.append(".gitignore (Intent Trails are now committed)")
        existing = migrated
    missing = [ln for ln in GITIGNORE_LINES if ln not in existing.splitlines()]
    if missing:
        block = ("" if not existing or existing.endswith("\n") else "\n")
        block += f"\n{GITIGNORE_COMMENT}\n" + "\n".join(missing) + "\n"
        write_text(gitignore, existing + block)
        what = "factory block" if not had or GITIGNORE_COMMENT not in existing else \
            f"{len(missing)} line{'s' if len(missing) != 1 else ''} added"
        (updated if had else created).append(f".gitignore ({what})")
    return created, updated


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


APP_BLOCK_RE = re.compile(r"^[ \t]*\[\[apps\]\][ \t]*(?:#.*)?$", re.M)
TABLE_RE = re.compile(r"^[ \t]*\[\[?[A-Za-z_]", re.M)  # a table header, not a line of a nested array


def set_app_value(root: Path, app: str, key: str, value: str) -> None:
    """Set `key = "value"` in the [[apps]] table of `app` in factory.toml, keeping the rest of the file as it is
    (v2.16: add-app --space and sds page root on an App that is already configured)."""
    path = root / cfgmod.FACTORY_DIR / cfgmod.CONFIG_NAME
    text = path.read_text(encoding="utf-8")
    for m in APP_BLOCK_RE.finditer(text):
        nxt = TABLE_RE.search(text, m.end())
        end = nxt.start() if nxt else len(text)
        block = text[m.end():end]
        if not re.search(rf'^\s*name\s*=\s*["\']{re.escape(app)}["\']', block, re.M):
            continue
        line = f'{key} = "{value}"'
        existing = re.compile(rf"^[ \t]*{re.escape(key)}[ \t]*=.*$", re.M)
        if existing.search(block):
            block = existing.sub(lambda m: m.group(0)[:len(m.group(0)) - len(m.group(0).lstrip())] + line, block,
                                 count=1)
        else:
            name = re.search(r"^([ \t]*)name\s*=.*$", block, re.M)
            block = block[:name.end()] + "\n" + name.group(1) + line + block[name.end():]
        write_text(path, text[:m.end()] + block + text[end:])
        return
    raise FactoryError(f"App {app} has no [[apps]] table in {cfgmod.CONFIG_NAME}")


# v2.21: the files add-app proposes as a repo's api_spec, those whose start says they are OpenAPI or Swagger.
SPEC_GLOBS = ("*.yaml", "*.yml", "*.json")
OPENAPI_RE = re.compile(r'^(?:openapi|swagger)[ \t]*:|^[ \t]*\{?[ \t]*"(?:openapi|swagger)"[ \t]*:', re.M)
SPEC_HEAD_BYTES = 64 * 1024


def openapi_files(path: Path, ref: str | None = None) -> list[str]:
    """The YAML and JSON files of a repo that are OpenAPI or Swagger specs (v2.21), as committed at `ref`: the
    Base Branch, which is what 4.6 reads, not whatever branch the clone has checked out. Without `ref`, or when it
    isn't there, the tracked files of the working tree."""
    if not gitutil.is_repo(path):
        return []
    commit = next((r for r in ([f"origin/{ref}", ref] if ref else [])
                   if gitutil.ok(path, "rev-parse", "--verify", "--quiet", f"{r}^{{commit}}")), None)
    if commit:
        listed = gitutil.git(path, "ls-tree", "-r", "-z", "--name-only", commit, check=False).split("\0")
    else:
        listed = gitutil.git(path, "ls-files", "-z", "--", *SPEC_GLOBS, check=False).split("\0")
    out = []
    for rel in listed:
        if not rel.endswith(tuple(g[1:] for g in SPEC_GLOBS)):
            continue
        if commit:
            head = gitutil.git(path, "cat-file", "blob", f"{commit}:{rel}", check=False)[:SPEC_HEAD_BYTES]
        else:
            try:
                with (path / rel).open("rb") as fh:
                    head = fh.read(SPEC_HEAD_BYTES).decode("utf-8", "replace")
            except OSError:
                continue
        if OPENAPI_RE.search(head):
            out.append(rel)
    return sorted(out)


def _base_of(cfg: cfgmod.Config, repo: str) -> str:
    """The repo's Base Branch: its branch in .gitmodules, else the workspace's."""
    try:
        return manifest_branch(cfg, repo) or cfg.get("workspace", "base_branch")
    except FactoryError:
        return cfg.get("workspace", "base_branch")


def api_spec_candidates(cfg: cfgmod.Config, app: str, extra: dict[str, str] | None = None,
                        specs: dict[str, list[str]] | None = None) -> dict[str, list[str]]:
    """Each write repo of the App that is cloned → its OpenAPI files that aren't in its api_spec (v2.21).
    `extra`: repos being added now → mode; `specs`: api_spec values being set now."""
    repos = {r: info["mode"] for r, info in cfg.repos.items() if info["app"] == app}
    repos.update(extra or {})
    out = {}
    for repo, mode in sorted(repos.items()):
        if mode != "write":
            continue
        listed = (specs or {}).get(repo, cfgmod.api_specs(cfg.repos.get(repo, {})))
        found = [f for f in openapi_files(cfg.repo_path(repo), _base_of(cfg, repo)) if f not in listed]
        if found:
            out[repo] = found
    return out


def parse_api_specs(values: list[str]) -> dict[str, list[str]]:
    """`--api-spec REPO=PATH`, given once per file, as REPO → its files in the order given."""
    out: dict[str, list[str]] = {}
    for value in values:
        repo, sep, file = value.partition("=")
        repo, file = repo.strip(), file.strip()
        if not sep or not repo or not file:
            raise FactoryError(f"--api-spec is REPO=PATH, such as pay-api=api/openapi.yaml, got {value!r}")
        out.setdefault(repo, [])
        if file not in out[repo]:
            out[repo].append(file)
    return out


def check_api_specs(cfg: cfgmod.Config, app: str, specs: dict[str, list[str]], adding: list[str]) -> None:
    """--api-spec names repos of the App (or being added to it), with valid paths."""
    for repo, files in specs.items():
        if repo not in adding and cfg.repos.get(repo, {}).get("app") != app:
            raise FactoryError(f"--api-spec names {repo}, which is not a repo of App {app}")
        problems = cfgmod.api_spec_problems(repo, {"api_spec": files})
        if problems:
            raise FactoryError("; ".join(problems))


def check_api_spec_files(cfg: cfgmod.Config, specs: dict[str, list[str]], cloned_now: list[str]) -> None:
    """Each --api-spec file is in its repo's clone."""
    missing = [f"{repo}/{f}" for repo, files in specs.items() for f in files if not (cfg.repo_path(repo) / f).is_file()]
    if missing:
        hint = (f" ({', '.join(cloned_now)} {'is' if len(cloned_now) == 1 else 'are'} cloned now: run add-app again "
                "with the right --api-spec)") if cloned_now else ""
        raise FactoryError(f"--api-spec: no such file {', '.join(missing)}{hint}")


def toml_value(files: list[str]) -> str:
    return json.dumps(files[0]) if len(files) == 1 else "[" + ", ".join(json.dumps(f) for f in files) + "]"


def _repo_block(root: Path, repo: str) -> tuple[Path, str, int, int]:
    """factory.toml's path and text, and where the body of its [repos.<repo>] table starts and ends."""
    path = root / cfgmod.FACTORY_DIR / cfgmod.CONFIG_NAME
    text = path.read_text(encoding="utf-8")
    header = re.compile(rf"^[ \t]*\[repos\.(?:{re.escape(repo)}|\"{re.escape(repo)}\")\][ \t]*(?:#.*)?$", re.M)
    m = header.search(text)
    if not m:
        raise FactoryError(f"repo {repo} has no [repos.{repo}] table in {cfgmod.CONFIG_NAME}")
    nxt = TABLE_RE.search(text, m.end())
    return path, text, m.end(), nxt.start() if nxt else len(text)


def _after_mode(block: str) -> int:
    """Where a new key goes in a repo's table: after its mode line, else its app line, else first."""
    mode = re.search(r"^[ \t]*mode\s*=.*$", block, re.M) or re.search(r"^[ \t]*app\s*=.*$", block, re.M)
    return mode.end() if mode else 0


def set_repo_value(root: Path, repo: str, key: str, value: str) -> None:
    """Set `key = value` (TOML, one line) in the [repos.<repo>] table of factory.toml, keeping the rest of the file
    as it is (v2.21: add-app --api-spec on a repo already configured)."""
    path, text, start, end = _repo_block(root, repo)
    block = text[start:end]
    line = f"{key} = {value}"
    existing = re.compile(rf"^[ \t]*{re.escape(key)}[ \t]*=[ \t]*(?P<rest>.*)$", re.M).search(block)
    if existing:
        stop = existing.end()
        if existing.group("rest").startswith("[") and "]" not in existing.group("rest"):  # an array over lines
            close = block.find("]", stop)
            stop = block.find("\n", close) if close != -1 and block.find("\n", close) != -1 else len(block)
        block = block[:existing.start()] + line + block[stop:]
    else:
        at = _after_mode(block)
        block = block[:at] + "\n" + line + block[at:] if at else "\n" + line + block
    write_text(path, text[:start] + block + text[end:])


GATE_KIND_RE = re.compile(r"^[a-z][a-z0-9-]*$")


def parse_gates(values: list[list[str]]) -> dict[str, list[dict[str, Any]]]:
    """`--gate REPO KIND ARGV` (v2.22), given once per gate: ARGV is the DEV's command as a JSON array of strings."""
    out: dict[str, list[dict[str, Any]]] = {}
    for repo, kind, argv in values:
        repo, kind = repo.strip(), kind.strip()
        try:
            run = json.loads(argv)
        except json.JSONDecodeError:
            run = None
        if not (isinstance(run, list) and run and all(isinstance(a, str) and a for a in run)):
            raise FactoryError(f"--gate {repo} {kind}: the command is a JSON array of strings (argv, no shell), such "
                               f"as '[\"make\", \"test\"]', got {argv!r}")
        if not repo or not GATE_KIND_RE.match(kind):
            raise FactoryError(f"--gate is REPO KIND ARGV, with a kind such as test, lint or {cfgmod.API_SPEC_GATE}, "
                               f"got {repo!r} {kind!r}")
        gate = {"kind": kind, "run": run}
        if gate not in out.setdefault(repo, []):
            out[repo].append(gate)
    return out


def check_gates(cfg: cfgmod.Config, app: str, gates: dict[str, list[dict[str, Any]]], adding: list[str]) -> None:
    for repo in gates:
        if repo not in adding and cfg.repos.get(repo, {}).get("app") != app:
            raise FactoryError(f"--gate names {repo}, which is not a repo of App {app}")


def add_repo_gates(root: Path, repo: str, gates: list[dict[str, Any]], have: list[dict[str, Any]]) -> list[dict]:
    """Add each gate the repo lacks to its `gates` array in factory.toml, as given, keeping the rest of the file as
    it is (v2.22). A gate it has already, the same kind and command, is left. Returns the gates added."""
    new = [g for g in gates if {"kind": g["kind"], "run": g["run"]} not in
           [{"kind": h.get("kind"), "run": h.get("run")} for h in have]]
    if not new:
        return []
    path, text, start, end = _repo_block(root, repo)
    block = text[start:end]
    lines = "".join(f'  {{ kind = "{g["kind"]}", run = [{", ".join(json.dumps(a) for a in g["run"])}] }},\n'
                    for g in new)
    head = re.compile(r"^[ \t]*gates[ \t]*=[ \t]*\[(?P<rest>.*)$", re.M).search(block)
    if not head:
        at = _after_mode(block)
        block = block[:at] + "\ngates = [\n" + lines + "]" + block[at:]
    else:
        rest = re.sub(r"#.*$", "", head.group("rest")).strip()
        if "]" in rest:  # an array on one line: give it a line per gate
            inner = rest[:rest.rindex("]")].strip().rstrip(",")
            block = (block[:head.start()] + "gates = [\n" + (f"  {inner},\n" if inner else "") + lines + "]"
                     + block[head.end():])
        else:
            close = re.compile(r"^[ \t]*\][ \t]*(?:#.*)?$", re.M).search(block, head.end())
            if not close:
                raise FactoryError(f"cannot find the end of [repos.{repo}] gates in {cfgmod.CONFIG_NAME}")
            block = block[:close.start()] + lines + block[close.start():]
    write_text(path, text[:start] + block + text[end:])
    return new


def check_space(cfg: cfgmod.Config, app: str, space: str, root: str = "") -> None:
    """Refuse a space key that isn't one, that another App has, or that a root link contradicts (v2.16)."""
    if not cfgmod.SPACE_RE.match(space):
        raise FactoryError(f"--space must be a Confluence space key, such as PAY, got {space!r}")
    other = next((a["name"] for a in cfg.apps if a["name"] != app
                  and a.get("confluence_space", "").casefold() == space.casefold()), "")
    if other:
        raise FactoryError(f"space {space} already holds the SDS of App {other}: each App has a space of its own "
                           "(ADR-0019)")
    linked = cfgmod.link_space(root) if root else ""
    if linked and linked.casefold() != space.casefold():
        raise FactoryError(f"--root links to a page in space {linked}, not in {space}")


def set_app(cfg: cfgmod.Config, app: str, space: str, root: str, specs: dict[str, list[str]] | None = None,
            gates: dict[str, list[dict[str, Any]]] | None = None) -> dict:
    """Give an App already configured its space, root page, its repos' api_spec and/or gates, adding no repos
    (v2.16, v2.21, v2.22)."""
    specs, gates = specs or {}, gates or {}
    page_id = cfgmod.page_id(root) if root else ""
    if root and not page_id:
        raise FactoryError(f"--root must be a Confluence page link or ID: the root of the App's SDS, got {root!r}")
    if space:
        check_space(cfg, app, space, root)
    check_api_specs(cfg, app, specs, [])
    check_gates(cfg, app, gates, [])
    check_api_spec_files(cfg, specs, [])
    if space:
        set_app_value(cfg.root, app, "confluence_space", space)
    if page_id:
        set_app_value(cfg.root, app, "confluence_root", page_id)
    for repo, files in specs.items():
        set_repo_value(cfg.root, repo, "api_spec", toml_value(files))
    added = {r: add_repo_gates(cfg.root, r, g, cfg.repos[r].get("gates", [])) for r, g in gates.items()}
    current = next(a for a in cfg.apps if a["name"] == app)
    return {"app": app, "prefix": current["prefix"], "repos": [], "write": [], "submodules_added": [],
            "config_repos_added": [], "not_on_base_branch": {}, "base_branch": cfg.get("workspace", "base_branch"),
            "space": space or current.get("confluence_space", ""), "api_spec": specs,
            "gates": {r: g for r, g in added.items() if g},
            "api_spec_candidates": api_spec_candidates(cfg, app, specs=specs),
            "next": _gate_next(cfg.root, app) + "run 'factoryctl config check', then commit factory.toml"}


def _gate_next(root: Path, app: str) -> str:
    """The start of the `next` step: the gates each write repo of the App still lacks, as factory.toml now reads
    (v2.22: add them with --gate, the DEV's own commands)."""
    try:
        cfg = cfgmod.load(root, setup=True)
    except (cfgmod.ConfigError, FactoryError):
        return ""
    try:
        rules = cfg.gate_rules()
    except (cfgmod.ConfigError, FactoryError):  # it refuses the very gaps this names, once it has read the rules
        rules = cfg._rules
    if rules is None:
        return ""
    lacking = {r: cfgmod.missing_gate_kinds(info, rules) for r, info in cfg.repos.items()
               if info.get("app") == app and info["mode"] == "write"}
    lacking = {r: kinds for r, kinds in lacking.items() if kinds}
    if not lacking:
        return ""
    return ("ask the DEV for each command, and add it with --gate REPO KIND '<argv as JSON>': "
            + "; ".join(f"{r} needs {', '.join(k)}" for r, k in sorted(lacking.items())) + "; then ")


def add_app(cfg: cfgmod.Config, app: str, prefix: str | None, repos: list[str] | None, write: list[str],
            root: str = "", space: str = "", api_spec: list[str] | None = None,
            gate: list[list[str]] | None = None) -> dict:
    specs = parse_api_specs(api_spec or [])
    given = parse_gates(gate or [])
    if repos is None and (space or root or specs or given) and any(a["name"] == app for a in cfg.apps):
        return set_app(cfg, app, space, root, specs, given)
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
        raise FactoryError(f"--root must be a Confluence page link or ID: the root of the App's SDS, "
                           f"got {root!r}")
    if space:
        check_space(cfg, app, space, root)
    check_api_specs(cfg, app, specs, chosen)
    check_gates(cfg, app, given, chosen)
    exists = any(a["name"] == app for a in cfg.apps)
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
    added_repos = [r for r in chosen if r not in cfg.repos]
    check_api_spec_files(cfg, specs, added)  # the files must be in the repos, now that they are cloned

    blocks = []
    if not exists:
        page = f'"{page_id}"' if page_id else '""   # the root page of its SDS: required for Confluence'
        key = f'"{space}"' if space else '""   # v2.16: the Confluence space of its SDS, one per App'
        blocks.append(f'[[apps]]\nname = "{app}"\nprefix = "{prefix}"\nconfluence_space = {key}\n'
                      f'confluence_root = {page}\n')
    for r in added_repos:
        mode = "write" if r in write else "read"
        spec_line = f"\napi_spec = {toml_value(specs[r])}" if r in specs else ""
        spec_gate = (f'\n  # {{ kind = "api-spec", run = [...] }},   # the repo\'s own validator for '
                     f'{", ".join(specs[r])}') if r in specs else ""
        gates = (
            '\ngates = [\n  # { kind = "test", run = ["make", "test"] },\n  # { kind = "lint", run = ["make", "lint"] },'
            f'{spec_gate}\n]'
            if mode == "write"
            else ""
        )
        blocks.append(f'[repos.{r}]\napp = "{app}"\nmode = "{mode}"{spec_line}{gates}\n')
    if blocks:
        path = cfg.root / cfgmod.FACTORY_DIR / cfgmod.CONFIG_NAME
        text = path.read_text(encoding="utf-8")
        write_text(path, text.rstrip("\n") + "\n\n" + "\n".join(blocks))
    if exists:  # v2.16: an App already configured is given its space or root page in place
        if space:
            set_app_value(cfg.root, app, "confluence_space", space)
        if page_id:
            set_app_value(cfg.root, app, "confluence_root", page_id)
    for repo, files in specs.items():  # v2.21: a repo configured before is given its api_spec in place
        if repo not in added_repos:
            set_repo_value(cfg.root, repo, "api_spec", toml_value(files))
    gates_added = {r: add_repo_gates(cfg.root, r, g, (cfg.repos.get(r) or {}).get("gates", []))
                   for r, g in given.items()}  # v2.22
    current = next((a for a in cfg.apps if a["name"] == app), {})
    has_space = space or current.get("confluence_space", "")
    has_root = page_id or current.get("confluence_root", "")

    base = cfg.get("workspace", "base_branch")
    off_base = {r: candidates[r]["branch"] for r in added if not candidates[r]["on_base"]}
    return {"app": app, "prefix": prefix, "repos": chosen, "write": write, "submodules_added": added,
            "config_repos_added": added_repos, "not_on_base_branch": off_base, "base_branch": base,
            "space": has_space, "api_spec": specs, "gates": {r: g for r, g in gates_added.items() if g},
            "api_spec_candidates": api_spec_candidates(cfg, app, {r: "write" if r in write else "read"
                                                                  for r in added_repos}, specs),
            "next": _gate_next(cfg.root, app) + ("" if has_space else "fill in confluence_space, ")
                    + ("" if has_root else "fill in confluence_root, ")
                    + "run 'factoryctl config check', then commit .gitmodules, the new repos and factory.toml"}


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
    result: dict[str, Any] = {"cloned": [], "switched": [], "updated": [], "skipped": {}, "current": []}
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
        if status == "ok" and entry.name not in result["updated"] + result["cloned"]:
            result["current"].append(entry.name)  # v2.22: said too, so the report names every repo
    return result


def manifest_branch(cfg: cfgmod.Config, repo: str) -> str:
    for entry in read_manifest(cfg.root):
        if entry.name == repo:
            return entry.branch
    raise ConfigError(f"repo '{repo}' is not a submodule of the workspace (see {GITMODULES})")
