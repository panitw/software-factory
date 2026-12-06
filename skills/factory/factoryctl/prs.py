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


def pr_status(trail: Trail) -> dict[str, Any]:
    cfg = trail.cfg
    state = trail.load()
    if state["state"] != "accepted":
        return {"state": state["state"], "merged": state["state"] in ("merged", "published"), "prs": {}}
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
    a Complicated parent: its Trail and Technical Record ledgers merge into the Base Branch."""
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
        left = [t for t, info in record["targets"].items() if info["status"] != "ok"]
        if left:
            raise FactoryError(f"{iid}: cannot {action}: Publish targets not written since the rebase: "
                               f"{', '.join(left)}. Write them as Publish does, then run this again")
        commits.commit_trails(cfg, [iid], f"{iid}: Publish written again after rebasing on {start}")
        if state.get("parent"):  # after a rebase, the parent may now have every child published
            Trail(cfg, state["parent"], anywhere=True).rollup()
    intentbranch.check_clean(cfg, action)
    branch = state["workspace_branch"]
    base = intentbranch.base(cfg)
    title = f"{iid}: {state['title']} (Intent Trail)"
    body = (f"The Intent Trail of {iid} ({state['state']}), with the Technical Record ledgers its Publish changed. "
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
