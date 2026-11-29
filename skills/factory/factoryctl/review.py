"""Review inputs for build: the Intent diff as patch files, and its size (spec §7 diff)."""
from __future__ import annotations

from typing import Any

from . import gitutil
from .trail import Trail
from .util import FactoryError, now, path_matches, write_text


def write_diff(trail: Trail, since_review: bool = False) -> dict[str, Any]:
    """Write review/diff-<repo>.patch for every plan repo, from its base_sha, and count changed lines; or, with
    `since_review`, review/fix-<repo>.patch from where the last review stopped, for re-reviewing a fix alone.
    Reviewers read these files rather than the implementer's account of what it did."""
    state = trail.load()
    if not state["repos"]:
        raise FactoryError(f"{state['id']}: there is no diff before branch create")
    reviewed = state.get("reviewed_trees") or {}
    if since_review and not reviewed:
        raise FactoryError(f"{state['id']}: nothing has been reviewed yet; run review depth first")
    repos: dict[str, dict[str, Any]] = {}
    trees: dict[str, str] = {}
    for name, info in state["repos"].items():
        repo = trail.cfg.repo_path(name)
        start = reviewed.get(name, info["base_sha"]) if since_review else info["base_sha"]
        if not gitutil.ok(repo, "cat-file", "-e", start):
            raise FactoryError(f"{name}: the last review's snapshot {start[:12]} is gone; run review depth again")
        trees[name] = gitutil.snapshot(repo)
        dest = trail.file(f"review/{'fix' if since_review else 'diff'}-{name}.patch")
        write_text(dest, gitutil.patch(repo, start, trees[name]))
        counts = gitutil.line_counts(repo, start, trees[name])
        tests = trail.cfg.repo(name)["tests"]
        test_lines = sum(n for rel, n in counts.items() if path_matches(rel, tests))
        test_files = sum(1 for rel in counts if path_matches(rel, tests))
        repos[name] = {"patch": str(dest.relative_to(trail.cfg.root)), "files": len(counts),
                       "code_files": len(counts) - test_files, "test_files": test_files,
                       "changed_lines": sum(counts.values()) - test_lines, "test_lines": test_lines}
    changed = [n for n, r in repos.items() if r["files"]]
    state = trail.load()
    state["reviewed_trees"] = trees
    trail.save(state)  # the next fix diff starts here: what was reviewed, untracked files included
    return {"repos": repos, "changed_lines": sum(r["changed_lines"] for r in repos.values()), "changed_repos": changed}


# Above either of these, `code_review = "auto"` reviews with every lens rather than the quick one.
THOROUGH_LINES = 300
THOROUGH_REPOS = 1


def depth(trail: Trail) -> dict[str, Any]:
    """The Code Review depth for the Intent's diff: the setting, or under 'auto' a rule on its size."""
    diff = write_diff(trail)
    setting = trail.cfg.get("loop", "code_review")
    lines, repos = diff["changed_lines"], len(diff["changed_repos"])
    state = trail.load()
    last = state.get("review_depth") or {}
    rejected = next((h["at"] for h in reversed(state["history"]) if h["from"] == "in-review" and h["to"] == "building"), None)
    if rejected and last.get("at", "") <= rejected:
        chosen, reason = "thorough", "the first review after a reject Verdict runs every lens"
    elif setting != "auto":
        chosen, reason = setting, f"[loop] code_review = {setting!r}"
    elif lines > THOROUGH_LINES or repos > THOROUGH_REPOS:
        chosen = "thorough"
        reason = (f"{lines} changed lines (more than {THOROUGH_LINES})" if lines > THOROUGH_LINES
                  else f"{repos} repos changed")
    else:
        chosen, reason = "quick", f"{lines} changed lines in {repos} repo(s), tests excluded"
    record = {"depth": chosen, "setting": setting, "reason": reason, "changed_lines": lines,
              "changed_repos": diff["changed_repos"], "at": now()}
    state = trail.load()
    state["review_depth"] = record
    trail.save(state)
    return {**record, "patches": {n: r["patch"] for n, r in diff["repos"].items()}}
