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

from . import frontmatter, gitutil, intentbranch, paths
from .util import EPIC_KEY_RE, ID_RE, FactoryError, local_date, now, today, write_json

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


def _states_at(cfg: "Config", ref: str) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Every Intent's state.json in commit `ref`, and where its trail is there, as a git path (in every layout,
    v2.18)."""
    states: dict[str, dict[str, Any]] = {}
    where: dict[str, str] = {}
    for iid, folder in intentbranch.trails_at(cfg, ref).items():
        shown = _git(cfg.root, "show", f"{ref}:{folder}/state.json")
        if shown.returncode == 0:
            try:
                states[iid] = json.loads(shown.stdout)
            except json.JSONDecodeError:
                continue
            where[iid] = folder
    return states, where


def _in_archive(folder: str) -> bool:
    return folder.startswith(f"{paths.INTENTS}/{paths.ARCHIVE}/")


def unarchive_group(cfg: "Config", iid: str) -> list[str]:
    """Move the archived trails of `iid`'s group back out of the archive and commit the move, before a Reopen starts
    its new cycle (v2.7): into its Epic's folder (v2.18), or where it was archived from when its Epic isn't
    recorded. A group is never split between the two. Returns the IDs moved."""
    from .trail import Trail

    states: dict[str, dict[str, Any]] = {}
    todo = [iid]
    while todo:  # the group: up to the root, then every Child Intent below it
        cur = todo.pop()
        if cur in states or not Trail(cfg, cur, anywhere=True).exists():
            continue
        states[cur] = Trail(cfg, cur, anywhere=True).load()
        todo += [x for x in [states[cur].get("parent"), *states[cur].get("children", [])] if x]
    root = _root(states, iid)
    members = groups(states).get(root, [iid])
    moved = [m for m in members if paths.is_archived(cfg, m)]
    if not moved:
        return []
    top, archive = paths.intents_dir(cfg), paths.archive_dir(cfg)
    rels = []
    for m in moved:
        here = paths.trail_dir(cfg, m)
        there = (top / paths.epic_folder(states[root]["epic"]) / m if "epic" in states[root]
                 else top / here.relative_to(archive))
        there.parent.mkdir(parents=True, exist_ok=True)
        if gitutil.is_repo(cfg.root):
            done = _git(cfg.root, "mv", str(here), str(there))
            if done.returncode != 0:
                raise FactoryError(f"cannot move {m} back from the archive: {done.stderr.strip()[:300]}")
        else:
            shutil.move(str(here), str(there))
        rels += [here.relative_to(cfg.root).as_posix(), there.relative_to(cfg.root).as_posix()]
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


def _source_epic(cfg: "Config", ref: str, state: dict[str, Any]) -> dict[str, str] | None:
    """A markdown Source Issue's `epic` front matter in commit `ref` (v2.18), or None: the helper reads it itself."""
    if state.get("source_type") != "markdown" or not state.get("source"):
        return None
    source = state["source"]
    if Path(source).is_absolute():
        text = Path(source).read_text(encoding="utf-8") if Path(source).is_file() else ""
    else:
        shown = _git(cfg.root, "show", f"{ref}:{source}")
        text = shown.stdout if shown.returncode == 0 else ""
    meta, _ = frontmatter.parse(text)
    key = meta.get("epic", "").strip()
    if not key or not EPIC_KEY_RE.match(key):
        return None
    return {"key": key, "title": meta.get("epic_title", "").strip() or key}


