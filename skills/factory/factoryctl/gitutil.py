"""Thin wrappers over the git CLI. Every argument is passed as argv; nothing goes through a shell."""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from .util import FactoryError


def git(repo: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and proc.returncode != 0:
        raise FactoryError(f"git {' '.join(args[:2])} failed in {repo.name}: {proc.stderr.strip()[:500]}")
    return proc.stdout


def ok(repo: Path, *args: str) -> bool:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True).returncode == 0


def is_repo(path: Path) -> bool:
    """`path` is the top of its own git repo. An uninitialised submodule folder is not: git there
    would act on the workspace around it."""
    if not path.is_dir():
        return False
    proc = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.returncode == 0 and Path(proc.stdout.strip()).resolve() == path.resolve()


def current_branch(repo: Path) -> str:
    return git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()


def has_tracked_changes(repo: Path) -> bool:
    return bool(git(repo, "status", "--porcelain", "--untracked-files=no").strip())


def branch_exists(repo: Path, branch: str) -> bool:
    return ok(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")


def has_ref(repo: Path, branch: str) -> bool:
    """The branch exists locally or on origin."""
    return branch_exists(repo, branch) or ok(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}")


def has_origin(repo: Path) -> bool:
    return ok(repo, "remote", "get-url", "origin")


def resolve_commit(repo: Path, ref: str) -> str:
    for candidate in (ref, f"origin/{ref}"):
        if ok(repo, "rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}"):
            return git(repo, "rev-parse", f"{candidate}^{{commit}}").strip()
    raise FactoryError(f"base branch '{ref}' not found in {repo.name}")


def head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").strip()


def changed_files(repo: Path, base: str) -> list[str]:
    """Files that differ from `base` in the working tree, plus untracked files."""
    tracked = git(repo, "diff", "--name-only", "-z", base).split("\0")
    untracked = git(repo, "ls-files", "--others", "--exclude-standard", "-z").split("\0")
    return sorted({p for p in tracked + untracked if p})


def added_lines(repo: Path, base: str) -> list[tuple[str, str]]:
    """(file, line) for every line added since `base`, including whole untracked files."""
    out: list[tuple[str, str]] = []
    current = ""
    for line in git(repo, "diff", "-U0", "--no-color", "--no-ext-diff", base).splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("+") and current:
            out.append((current, line[1:]))
    for rel in git(repo, "ls-files", "--others", "--exclude-standard", "-z").split("\0"):
        if not rel:
            continue
        try:
            text = (repo / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        out.extend((rel, ln) for ln in text.splitlines())
    return out


def commits_ahead(repo: Path, base: str, branch: str) -> int:
    return int(git(repo, "rev-list", "--count", f"{base}..{branch}").strip() or 0)


def is_merged(repo: Path, branch: str, into: str) -> bool:
    target = resolve_commit(repo, into)
    return ok(repo, "merge-base", "--is-ancestor", branch, target)


def user_name(repo: Path) -> str:
    return git(repo, "config", "user.name", check=False).strip() or "unknown"


def untracked(repo: Path) -> list[str]:
    """Untracked files that aren't ignored."""
    return [p for p in git(repo, "ls-files", "--others", "--exclude-standard", "-z").split("\0") if p]


def snapshot(repo: Path, *pathspec: str) -> str:
    """A tree object of the working tree as it is now: tracked and untracked files, ignored ones left out.
    Built in a throwaway index, so the repo's own index and staging are untouched. The index starts from HEAD, so an
    unchanged file keeps its recorded mode and line endings where the repo's core.fileMode or core.autocrlf would
    otherwise record it differently (on Windows: an executable bit lost, CRLF normalised). With `pathspec`, only those
    paths are taken from the working tree; everything else stays as in HEAD."""
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
        start = [["read-tree", "HEAD"]] if ok(repo, "rev-parse", "--verify", "--quiet", "HEAD") else []
        for args in (*start, ["add", "-A", "--", *(pathspec or (".",))], ["write-tree"]):
            proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
            if proc.returncode != 0:
                raise FactoryError(f"git {args[0]} failed in {repo.name}: {proc.stderr.strip()[:300]}")
    return proc.stdout.strip()


def patch(repo: Path, start: str, end: str, *pathspec: str) -> str:
    """A unified diff between two commits or trees (see snapshot), with file names as they are, not octal-quoted, so a
    Review Lens can name them in its Checked list (v2.27)."""
    return git(repo, "-c", "core.quotePath=false", "diff", "--no-color", "--no-ext-diff", "--no-renames", start, end, "--", *pathspec)


def line_counts(repo: Path, start: str, end: str, *pathspec: str) -> dict[str, int]:
    """Changed lines (added + deleted) per file between two commits or trees; binary files count 0."""
    counts: dict[str, int] = {}
    for entry in git(repo, "diff", "--numstat", "--no-renames", "-z", start, end, "--", *pathspec).split("\0"):
        if not entry:
            continue  # -z: one "<added>\t<deleted>\t<path>" per entry, the path unquoted
        added, deleted, rel = entry.split("\t", 2)
        counts[rel] = (int(added) if added.isdigit() else 0) + (int(deleted) if deleted.isdigit() else 0)
    return counts
