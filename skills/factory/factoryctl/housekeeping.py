"""Housekeeping (v2.7, ADR-0014): tidy a Factory Workspace after Publish.

- Archive: keep the newest `[housekeeping] keep_published` published groups (a top-level Intent with its Child
  Intents) at the top of intents/, and move older ones to intents/_archive/, on a branch of their own cut from the
  Base Branch in a temporary worktree, so the DEV's checkout never switches. The move merges like any workspace
  change, through a pull request.
- Intent Branches: delete the local branches the trails name, once their pull request has merged. Remote branches
  are never deleted here: they are listed, with the command to delete each.

Without `apply` nothing changes: the result says what would be done, and why the rest is skipped. Every action is
logged to .software-factory/cache/housekeeping.log, with the branch's last commit so it can be restored."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import gitutil, intentbranch, paths
from .util import FactoryError, now, today

if TYPE_CHECKING:
    from .config import Config

BRANCH_PREFIX = "chore/housekeeping-"
COMMIT_MESSAGE = "chore: housekeeping"
LOG = "housekeeping.log"
WORKTREE = "housekeeping-worktree"


def _git(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def _gh(args: list[str], cwd: Path) -> str:
    proc = subprocess.run(["gh", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise FactoryError(f"gh {' '.join(args[:2])} failed: {proc.stderr.strip()[:300]}")
    return proc.stdout.strip()


def published_at(state: dict[str, Any]) -> str:
    return next((h["at"] for h in reversed(state.get("history", [])) if h.get("to") == "published"), "")


# --- groups ----------------------------------------------------------------------------------------------------
def _root(states: dict[str, dict[str, Any]], iid: str) -> str:
    seen = set()
    while states.get(iid, {}).get("parent") and iid not in seen:
        seen.add(iid)
        iid = states[iid]["parent"]
    return iid


def groups(states: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    """Each top-level Intent with its Child Intents (at any depth), which are archived and brought back together."""
    out: dict[str, list[str]] = {}
    for iid in sorted(states):
        out.setdefault(_root(states, iid), []).append(iid)
    return out


def _states_at(cfg: "Config", ref: str) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """Every Intent's state.json in commit `ref`, and the IDs archived there."""
    states: dict[str, dict[str, Any]] = {}
    archived: set[str] = set()
    for folder, mark in ((paths.INTENTS, False), (f"{paths.INTENTS}/{paths.ARCHIVE}", True)):
        listed = _git(cfg.root, "ls-tree", "--name-only", f"{ref}:{folder}")
        for name in listed.stdout.split() if listed.returncode == 0 else []:
            if name == paths.ARCHIVE:
                continue
            shown = _git(cfg.root, "show", f"{ref}:{folder}/{name}/state.json")
            if shown.returncode == 0:
                try:
                    states[name] = json.loads(shown.stdout)
                except json.JSONDecodeError:
                    continue
                if mark:
                    archived.add(name)
    return states, archived


def unarchive_group(cfg: "Config", iid: str) -> list[str]:
    """Move the archived trails of `iid`'s group back to the top level and commit the move, before a Reopen starts
    its new cycle (v2.7). A group is never split between the two. Returns the IDs moved."""
    from .trail import Trail

    states: dict[str, dict[str, Any]] = {}
    todo = [iid]
    while todo:  # the group: up to the root, then every Child Intent below it
        cur = todo.pop()
        if cur in states or not Trail(cfg, cur, anywhere=True).exists():
            continue
        states[cur] = Trail(cfg, cur, anywhere=True).load()
        todo += [x for x in [states[cur].get("parent"), *states[cur].get("children", [])] if x]
    members = groups(states).get(_root(states, iid), [iid])
    moved = [m for m in members if paths.is_archived(cfg, m)]
    if not moved:
        return []
    top, archive = paths.intents_dir(cfg), paths.archive_dir(cfg)
    rels = []
    for m in moved:
        if gitutil.is_repo(cfg.root):
            done = _git(cfg.root, "mv", str(archive / m), str(top / m))
            if done.returncode != 0:
                raise FactoryError(f"cannot move {m} back from the archive: {done.stderr.strip()[:300]}")
        else:
            shutil.move(str(archive / m), str(top / m))
        rels += [f"{paths.INTENTS}/{paths.ARCHIVE}/{m}", f"{paths.INTENTS}/{m}"]
    if gitutil.is_repo(cfg.root):
        done = _git(cfg.root, "commit", "--quiet", "-m", f"{iid}: back from the archive ({', '.join(moved)})",
                    "--", *rels)
        if done.returncode != 0:
            raise FactoryError(f"cannot commit the move of {', '.join(moved)} back from the archive: "
                               f"{done.stderr.strip()[:300]}")
    return moved