def _plan(cfg: "Config", start: str, epics: dict[str, dict[str, str] | None]) -> dict[str, Any]:
    """What to archive (v2.7), which trails to move into their Epic's folder and which Epics to record (v2.18).
    Only a group whose every member is published moves, so a path never changes while an Intent is under way."""
    states, where = _states_at(cfg, start)
    keep = cfg.get("housekeeping", "keep_published")
    every = groups(states)
    published = {root: all(states[m].get("state") == "published" for m in members) for root, members in every.items()}
    records = []
    for iid, epic in epics.items():
        if iid not in states:
            raise FactoryError(f"--epic {iid}: there is no such Intent on {intentbranch.base(cfg)}")
        if states[iid].get("parent"):
            raise FactoryError(f"--epic {iid}: a Child Intent takes its parent's Epic; give {_root(states, iid)}'s")
        if states[iid].get("epic"):
            raise FactoryError(f"--epic {iid}: its Epic {states[iid]['epic']['key']} is recorded already. A change "
                               "of Epic is recorded at Publish ('factoryctl intent epic')")
        if epic is None and "epic" in states[iid]:
            raise FactoryError(f"--no-epic {iid}: it is recorded with no Epic already")
        if not published[iid]:
            raise FactoryError(f"--epic {iid}: not every Intent of its group is published, so its trail doesn't move "
                               "yet. Its Publish records the Epic ('factoryctl intent epic')")
        records.append({"group": iid, "epic": epic, "from": "given"})
    for root in every:
        if "epic" not in states[root] and root not in epics and published[root]:
            found = _source_epic(cfg, start, states[root])
            if found:
                records.append({"group": root, "epic": found, "from": "front matter"})
    epic_now = {root: states[root].get("epic") for root in every if "epic" in states[root]}
    epic_now.update({r["group"]: r["epic"] for r in records})

    done, waiting = [], []
    for root, members in every.items():
        if all(_in_archive(where[m]) for m in members):
            continue
        open_ = [f"{m} ({states[m]['state']})" for m in members if states[m].get("state") != "published"]
        if open_:
            if any(states[m].get("state") == "published" for m in members):
                waiting.append({"group": root, "ids": members, "waiting_on": open_})
            continue
        done.append({"group": root, "ids": members, "published_at": max(published_at(states[m]) for m in members)})
    done.sort(key=lambda g: (g["published_at"], g["group"]), reverse=True)
    archive = done[keep:]
    archiving = {i for g in archive for i in g["ids"]}

    moves, needs = [], []
    for root, members in every.items():
        if not published[root]:
            continue
        if root not in epic_now:
            needs.append({"group": root, "ids": members, "source": states[root].get("source", root)})
        for m in members:
            base = f"{paths.INTENTS}/{paths.ARCHIVE}" if m in archiving or _in_archive(where[m]) else paths.INTENTS
            to = f"{base}/{paths.epic_folder(epic_now[root])}/{m}" if root in epic_now else f"{base}/{m}"
            if to != where[m]:
                moves.append({"id": m, "group": root, "from": where[m], "to": to,
                              "archive": m in archiving})
    no_epic = sorted(root for root, epic in epic_now.items() if epic is None)
    return {"keep": keep, "kept": [g["group"] for g in done[:keep]], "archive": archive, "waiting": waiting,
            "moves": moves, "epics": records, "needs_epic": needs, "no_epic": no_epic}


def _new_branch_name(cfg: "Config") -> str:
    taken = {name for name, _ in intentbranch._refs(cfg)}
    name = BRANCH_PREFIX + today()
    n = 2
    while name in taken:
        name, n = f"{BRANCH_PREFIX}{today()}-{n}", n + 1
    return name


