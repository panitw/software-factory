"""Intent Branches in the Factory Workspace (ADR-0012): each Intent's Trail lives on its own branch, named like its
branches in the App repos, started from the workspace's Base Branch and merged back when the Intent is done."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import gitutil, paths
from .util import FactoryError

if TYPE_CHECKING:
    from .config import Config

INTENTS = ".software-factory/intents"
LEDGERS = ".software-factory/sds"
# Where the ledgers were before v2.16 (ADR-0019); a branch from then may still change them there.
LEDGER_PATHS = (LEDGERS, ".software-factory/technical-record")
# v2.16: the branches `publish review` and `publish release` record a Service Request's review or release on.
# v2.16: a Service Request's review or release; v2.19: the pages of a parent's held Child Intents (ADR-0022)
SDS_BRANCH_RE = re.compile(r"^chore/sds-(?P<sr>[A-Za-z0-9.-]+?)-(?:review|release-(?P<chn>[A-Z]{2,10}-?\d+)|publish)$")


def _run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def active(cfg: "Config") -> bool:
    """Intent Branches apply wherever the workspace is a git repo."""
    return gitutil.is_repo(cfg.root)


def base(cfg: "Config") -> str:
    """The workspace's own Base Branch: [workspace] base_branch, else origin's default branch, else the branch the
    workspace was on before any Intent Branch (main or master)."""
    configured = cfg.get("workspace", "base_branch")
    if configured:
        return configured
    head = _run(cfg.root, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    if head.returncode == 0 and head.stdout.strip():
        return head.stdout.strip().removeprefix("origin/")
    for name in ("main", "master", "develop"):
        if gitutil.branch_exists(cfg.root, name):
            return name
    return gitutil.current_branch(cfg.root)


def start_point(cfg: "Config", fetch: bool = True) -> str:
    """Where a new Intent Branch starts, and what a finished one must contain: origin/<base> (fetched first) when
    the workspace has an origin with that branch, else the local Base Branch."""
    name = base(cfg)
    if gitutil.has_origin(cfg.root):
        if fetch:
            _run(cfg.root, "fetch", "--quiet", "origin", name)
        if gitutil.ok(cfg.root, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{name}"):
            return f"origin/{name}"
    if not gitutil.branch_exists(cfg.root, name):
        raise FactoryError(f"the workspace has no Base Branch '{name}', locally or on origin: set [workspace] "
                           "base_branch in factory.toml")
    return name


def name_for(cfg: "Config", state: dict[str, Any]) -> str:
    """The Intent Branch's name: the same as its App branches (branch_pattern, -r<n> after Reopen n)."""
    n = len(state.get("reopens", []))
    return cfg.branch_name(state["id"], state["title"]) + (f"-r{n}" if n else "")


def pattern(cfg: "Config", iid: str | None = None) -> re.Pattern[str]:
    """Branch names branch_pattern makes, for one Intent ID or any."""
    # any key: a Jira-style one (PAY-12, PAY-12.1) first, as the slug may start with digits too
    key = re.escape(iid) if iid else r"[A-Za-z][A-Za-z0-9_]*-[0-9]+(?:\.[0-9]{1,3})*|[A-Za-z0-9][A-Za-z0-9_-]*?(?:\.[0-9]{1,3})*"
    parts = re.split(r"(\{key\}|\{slug\})", cfg.get("workspace", "branch_pattern"))
    body = "".join(f"(?P<key>{key})" if p == "{key}" else r"[a-z0-9-]*?" if p == "{slug}" else re.escape(p)
                   for p in parts)
    return re.compile(f"^{body}(?:-r(?P<reopen>\\d+))?$")


def _refs(cfg: "Config") -> list[tuple[str, str]]:
    """(name, where) of every local branch and origin branch, as of the last fetch."""
    out = _run(cfg.root, "for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes/origin")
    refs = []
    for ref in out.stdout.split():
        if ref.startswith("refs/heads/"):
            refs.append((ref.removeprefix("refs/heads/"), "local"))
        elif ref != "refs/remotes/origin/HEAD":
            refs.append((ref.removeprefix("refs/remotes/origin/"), "origin"))
    return refs