# --- archive -----------------------------------------------------------------------------------------------------
def _pending_branches(cfg: "Config", start: str) -> list[str]:
    """Housekeeping branches not merged into the Base Branch yet: a new run waits for them."""
    out = []
    for name, where in intentbranch._refs(cfg):
        if not name.startswith(BRANCH_PREFIX):
            continue
        ref = name if where == "local" else f"origin/{name}"
        if _git(cfg.root, "merge-base", "--is-ancestor", ref, start).returncode == 0:
            continue
        try:
            if _merged_on_github(cfg, cfg.root, name, _tip(cfg.root, ref)) is True:
                continue
        except FactoryError:
            pass  # unknown: wait for it, as for an unmerged one
        if name not in out:
            out.append(name)
    return out


def _archive_plan(cfg: "Config", start: str) -> dict[str, Any]:
    states, archived = _states_at(cfg, start)
    keep = cfg.get("housekeeping", "keep_published")
    done, waiting = [], []
    for root, members in groups(states).items():
        if all(m in archived for m in members):
            continue
        open_ = [f"{m} ({states[m]['state']})" for m in members if states[m].get("state") != "published"]
        if open_:
            if states[root].get("state") == "published" or any(states[m].get("state") == "published" for m in members):
                waiting.append({"group": root, "ids": members, "waiting_on": open_})
            continue
        done.append({"group": root, "ids": members, "published_at": max(published_at(states[m]) for m in members)})
    done.sort(key=lambda g: (g["published_at"], g["group"]), reverse=True)
    return {"keep": keep, "kept": [g["group"] for g in done[:keep]], "archive": done[keep:], "waiting": waiting}


def _new_branch_name(cfg: "Config") -> str:
    taken = {name for name, _ in intentbranch._refs(cfg)}
    name = BRANCH_PREFIX + today()
    n = 2
    while name in taken:
        name, n = f"{BRANCH_PREFIX}{today()}-{n}", n + 1
    return name