def _do_moves(cfg: "Config", start: str, plan: dict[str, Any]) -> dict[str, Any]:
    """One `chore: housekeeping` commit on a branch of its own, made in a temporary worktree from the Base Branch:
    the archive and the moves into Epic folders, with `git mv`, and the Epics recorded in the groups' top-level
    state.json (v2.18)."""
    moves, records = plan["moves"], plan["epics"]
    branch = _new_branch_name(cfg)
    tree = cfg.factory_dir / "cache" / WORKTREE
    if tree.exists():  # left by a run that stopped half-way: it is only ever ours
        _git(cfg.root, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(tree, ignore_errors=True)
    _git(cfg.root, "worktree", "prune")
    added = _git(cfg.root, "worktree", "add", "--quiet", "-b", branch, str(tree), start)
    if added.returncode != 0:
        raise FactoryError(f"cannot start {branch} from {start}: {added.stderr.strip()[:300]}")
    _, where = _states_at(cfg, start)
    where.update({m["id"]: m["to"] for m in moves})
    try:
        for m in moves:
            (tree / m["to"]).parent.mkdir(parents=True, exist_ok=True)
            moved = _git(tree, "mv", m["from"], m["to"])
            if moved.returncode != 0:
                raise FactoryError(f"cannot move {m['id']}: {moved.stderr.strip()[:300]}")
        for r in records:
            path = tree / where[r["group"]] / "state.json"
            state = json.loads(path.read_text(encoding="utf-8"))
            state["epic"] = r["epic"]
            state.setdefault("epic_changes", []).append(
                {"from": None, "to": r["epic"]["key"] if r["epic"] else None, "at": now(), "by": "ai",
                 "note": f"recorded by Housekeeping, from {'the Source Issue' if r['from'] == 'given' else 'its epic front matter'}"})
            write_json(path, state)
            _git(tree, "add", "--", f"{where[r['group']]}/state.json")
        body = _commit_body(plan)
        committed = _git(tree, "commit", "--quiet", "-m", COMMIT_MESSAGE, "-m", body)
        if committed.returncode != 0:
            raise FactoryError(f"cannot commit Housekeeping's changes: {committed.stderr.strip()[:300]}")
        sha = _tip(tree, "HEAD")
    except FactoryError:
        _git(cfg.root, "worktree", "remove", "--force", str(tree))
        _git(cfg.root, "branch", "-D", branch)
        raise
    _git(cfg.root, "worktree", "remove", "--force", str(tree))
    ids = [m["id"] for m in moves]
    _log(cfg, "moved", "workspace", branch, sha, ", ".join(ids))
    for r in records:
        _log(cfg, "recorded Epic", "workspace", r["group"], sha, r["epic"]["key"] if r["epic"] else "none")
    base = intentbranch.base(cfg)
    out = {"branch": branch, "base": base, "ids": ids, "archived": [m["id"] for m in moves if m["archive"]],
           "epics": [r["group"] for r in records]}
    if cfg.get("workspace", "git_host") != "github" or not gitutil.has_origin(cfg.root):
        return {**out, "pr": f"local branch {branch} in the workspace (merge into {base})"}
    gitutil.git(cfg.root, "push", "--quiet", "-u", "origin", branch)
    url = _gh(["pr", "create", "--base", base, "--head", branch, "--title", COMMIT_MESSAGE, "--body",
               body + "\n\nMade by `factoryctl housekeeping` (Software Factory v2.18). It moves folders with `git mv`"
               " and records each Epic listed in its group's top-level state.json; nothing else in a trail "
               "changes.\n"], cfg.root)
    return {**out, "pr": url.splitlines()[-1], "pushed": True}


def _commit_body(plan: dict[str, Any]) -> str:
    moves = plan["moves"]
    archived = [m["id"] for m in moves if m["archive"]]
    placed = [m["id"] for m in moves if not m["archive"]]
    parts = []
    if archived:
        parts.append("Archived, keeping the newest published Intents at the top of intents/: " + ", ".join(archived))
    if placed:
        parts.append("Moved into their Epic's folder (v2.18): " + ", ".join(placed))
    if plan["epics"]:
        parts.append("Epics recorded: " + ", ".join(f"{r['group']} → {r['epic']['key'] if r['epic'] else 'none'}"
                                                    for r in plan["epics"]))
    return ".\n".join(parts) + "."


# --- attachments and Proof files -------------------------------------------------------------------------------------------------
# The folders of a trail that git doesn't have: attachments (ADR-0011) and Proof files (v2.24, ADR-0026).
OUT_OF_GIT = ("attachments", "proofs")


def _attachment_moves(cfg: "Config") -> list[dict[str, str]]:
    """Attachments and Proof files (kept out of git) left where their trail no longer is, on this machine: after a move
    to or from the archive, or into an Epic's folder (v2.18), merged, git moved the trail but not them."""
    out = []
    for depth in ("*", "*/*", f"{paths.ARCHIVE}/*/*"):
        for folder in sorted(paths.intents_dir(cfg).glob(depth)):
            kept = [name for name in OUT_OF_GIT if (folder / name).is_dir()]
            if (folder / "state.json").exists() or not kept \
                    or (folder.parent / "state.json").exists() or not ID_RE.match(folder.name):
                continue
            there = paths.find(cfg, folder.name)
            if there is not None and there != folder:
                out += [{"id": folder.name, "from": (folder / name).relative_to(cfg.root).as_posix(),
                         "to": (there / name).relative_to(cfg.root).as_posix()} for name in kept]
    return out


def _untracked(cfg: "Config", folder: str) -> bool:
    """Attachments git doesn't track, which `git mv` leaves behind; ones a team committed move with their trail."""
    return bool(_git(cfg.root, "ls-files", "--others", "--", folder).stdout.strip())


def _move_attachments(cfg: "Config", moves: list[dict[str, str]]) -> list[dict[str, str]]:
    skipped = []
    for m in moves:
        src, dst = cfg.root / m["from"], cfg.root / m["to"]
        if dst.exists():
            skipped.append({**m, "reason": f"{m['to']} already exists: merge the two by hand"})
            continue
        shutil.move(str(src), str(dst))
        try:
            src.parent.rmdir()  # the folder held only these
        except OSError:
            pass
        _log(cfg, f"moved {src.name}", "workspace", m["from"], "", m["to"])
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
def run(cfg: "Config", apply: bool = False, epics: dict[str, dict[str, str] | None] | None = None) -> dict[str, Any]:
    """`epics`: the Epic of a top-level Intent from before v2.18, as the AI read it from Jira, or None for one
    the DEV agrees has none (v2.18)."""
    if not intentbranch.active(cfg):
        raise FactoryError("Housekeeping needs the Factory Workspace to be a git repo")
    start = intentbranch.start_point(cfg)
    pending = _pending_branches(cfg, start)
    archive = _plan(cfg, start, epics or {})
    archive["blocked"] = (f"Housekeeping's earlier branch {pending[0]} isn't merged into {intentbranch.base(cfg)} "
                          "yet: merge it first (its pull request, or the local branch when the workspace has no "
                          "GitHub), then run this again. Until then nothing under Archive or Epic folders is done"
                          ) if pending else ""
    attachments = _attachment_moves(cfg)
    done_already = {m["from"] for m in attachments}
    later = [{"id": m["id"], "from": f"{m['from']}/{name}", "to": f"{m['to']}/{name}"}
             for m in archive["moves"] for name in OUT_OF_GIT if (cfg.root / m["from"] / name).is_dir()
             and f"{m['from']}/{name}" not in done_already and _untracked(cfg, f"{m['from']}/{name}")]
    branches = _branch_plan(cfg, start)
    result: dict[str, Any] = {"applied": apply, "start": start, "archive": archive, "attachments": attachments,
                              "attachments_later": later, "branches": branches}
    if not apply:
        return result
    if (archive["moves"] or archive["epics"]) and not archive["blocked"]:
        result["archived"] = _do_moves(cfg, start, archive)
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
    lines.append(f"\nArchive (the newest {a['keep']} published groups stay out of the archive):")
    if a["blocked"] and (a["archive"] or a["moves"] or a["epics"]):
        lines.append(f"  ! {a['blocked']}")
    dest = {m["id"]: m["to"].removeprefix(paths.INTENTS + "/").rsplit("/", 1)[0] + "/" for m in a["moves"]}
    for g in a["archive"]:
        others = [i for i in g["ids"] if i != g["group"]]
        lines.append(f"  {'archived' if applied and not a['blocked'] else 'archive'} {g['group']}"
                     + (f" with {', '.join(others)}" if others else "") + f", published {local_date(g['published_at'])}"
                     + (f", into {dest[g['group']]}" if g["group"] in dest else ""))
    for g in a["waiting"]:
        lines.append(f"  stays: {g['group']}, waiting on {', '.join(g['waiting_on'])}")
    if not a["archive"] and not a["waiting"]:
        lines.append("  nothing to archive")
    done_ = applied and not a["blocked"]
    archiving = {i for g in a["archive"] for i in g["ids"]}
    placed = [m for m in a["moves"] if m["id"] not in archiving]
    lines.append("\nEpic folders (v2.18: every trail in its Epic's folder, once its group is published):")
    for r in a["epics"]:
        epic = f"{r['epic']['key']} \"{r['epic']['title']}\"" if r["epic"] else "none (intents/_no-epic/)"
        lines.append(f"  {'recorded' if done_ else 'record'} {r['group']}'s Epic: {epic}"
                     + (" (its epic front matter)" if r["from"] == "front matter" else ""))
    for m in placed:
        lines.append(f"  {'moved' if done_ else 'move'} {m['from'].removeprefix(paths.INTENTS + '/')} → "
                     f"{m['to'].removeprefix(paths.INTENTS + '/')}")
    for g in a["needs_epic"]:
        others = [i for i in g["ids"] if i != g["group"]]
        lines.append(f"  waiting for its Epic: {g['group']}" + (f" with {', '.join(others)}" if others else "")
                     + f". Read the parent Epic of {g['source']} in Jira, then run this again with "
                     f"--epic {g['group']} <KEY> \"<issue type>\" \"<summary>\" (or --no-epic {g['group']} if it has none)")
    for root in a["no_epic"]:
        lines.append(f"  ! {root} has no Epic (intents/_no-epic/): every Source Issue belongs to one. Once Jira "
                     f"gives it one, run this again with --epic {root} <KEY> Epic \"<summary>\"")
    if not (a["epics"] or placed or a["needs_epic"] or a["no_epic"]):
        lines.append(f"  every trail merged into {intentbranch.base(cfg)} is in its Epic's folder (an Intent Branch "
                     "not merged yet isn't read here)")
    done = result.get("archived")
    if done:
        lines.append(f"  on {done['branch']}: {done['pr']}")
    for m in result["attachments"]:
        lines.append(f"  {'moved' if applied else 'move'} {Path(m['from']).name} {m['from']} → {m['to']} (not in git)")
    for m in result.get("attachments_later", []):
        lines.append(f"  then, once merged: move {Path(m['from']).name} {m['from']} → {m['to']} on this machine (not in git: "
                     "run this again after the merge)")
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