def branches_for(cfg: "Config", iid: str) -> list[str]:
    """The Intent Branches of one Intent that exist locally or on origin, the latest cycle first."""
    pat = pattern(cfg, iid)
    names = {name for name, _ in _refs(cfg) if pat.match(name)}
    if gitutil.has_origin(cfg.root):  # a teammate's branch pushed since the last fetch
        listed = _run(cfg.root, "ls-remote", "--heads", "origin")
        if listed.returncode == 0:
            names |= {line.split("refs/heads/", 1)[1] for line in listed.stdout.splitlines()
                      if "refs/heads/" in line and pat.match(line.split("refs/heads/", 1)[1])}
    return sorted(names, key=lambda n: -int(pat.match(n).group("reopen") or 0))


def worktrees(cfg: "Config") -> dict[str, Path]:
    """Branch → the worktree it is checked out in, for every worktree of the workspace repo."""
    out: dict[str, Path] = {}
    path: Path | None = None
    for line in _run(cfg.root, "worktree", "list", "--porcelain").stdout.splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree ")).resolve()
        elif line.startswith("branch refs/heads/") and path is not None:
            out[line.removeprefix("branch refs/heads/")] = path
    return out


def current(cfg: "Config") -> str:
    return gitutil.current_branch(cfg.root)


def dirty_trails(cfg: "Config") -> list[str]:
    """Uncommitted changes to any Intent Trail, which switching branches would carry along."""
    out = _run(cfg.root, "status", "--porcelain", "--", INTENTS).stdout
    return [line[3:] for line in out.splitlines() if line.strip()]


def check_clean(cfg: "Config", action: str) -> None:
    dirty = dirty_trails(cfg)
    if dirty:
        raise FactoryError(f"cannot {action}: uncommitted changes to Intent Trails ({', '.join(dirty[:5])}"
                           f"{' …' if len(dirty) > 5 else ''}); move the Intent they belong to on, or commit them")


def switch(cfg: "Config", name: str, start: str | None = None) -> None:
    """Switch the workspace to `name`, creating it from `start` when given."""
    args = ["switch", "--quiet", "--no-track", "-c", name, start] if start else ["switch", "--quiet", name]
    done = _run(cfg.root, *args)
    if done.returncode != 0:
        raise FactoryError(f"cannot switch the workspace to {name}: {done.stderr.strip()[:300]}")


def on_start_point(cfg: "Config", start: str, path: str) -> bool:
    return _run(cfg.root, "cat-file", "-e", f"{start}:{path}").returncode == 0


def contains(repo: Path, ref: str) -> bool:
    return _run(repo, "merge-base", "--is-ancestor", ref, "HEAD").returncode == 0


