"""Pull requests per repo: gh on GitHub, a branch list when there is no remote."""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from . import gitutil
from .trail import Trail
from .util import FactoryError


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
