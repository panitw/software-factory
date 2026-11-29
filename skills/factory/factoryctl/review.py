"""Review inputs for build: the Intent diff as patch files, and its size (spec §7 diff)."""
from __future__ import annotations

from typing import Any

from . import gitutil
from .trail import Trail
from .util import FactoryError, path_matches, write_text


def write_diff(trail: Trail) -> dict[str, Any]:
    """Write review/diff-<repo>.patch for every plan repo, from its base_sha, and count changed lines.
    Reviewers read these files rather than the implementer's account of what it did."""
    state = trail.load()
    if not state["repos"]:
        raise FactoryError(f"{state['id']}: there is no diff before branch create")
    repos: dict[str, dict[str, Any]] = {}
    for name, info in state["repos"].items():
        repo = trail.cfg.repo_path(name)
        dest = trail.file(f"review/diff-{name}.patch")
        write_text(dest, gitutil.patch(repo, info["base_sha"]))
        counts = gitutil.line_counts(repo, info["base_sha"])
        tests = trail.cfg.repo(name)["tests"]
        test_lines = sum(n for rel, n in counts.items() if path_matches(rel, tests))
        repos[name] = {"patch": str(dest.relative_to(trail.cfg.root)), "files": len(counts),
                       "changed_lines": sum(counts.values()) - test_lines, "test_lines": test_lines}
    changed = [n for n, r in repos.items() if r["files"]]
    return {"repos": repos, "changed_lines": sum(r["changed_lines"] for r in repos.values()), "changed_repos": changed}