def unpushed_note(cfg: "Config") -> str:
    """A warning when the workspace is on an Intent Branch that origin doesn't have: teammates can't see it is
    taken, and nobody can take it over."""
    if not active(cfg) or not gitutil.has_origin(cfg.root):
        return ""
    here = current(cfg)
    if not pattern(cfg).match(here) or here == base(cfg):
        return ""
    if gitutil.ok(cfg.root, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{here}"):
        return ""
    return (f"\n! the Intent Branch {here} is not on origin: push it ('git push -u origin {here}') so teammates see "
            "the Intent is taken and can take it over")


def require(cfg: "Config", state: dict[str, Any]) -> None:
    """Refuse to record anything for an Intent unless the workspace is on its Intent Branch."""
    if not active(cfg):
        return
    want = state.get("workspace_branch")
    iid = state["id"]
    if not want:
        if state["state"] == "published":
            return
        raise FactoryError(f"{iid} was started before Intent Branches (v2.4): give it its branch with "
                           f"'factoryctl intent checkout {iid}', then run this again")
    here = current(cfg)
    if here != want:
        raise FactoryError(f"{iid}: the workspace is on '{here}', not on {iid}'s Intent Branch '{want}': run "
                           f"'factoryctl intent checkout {iid}' first")


def in_progress(cfg: "Config") -> list[dict[str, Any]]:
    """Intent Branches, local or on origin, not merged into the Base Branch and not the one checked out here: work
    someone has under way. Only their names are read, never their files."""
    if not active(cfg):
        return []
    try:
        start = start_point(cfg, fetch=False)
    except FactoryError:
        return []
    pat = pattern(cfg)
    here = current(cfg)
    trees = worktrees(cfg)
    seen: dict[str, dict[str, Any]] = {}
    for name, where in _refs(cfg):
        m = pat.match(name)
        if not m or name == here or name == base(cfg):
            continue
        ref = name if where == "local" else f"origin/{name}"
        if merged(cfg, ref, m.group("key"), start):
            continue
        entry = seen.setdefault(name, {"id": m.group("key"), "branch": name, "where": []})
        entry["where"].append(where)
        if name in trees and trees[name] != cfg.root.resolve():
            entry["worktree"] = str(trees[name])
    return sorted(seen.values(), key=lambda e: e["branch"])


def unmerged_publishes(cfg: "Config", start: str, iid: str = "") -> list[str]:
    """Other Intents' branches whose Publish changed an SDS ledger that the Base Branch doesn't have yet:
    publishing now would build on a ledger without their change. `iid`'s own branches (an earlier cycle) don't
    count."""
    out = []
    here = current(cfg)
    pat = pattern(cfg)
    for name, where in _refs(cfg):
        ref = name if where == "local" else f"origin/{name}"
        chore = SDS_BRANCH_RE.match(name)
        if chore and name != here:  # v2.16: a review or release not merged yet
            if _run(cfg.root, "diff", "--quiet", f"{start}...{ref}", "--", *LEDGER_PATHS).returncode == 1 \
                    and not _recorded(cfg, ref, start):
                out.append(name)
            continue
        m = pat.match(name)
        if not m or name == here or name == base(cfg) or m.group("key") == iid:
            continue
        if _run(cfg.root, "diff", "--quiet", f"{start}...{ref}", "--", *LEDGER_PATHS).returncode == 1 \
                and not merged(cfg, ref, m.group("key"), start):
            out.append(name)
    return sorted(set(out))


def _recorded(cfg: "Config", ref: str, start: str) -> bool:
    """Whether every review and release a chore/sds branch records, and every page it records (v2.19), is in the
    Base Branch's ledgers already: the branch merged, by squash too."""
    import json
    listed = _run(cfg.root, "ls-tree", "--name-only", ref, f"{LEDGERS}/")
    for path in [p for p in listed.stdout.split() if p.endswith(".json")]:
        mine = _run(cfg.root, "show", f"{ref}:{path}")
        theirs = _run(cfg.root, "show", f"{start}:{path}")
        if mine.returncode != 0:
            continue
        if theirs.returncode != 0:
            return False
        pages = json.loads(theirs.stdout).get("pages", {}).get("confluence", {})
        if any(pages.get(key, {}).get("id") != entry.get("id")
               for key, entry in json.loads(mine.stdout).get("pages", {}).get("confluence", {}).items()):
            return False
        a = json.loads(mine.stdout).get("current", {}).get("service_requests", {})
        b = json.loads(theirs.stdout).get("current", {}).get("service_requests", {})
        for srid, entry in a.items():
            other = b.get(srid, {})
            if entry.get("review") and entry["review"] != other.get("review"):
                return False
            if any(r not in other.get("releases", []) for r in entry.get("releases", [])):
                return False
    return True


def reopened_elsewhere(cfg: "Config", state: dict[str, Any]) -> str:
    """The branch of a later cycle of this Intent, local or as of the last fetch, not merged into the Base Branch:
    the Intent has been reopened there. Only branch names are read."""
    if not active(cfg):
        return ""
    pat = pattern(cfg, state["id"])
    n = len(state.get("reopens", []))
    try:
        start = start_point(cfg, fetch=False)
    except FactoryError:
        return ""
    for name, where in _refs(cfg):
        m = pat.match(name)
        if m and int(m.group("reopen") or 0) > n and name != current(cfg):
            ref = name if where == "local" else f"origin/{name}"
            if not merged(cfg, ref, state["id"], start):
                return name
    return ""


def merged(cfg: "Config", ref: str, iid: str, start: str) -> bool:
    """Whether an Intent Branch is in the Base Branch: merged, or squashed in (the Intent is published there, in
    the same cycle as on the branch)."""
    if _run(cfg.root, "merge-base", "--is-ancestor", ref, start).returncode == 0:
        return True
    there, mine = state_at(cfg, start, iid), state_at(cfg, ref, iid)
    return bool(there and mine and there["state"] in ("published", "broken-down") and there["state"] == mine["state"]
                and len(there.get("reopens", [])) == len(mine.get("reopens", [])))


def ready_to_merge(cfg: "Config", state: dict[str, Any], action: str) -> str:
    """Refuse `action` unless the Intent Branch contains the latest Base Branch, and no other Intent Branch has a
    SDS ledger change (or a chore/sds-… branch of a review or release, v2.16) the Base Branch lacks. Returns the start point."""
    require(cfg, state)
    iid = state["id"]
    start = start_point(cfg)
    if not contains(cfg.root, start):
        raise FactoryError(
            f"{iid}: cannot {action}: the Intent Branch '{current(cfg)}' doesn't contain {start}. Rebase it first "
            f"('git rebase {start}' in the workspace). Where an SDS ledger "
            f"({LEDGERS}/) conflicts, keep {start}'s copy ('git checkout --ours <file>' during the rebase): "
            f"'factoryctl publish plan {iid}' rebuilds it from the Trails")
    others = unmerged_publishes(cfg, start, iid)
    if others:
        raise FactoryError(
            f"{iid}: cannot {action}: other branches changed an SDS ledger and aren't merged "
            f"into {start} yet: {', '.join(others)}. Publish runs one Intent at a time, and waits for a review or "
            "release (chore/sds-…) to merge: once they merge, rebase and run this again")
    return start


def state_at(cfg: "Config", ref: str, iid: str) -> dict[str, Any] | None:
    """The Intent's state.json in commit `ref`, wherever its trail is there (v2.7, v2.18), or None."""
    import json
    folder = trails_at(cfg, ref).get(iid)
    shown = _run(cfg.root, "show", f"{ref}:{folder}/state.json") if folder else None
    return json.loads(shown.stdout) if shown is not None and shown.returncode == 0 else None


def trails_at(cfg: "Config", ref: str) -> dict[str, str]:
    """Every trail folder in commit `ref`, as a git path, by ID, in every layout (v2.18)."""
    listed = _run(cfg.root, "ls-tree", "-r", "--name-only", ref, "--", paths.INTENTS)
    return paths.trails_in_tree(listed.stdout.splitlines()) if listed.returncode == 0 else {}


def checkout(cfg: "Config", iid: str, worktree: str | None = None) -> dict[str, Any]:
    """Put the workspace (or a new worktree of it) on the Intent's branch, and each repo it has built in on that
    repo's Intent branch: the way to take over an unfinished Intent (Handover), and to give an Intent started before
    v2.4, or a Child Intent whose parent has merged, its branch."""
    from . import config as cfgmod
    from . import workspace
    from .trail import Trail

    if not active(cfg):
        raise FactoryError("the Factory Workspace is not a git repo")
    root = cfg.root
    target = Path(worktree).expanduser().resolve() if worktree else None
    if target is not None and target.exists() and any(target.iterdir()):
        raise FactoryError(f"{target} already exists and isn't empty: give a new folder for the worktree")
    found = branches_for(cfg, iid)
    created = ""
    if found:
        name = found[0]
        trees = worktrees(cfg)
        if name in trees and trees[name] != (target or root.resolve()):
            raise FactoryError(f"{iid}'s Intent Branch '{name}' is open in the worktree {trees[name]}: work there, "
                               "or switch that worktree to another branch first")
        if not gitutil.branch_exists(root, name):
            _run(root, "fetch", "--quiet", "origin", f"{name}:refs/remotes/origin/{name}")
        if target is None:
            if current(cfg) != name:
                check_clean(cfg, f"switch to {iid}'s Intent Branch")
                switch(cfg, name)
        else:
            args = ["worktree", "add", "--quiet", str(target), name] if gitutil.branch_exists(root, name) else \
                ["worktree", "add", "--quiet", "--track", "-b", name, str(target), f"origin/{name}"]
            done = _run(root, *args)
            if done.returncode != 0:
                raise FactoryError(f"cannot create the worktree: {done.stderr.strip()[:300]}")
    else:
        start = start_point(cfg)
        if current(cfg) == base(cfg) and contains(root, start):
            start = "HEAD"  # the local Base Branch may hold trail commits not pushed yet: keep them
        state = state_at(cfg, start, iid)
        if state is None:
            here = Trail(cfg, iid).load() if Trail(cfg, iid).exists() else None
            if here and here.get("parent"):
                raise FactoryError(f"{iid} starts once {here['parent']}'s breakdown is on the Base Branch: merge "
                                   f"{here['parent']}'s Intent Branch into {start} first (factoryctl pr workspace "
                                   f"{here['parent']})")
            raise FactoryError(f"no Intent {iid} on {start} and no Intent Branch for it: start it with 'factoryctl "
                               f"intent new {iid}'" + (f" (it is on this branch only: merge it into {start} first)"
                                                       if here else ""))
        if state["state"] == "published":
            raise FactoryError(f"{iid} is published: there is nothing to continue (to correct it, reopen it)")
        name = name_for(cfg, state)
        created = name
        if target is None:
            check_clean(cfg, f"give {iid} its Intent Branch")
            switch(cfg, name, start)
        else:
            done = _run(root, "worktree", "add", "--quiet", "--no-track", "-b", name, str(target), start)
            if done.returncode != 0:
                raise FactoryError(f"cannot create the worktree: {done.stderr.strip()[:300]}")
    here_cfg = cfgmod.load(target) if target is not None else cfg
    trail = Trail(here_cfg, iid)
    state = trail.load()
    if created:
        state["workspace_branch"] = name
        trail.save(state)
        from . import commits
        commits.commit_trails(here_cfg, [iid], f"{iid}: Intent Branch {name}")
    result: dict[str, Any] = {"branch": name, "root": str(here_cfg.root), "created": bool(created), "repos": {}}
    if created:  # an Intent started before v2.4 (or a Child Intent): what the DEV may have tidied (v2.5)
        result["migration"] = migration(here_cfg, iid, state)
    if target is not None:
        result["submodules"] = workspace.checkout(here_cfg)
    for repo, info in (state.get("repos") or {}).items():
        result["repos"][repo] = _repo_checkout(here_cfg.repo_path(repo), info["branch"])
    return result


def migration(cfg: "Config", iid: str, state: dict[str, Any]) -> dict[str, Any]:
    """What an Intent started before v2.4 may need tidying, for the DEV to decide (v2.5): copies of a trail file in
    the workspace's language beside the file itself (questions.th.md beside questions.md), and the files people still
    read, which the stage can bring into the current format. Only this Intent is looked at."""
    from . import escalations

    folder = paths.trail_dir(cfg, iid)
    lang = cfg.get("workspace", "language")
    copies = [{"copy": p.name, "of": p.name[:-len(f".{lang}.md")] + ".md",
               "of_exists": (folder / (p.name[:-len(f".{lang}.md")] + ".md")).exists()}
              for p in sorted(folder.glob(f"*.{lang}.md"))]
    read = []
    s = state["state"]
    if s in ("gathered", "needs-enrichment") and (folder / "questions.md").exists():
        read.append("questions.md: the open questions")
    current = escalations.open_round(folder / escalations.FILE) if s == "escalated" else None
    if current is not None:
        read.append(f"{escalations.FILE}: round {current.n}, not answered yet")
    if s in ("gate-passed", "in-review") and (folder / "review.md").exists():
        read.append("review.md: the Review Pack, before the Verdict")
    return {"language": lang, "copies": copies, "people_files": read}


def commit_migration(cfg: "Config", iid: str) -> list[str]:
    """Commit the tidying of an Intent's trail at migration at once (v2.5), so it isn't left uncommitted on the
    Intent Branch. Returns the files committed."""
    from . import commits

    folder = paths.trail_dir(cfg, iid).relative_to(cfg.root).as_posix()
    changed = [line[3:].strip().strip('"').removeprefix(folder + "/")
               for line in _run(cfg.root, "status", "--porcelain", "--untracked-files=all", "--", folder).stdout.splitlines()
               if line.strip()]
    if not changed:
        raise FactoryError(f"{iid}: nothing in its trail has changed since the last commit, so there is no migration "
                           "to commit")
    commits.commit_trails(cfg, [iid], f"{iid}: tidied at migration ({', '.join(sorted(changed))})")
    return sorted(changed)


def _repo_checkout(path: Path, branch: str) -> str:
    """Put an App repo on the Intent's branch there, from origin when this clone doesn't have it yet."""
    if not gitutil.is_repo(path):
        return "not cloned: run 'factoryctl workspace checkout' first"
    if gitutil.current_branch(path) == branch:
        return f"on {branch}"
    if gitutil.has_tracked_changes(path):
        return f"left on {gitutil.current_branch(path)}: it has uncommitted changes"
    if gitutil.has_origin(path):
        _run(path, "fetch", "--quiet", "origin", branch)
    if gitutil.branch_exists(path, branch):
        done = _run(path, "switch", "--quiet", branch)
    elif gitutil.ok(path, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}"):
        done = _run(path, "switch", "--quiet", "--track", f"origin/{branch}")
    else:
        return f"no {branch} here or on origin: the previous DEV must push it"
    return f"switched to {branch}" if done.returncode == 0 else f"cannot switch: {done.stderr.strip()[:200]}"
