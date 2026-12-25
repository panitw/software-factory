"""Pull requests per repo: gh on GitHub, a branch list when there is no remote."""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from . import commits, gitutil, intentbranch
from .trail import Trail
from .util import FactoryError, read_json


def _gh(args: list[str], cwd: Path) -> str:
    proc = subprocess.run(["gh", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise FactoryError(f"gh {' '.join(args[:2])} failed: {proc.stderr.strip()[:400]}")
    return proc.stdout.strip()


def open_prs(trail: Trail) -> dict[str, Any]:
    cfg = trail.cfg
    state = trail.load()
    if state["state"] != "in-review":
        raise FactoryError(f"PRs are opened from 'in-review' (state is '{state['state']}')")
    if not state.get("verdict") or state["verdict"].get("result") != "accept":
        raise FactoryError("record the DEV's accept first: factoryctl verdict ID accept")
    review = trail.file("review.md")
    if not review.exists():
        raise FactoryError("review.md is missing")
    title = f"{state['id']}: {state['title']}"
    host = cfg.get("workspace", "git_host")
    if state.get("backfill"):
        return _open_backfill(trail, state, title, review)
    opened: dict[str, str] = {}
    for name, info in state["repos"].items():
        repo = cfg.repo_path(name)
        if gitutil.commits_ahead(repo, info["base_sha"], info["branch"]) == 0:
            continue
        if host == "github":
            if info.get("pr"):
                opened[name] = info["pr"]
                continue
            gitutil.git(repo, "push", "--quiet", "-u", "origin", info["branch"])
            url = _gh(["pr", "create", "--repo", f"{cfg.get('workspace', 'git_org')}/{name}", "--base",
                       info["base_branch"], "--head", info["branch"], "--title", title, "--body-file", str(review)], repo)
            opened[name] = url.splitlines()[-1]
        else:
            opened[name] = f"local branch {info['branch']} in {name} (merge into {info['base_branch']})"
    if not opened:
        raise FactoryError("no repo has commits on the Intent branch; nothing to open")
    if host == "github" and len(opened) > 1:
        for name, url in opened.items():
            others = "\n".join(f"- {u}" for n, u in opened.items() if n != name)
            body = review.read_text(encoding="utf-8") + f"\n\n## Related PRs\n{others}\n"
            with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as fh:
                fh.write(body)
            try:
                _gh(["pr", "edit", url, "--body-file", fh.name], cfg.repo_path(name))
            finally:
                Path(fh.name).unlink(missing_ok=True)
    state = trail.load()
    for name, ref in opened.items():
        state["repos"][name]["pr"] = ref
    trail.save(state)
    trail.advance("accepted", "dev", "PRs opened", internal=True)
    return {"prs": opened}


def _open_backfill(trail: Trail, state: dict[str, Any], title: str, review: Path) -> dict[str, Any]:
    """A Test Backfill (v2.13, ADR-0017) changes no App repo: its workspace pull request, with the suite tests and
    the trail so far, is what merges. Publish's ledgers follow in the second one, as for every Intent."""
    cfg = trail.cfg
    iid = state["id"]
    if not intentbranch.active(cfg):
        raise FactoryError("a Test Backfill merges through the workspace's Intent Branch, but the workspace is not a git repo")
    branch, base = state["workspace_branch"], intentbranch.base(cfg)
    known = (state.get("workspace_pr") or {}).get("pr")
    commits.commit_trails(cfg, [iid], f"{iid}: Review Pack")
    intentbranch.check_clean(cfg, "open the Test Backfill's pull request")
    github = cfg.get("workspace", "git_host") == "github" and gitutil.has_origin(cfg.root)
    if known:
        ref = known
    elif github:
        gitutil.git(cfg.root, "push", "--quiet", "-u", "origin", branch)
        ref = _gh(["pr", "create", "--base", base, "--head", branch, "--title", title, "--body-file", str(review)],
                  cfg.root).splitlines()[-1]
    else:
        ref = f"local branch {branch} in the workspace (merge into {base})"
    state = trail.load()
    state["workspace_pr"] = {"pr": ref, "branch": branch, "base": base}
    trail.save(state)
    trail.advance("accepted", "dev", "Test Backfill pull request opened", internal=True)
    if github:
        gitutil.git(cfg.root, "push", "--quiet", "origin", branch)  # with the accepted commit
    return {"prs": {"workspace": ref}}


def _catch_up(cfg: Any, branch: str) -> None:
    """Once a backfill's pull request merges, fast-forward its Intent Branch to the Base Branch that now holds it,
    so Publish's commit follows the merge. A squash merge can't be fast-forwarded: Publish then asks for a rebase."""
    if intentbranch.current(cfg) != branch or intentbranch.dirty_trails(cfg):
        return
    start = intentbranch.start_point(cfg)
    if gitutil.ok(cfg.root, "merge-base", "--is-ancestor", "HEAD", start):
        gitutil.git(cfg.root, "merge", "--quiet", "--ff-only", start, check=False)


def _backfill_status(trail: Trail, state: dict[str, Any]) -> dict[str, Any]:
    cfg = trail.cfg
    info = state.get("workspace_pr") or {}
    if not info.get("pr"):
        raise FactoryError(f"{state['id']}: the Test Backfill's pull request isn't open; run factoryctl pr open {state['id']}")
    if cfg.get("workspace", "git_host") == "github" and info["pr"].startswith("http"):
        status = json.loads(_gh(["pr", "view", info["pr"], "--json", "state"], cfg.root))["state"].lower()
    else:
        status = "merged" if gitutil.is_merged(cfg.root, info["branch"], info["base"]) else "open"
    if status == "merged":
        _catch_up(cfg, info["branch"])
        if not info["pr"].startswith("http"):
            fresh = trail.load()
            fresh["workspace_pr"]["pr"] = f"{info['branch']} merged into {info['base']} in the workspace"
            trail.save(fresh)
        trail.advance("merged", "ai", "the Test Backfill's pull request merged", internal=True)
    return {"state": trail.load()["state"], "merged": status == "merged", "prs": {"workspace": status}}


def pr_status(trail: Trail) -> dict[str, Any]:
    cfg = trail.cfg
    state = trail.load()
    if state["state"] != "accepted":
        return {"state": state["state"], "merged": state["state"] in ("merged", "published"), "prs": {}}
    if state.get("backfill"):
        return _backfill_status(trail, state)
    host = cfg.get("workspace", "git_host")
    result: dict[str, str] = {}
    for name, info in state["repos"].items():
        if not info.get("pr"):
            continue
        repo = cfg.repo_path(name)
        if host == "github":
            data = json.loads(_gh(["pr", "view", info["pr"], "--json", "state"], repo))
            result[name] = data["state"].lower()
        else:
            result[name] = "merged" if gitutil.is_merged(repo, info["branch"], info["base_branch"]) else "open"
    merged = bool(result) and all(v == "merged" for v in result.values())
    if merged:
        if host != "github":
            state = trail.load()
            for name, info in state["repos"].items():
                if info.get("pr"):
                    info["pr"] = f"{info['branch']} merged into {info['base_branch']} in {name}"
            trail.save(state)
        trail.advance("merged", "ai", "all PRs merged", internal=True)
    return {"state": trail.load()["state"], "merged": merged, "prs": result}


def open_workspace(trail: Trail) -> dict[str, Any]:
    """The workspace pull request of the Intent Branch (ADR-0012), once the Intent is published, or broken down for
    a Complicated parent: its Trail and SDS ledgers merge into the Base Branch."""
    cfg = trail.cfg
    if not intentbranch.active(cfg):
        raise FactoryError("the Factory Workspace is not a git repo, so there is no Intent Branch to merge")
    state = trail.load()
    iid = state["id"]
    if state["state"] not in ("published", "broken-down"):
        raise FactoryError(f"{iid}: the Intent Branch merges once the Intent is published, or broken down for a "
                           f"Complicated parent (state is '{state['state']}')")
    action = "open the workspace pull request"
    start = intentbranch.ready_to_merge(cfg, state, action)
    if state["state"] == "published":
        record = read_json(trail.file("publish.json"), {"targets": {}})
        left = [t for t, info in record["targets"].items() if info["status"] not in ("ok", "held")]  # v2.19
        if left:
            raise FactoryError(f"{iid}: cannot {action}: Publish targets not written since the rebase: "
                               f"{', '.join(left)}. Write them as Publish does, then run this again")
        commits.commit_trails(cfg, [iid], f"{iid}: Publish written again after rebasing on {start}")
        if state.get("parent"):  # after a rebase, the parent may now have every child published
            Trail(cfg, state["parent"], anywhere=True).rollup()
    else:  # scope writes each child's intent.md after the breakdown's own commit (walkthrough, v2.16)
        children = state.get("children", [])
        commits.commit_trails(cfg, [iid, *children], f"{iid}: intent.md of Child Intents {', '.join(children)}")
    intentbranch.check_clean(cfg, action)
    branch = state["workspace_branch"]
    base = intentbranch.base(cfg)
    title = f"{iid}: {state['title']} (Intent Trail)"
    body = (f"The Intent Trail of {iid} ({state['state']}), with the SDS ledgers its Publish changed. "
            f"Merging puts it on {base}, where teammates' Intents read it.\n")
    if cfg.get("workspace", "git_host") != "github" or not gitutil.has_origin(cfg.root):
        return {"branch": branch, "base": base,
                "pr": f"local branch {branch} in the workspace (merge into {base})"}
    gitutil.git(cfg.root, "push", "--quiet", "-u", "origin", branch)
    found = _gh(["pr", "list", "--head", branch, "--base", base, "--state", "open", "--json", "url"], cfg.root)
    urls = [x["url"] for x in json.loads(found or "[]")]
    if urls:
        return {"branch": branch, "base": base, "pr": urls[0], "pushed": True}
    url = _gh(["pr", "create", "--base", base, "--head", branch, "--title", title, "--body", body], cfg.root)
    return {"branch": branch, "base": base, "pr": url.splitlines()[-1], "pushed": True}