def _do_archive(cfg: "Config", start: str, todo: list[dict[str, Any]]) -> dict[str, Any]:
    ids = [i for g in todo for i in g["ids"]]
    branch = _new_branch_name(cfg)
    tree = cfg.factory_dir / "cache" / WORKTREE
    if tree.exists():  # left by a run that stopped half-way: it is only ever ours
        _git(cfg.root, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(tree, ignore_errors=True)
    _git(cfg.root, "worktree", "prune")
    added = _git(cfg.root, "worktree", "add", "--quiet", "-b", branch, str(tree), start)
    if added.returncode != 0:
        raise FactoryError(f"cannot start {branch} from {start}: {added.stderr.strip()[:300]}")
    try:
        (tree / paths.INTENTS / paths.ARCHIVE).mkdir(parents=True, exist_ok=True)
        for iid in ids:
            moved = _git(tree, "mv", f"{paths.INTENTS}/{iid}", f"{paths.INTENTS}/{paths.ARCHIVE}/{iid}")
            if moved.returncode != 0:
                raise FactoryError(f"cannot archive {iid}: {moved.stderr.strip()[:300]}")
        body = "Archived, keeping the newest published Intents at the top of intents/: " + ", ".join(ids)
        committed = _git(tree, "commit", "--quiet", "-m", COMMIT_MESSAGE, "-m", body)
        if committed.returncode != 0:
            raise FactoryError(f"cannot commit the archive: {committed.stderr.strip()[:300]}")
        sha = _tip(tree, "HEAD")
    except FactoryError:
        _git(cfg.root, "worktree", "remove", "--force", str(tree))
        _git(cfg.root, "branch", "-D", branch)
        raise
    _git(cfg.root, "worktree", "remove", "--force", str(tree))
    _log(cfg, "archived", "workspace", branch, sha, ", ".join(ids))
    base = intentbranch.base(cfg)
    if cfg.get("workspace", "git_host") != "github" or not gitutil.has_origin(cfg.root):
        return {"branch": branch, "base": base, "ids": ids, "pr": f"local branch {branch} in the workspace (merge into {base})"}
    gitutil.git(cfg.root, "push", "--quiet", "-u", "origin", branch)
    url = _gh(["pr", "create", "--base", base, "--head", branch, "--title", COMMIT_MESSAGE, "--body",
               body + ".\n\nMade by `factoryctl housekeeping` (Software Factory v2.7). It only moves folders: no trail "
               "changes.\n"], cfg.root)
    return {"branch": branch, "base": base, "ids": ids, "pr": url.splitlines()[-1], "pushed": True}


# --- attachments -------------------------------------------------------------------------------------------------
def _attachment_moves(cfg: "Config") -> list[dict[str, str]]:
    """Attachments (kept out of git, ADR-0011) left where their trail no longer is, on this machine: after the move
    to or from the archive merged, git moved the trail but not them."""
    top, archive = paths.intents_dir(cfg), paths.archive_dir(cfg)
    out = []
    for here, there in ((top, archive), (archive, top)):
        for folder in sorted(here.iterdir()) if here.is_dir() else []:
            if folder.name == paths.ARCHIVE or (folder / "state.json").exists() or not (folder / "attachments").is_dir():
                continue
            if (there / folder.name / "state.json").exists():
                out.append({"id": folder.name, "from": (folder / "attachments").relative_to(cfg.root).as_posix(),
                            "to": (there / folder.name / "attachments").relative_to(cfg.root).as_posix()})
    return out


def _move_attachments(cfg: "Config", moves: list[dict[str, str]]) -> list[dict[str, str]]:
    skipped = []
    for m in moves:
        src, dst = cfg.root / m["from"], cfg.root / m["to"]
        if dst.exists():
            skipped.append({**m, "reason": f"{m['to']} already exists: merge the two by hand"})
            continue
        shutil.move(str(src), str(dst))
        try:
            src.parent.rmdir()  # the folder held only the attachments
        except OSError:
            pass
        _log(cfg, "moved attachments", "workspace", m["from"], "", m["to"])
    return skipped


# --- branches ----------------------------------------------------------------------------------------------------
def _tip(path: Path, ref: str) -> str:
    done = _git(path, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
    return done.stdout.strip() if done.returncode == 0 else ""


def _github(cfg: "Config", path: Path) -> bool:
    return cfg.get("workspace", "git_host") == "github" and gitutil.has_origin(path)


def _merged_on_github(cfg: "Config", path: Path, branch: str, tip: str, pr: str = "") -> bool | None:
    """On GitHub: whether the branch's pull request merged with `tip` as its head, so nothing on the branch is
    missing from it (a squash merge counts). None when the workspace isn't on GitHub."""
    if not _github(cfg, path):
        return None
    if pr and "://" in pr:
        found = [json.loads(_gh(["pr", "view", pr, "--json", "state,headRefOid"], path))]
        found = [f for f in found if f.get("state") == "MERGED"]
    else:
        found = json.loads(_gh(["pr", "list", "--head", branch, "--state", "merged", "--json", "headRefOid"], path) or "[]")
    return any(f.get("headRefOid") == tip for f in found)


def _candidates(cfg: "Config", states: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The branches the trails name, per repo, whose cycle is over: published, or a past cycle (`deliveries`)."""
    out: list[dict[str, Any]] = []

    def add(iid: str, repo: str, info: dict[str, Any]) -> None:
        if info.get("branch") and not any(c["repo"] == repo and c["branch"] == info["branch"] for c in out):
            out.append({"id": iid, "repo": repo, "branch": info["branch"], "base_branch": info.get("base_branch", ""),
                        "pr": info.get("pr") or ""})

    for iid, state in sorted(states.items()):
        for d in state.get("deliveries", []):
            add(iid, "", {"branch": intentbranch.name_for(cfg, {**state, "reopens": [{}] * d.get("cycle", 0)})})
            for repo, info in (d.get("repos") or {}).items():
                add(iid, repo, info)
        if state.get("state") == "published":
            add(iid, "", {"branch": state.get("workspace_branch", "")})
            for repo, info in (state.get("repos") or {}).items():
                add(iid, repo, info)
    return out


def _check(cfg: "Config", c: dict[str, Any], start: str) -> dict[str, Any]:
    """What to do with one branch: delete it here (`local`), list it on origin (`remote`), or the reason to skip."""
    path = cfg.root if not c["repo"] else cfg.repo_path(c["repo"])
    where = c["repo"] or "workspace"
    out = {**c, "where": where, "local": False, "remote": False, "reason": "", "sha": ""}
    if not gitutil.is_repo(path):
        return {**out, "reason": f"{where} isn't cloned here"}
    local, remote = _tip(path, f"refs/heads/{c['branch']}"), _tip(path, f"refs/remotes/origin/{c['branch']}")
    if not local and not remote:
        return out  # already gone: nothing to say
    tip = local or remote
    out["sha"] = tip
    if local and gitutil.current_branch(path) == c["branch"]:
        return {**out, "reason": f"it is checked out in {where}"}
    if local and not c["repo"]:
        tree = intentbranch.worktrees(cfg).get(c["branch"])
        if tree is not None:
            return {**out, "reason": f"it is checked out in the worktree {tree}"}
    try:
        merged = _merged_on_github(cfg, path, c["branch"], tip, c["pr"] if c["repo"] else "")
    except FactoryError as exc:
        return {**out, "reason": str(exc)}
    if merged is None:  # no GitHub: merged into the Base Branch, or squashed in (the workspace's own check)
        if c["repo"]:
            into = c["base_branch"] or "main"
            merged = bool(_tip(path, into)) and gitutil.is_merged(path, tip, into)
        else:
            merged = intentbranch.merged(cfg, tip, c["id"], start) if not c["branch"].startswith(BRANCH_PREFIX) \
                else _git(path, "merge-base", "--is-ancestor", tip, start).returncode == 0
    if not merged:
        return {**out, "reason": "its pull request hasn't merged with this commit as its head" if _github(cfg, path)
                else f"it isn't merged into {c['base_branch'] or start}"}
    if local and remote and local != remote:
        ahead = _git(path, "rev-list", "--count", f"{remote}..{local}").stdout.strip()
        if ahead not in ("", "0"):
            return {**out, "reason": f"it has {ahead} commit(s) origin doesn't have"}
    return {**out, "local": bool(local), "remote": bool(remote)}


def _branch_plan(cfg: "Config", start: str) -> list[dict[str, Any]]:
    states, _ = _states_at(cfg, start)
    found = _candidates(cfg, states)
    for name, where in intentbranch._refs(cfg):  # Housekeeping's own branches, once merged
        if name.startswith(BRANCH_PREFIX) and not any(c["branch"] == name for c in found):
            found.append({"id": "", "repo": "", "branch": name, "base_branch": intentbranch.base(cfg), "pr": ""})
    return [r for r in (_check(cfg, c, start) for c in found) if r["sha"]]


def _log(cfg: "Config", action: str, where: str, what: str, sha: str, note: str = "") -> None:
    path = cfg.factory_dir / "cache" / LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write("\t".join([now(), action, where, what, sha, note]) + "\n")


# --- the command -------------------------------------------------------------------------------------------------
def run(cfg: "Config", apply: bool = False) -> dict[str, Any]:
    if not intentbranch.active(cfg):
        raise FactoryError("Housekeeping needs the Factory Workspace to be a git repo")
    start = intentbranch.start_point(cfg)
    pending = _pending_branches(cfg, start)
    archive = _archive_plan(cfg, start)
    archive["blocked"] = (f"Housekeeping's earlier branch {pending[0]} isn't merged into {intentbranch.base(cfg)} "
                          "yet: merge its pull request first, then run this again") if pending else ""
    attachments = _attachment_moves(cfg)
    branches = _branch_plan(cfg, start)
    result: dict[str, Any] = {"applied": apply, "start": start, "archive": archive, "attachments": attachments,
                              "branches": branches}
    if not apply:
        return result
    if archive["archive"] and not archive["blocked"]:
        result["archived"] = _do_archive(cfg, start, archive["archive"])
    result["attachments_skipped"] = _move_attachments(cfg, attachments)
    deleted, failed, pruned = [], [], set()
    for b in branches:
        if not b["local"]:
            continue
        path = cfg.root if not b["repo"] else cfg.repo_path(b["repo"])
        done = _git(path, "branch", "-D", b["branch"])
        if done.returncode == 0:
            deleted.append(b)
            _log(cfg, "deleted local branch", b["where"], b["branch"], b["sha"], b["id"])
        else:
            failed.append({**b, "reason": done.stderr.strip()[:200]})
        if b["remote"] and b["where"] not in pruned:
            _git(path, "fetch", "--quiet", "--prune", "origin")
            pruned.add(b["where"])
    for b in branches:  # what fetch --prune found gone from origin isn't left to delete there
        if b["remote"]:
            path = cfg.root if not b["repo"] else cfg.repo_path(b["repo"])
            b["remote"] = bool(_tip(path, f"refs/remotes/origin/{b['branch']}"))
    result.update(deleted=deleted, failed=failed)
    return result


def _remote_command(cfg: "Config", b: dict[str, Any]) -> str:
    where = "" if not b["repo"] else f"-C {cfg.repo_path(b['repo']).relative_to(cfg.root).as_posix()} "
    return f"git {where}push origin --delete {b['branch']}"


def describe(result: dict[str, Any], cfg: "Config") -> str:
    applied = result["applied"]
    lines = ["Housekeeping" + ("" if applied else " (dry run: nothing changed; --apply does what is listed)")]
    a = result["archive"]
    lines.append(f"\nArchive (the newest {a['keep']} published groups stay at the top of intents/):")
    if a["blocked"] and a["archive"]:
        lines.append(f"  ! {a['blocked']}")
    for g in a["archive"]:
        others = [i for i in g["ids"] if i != g["group"]]
        lines.append(f"  {'archived' if applied and not a['blocked'] else 'archive'} {g['group']}"
                     + (f" with {', '.join(others)}" if others else "") + f", published {g['published_at'][:10]}")
    for g in a["waiting"]:
        lines.append(f"  stays: {g['group']}, waiting on {', '.join(g['waiting_on'])}")
    if not a["archive"] and not a["waiting"]:
        lines.append("  nothing to archive")
    done = result.get("archived")
    if done:
        lines.append(f"  on {done['branch']}: {done['pr']}")
    for m in result["attachments"]:
        lines.append(f"  {'moved' if applied else 'move'} attachments {m['from']} → {m['to']} (not in git)")
    local = [b for b in result["branches"] if b["local"]]
    skipped = [b for b in result["branches"] if b["reason"]]
    lines.append("\nLocal branches" + (" deleted:" if applied else " to delete:"))
    for b in (result.get("deleted", local) if applied else local):
        lines.append(f"  {b['where']:<14} {b['branch']}  ({b['id'] or 'housekeeping'}, last commit {b['sha'][:10]})")
    if not local:
        lines.append("  none")
    for b in result.get("failed", []):
        lines.append(f"  ! {b['where']} {b['branch']}: {b['reason']}")
    if skipped:
        lines.append("\nSkipped:")
        lines += [f"  {b['where']:<14} {b['branch']}: {b['reason']}" for b in skipped]
    remote = [b for b in result["branches"] if b["remote"] and not b["reason"]]
    if remote:
        lines.append("\nOn origin, merged (the factory never deletes a remote branch; delete them yourself, or turn on "
                     "GitHub's \"Automatically delete head branches\" for each repo):")
        lines += [f"  {_remote_command(cfg, b)}" for b in remote]
    if applied:
        lines.append(f"\nLogged to .software-factory/cache/{LOG}, with each branch's last commit to restore it from.")
    return "\n".join(lines)
