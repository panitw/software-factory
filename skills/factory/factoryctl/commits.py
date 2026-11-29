"""Committing Intent Trails to the Factory Workspace repo (ADR-0006): one local commit per transition,
never a push, and never a file that matches a secret pattern."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from . import gitutil
from .util import FactoryError

if TYPE_CHECKING:
    from .config import Config

# Warnings from commits made during this command, reported by the CLI after the command's own output.
WARNINGS: list[str] = []


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def secret_matches(cfg: "Config", folders: list[Path]) -> list[str]:
    """'<file> matches secret pattern #n' for every trail file that still holds a secret; never the text."""
    patterns = [re.compile(p) for p in cfg.gate_rules()["secret_patterns"]]
    found = []
    for folder in folders:
        for path in sorted(p for p in folder.rglob("*") if p.is_file()):
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for idx, pattern in enumerate(patterns):
                if pattern.search(text):
                    found.append(f"{path.relative_to(cfg.root).as_posix()} matches secret pattern #{idx + 1}")
                    break
    return found


def commit_trails(cfg: "Config", ids: list[str], message: str) -> None:
    """Commit the trails of `ids` in the workspace repo, leaving anything else staged as it was."""
    root = cfg.root
    if not gitutil.is_repo(root):
        return
    folders = [cfg.factory_dir / "intents" / i for i in ids if (cfg.factory_dir / "intents" / i).is_dir()]
    if not folders:
        return
    rels = [f.relative_to(root).as_posix() for f in folders]
    ignored = [r for r in rels if _git(root, "check-ignore", "-q", r + "/").returncode == 0]
    if ignored:
        WARNINGS.append(f"not committed: {', '.join(ignored)} is gitignored by an older factory block in "
                        ".gitignore; run /factory init (factoryctl workspace init) to commit Intent Trails")
        return
    try:
        secrets = secret_matches(cfg, folders)
    except FactoryError as exc:
        WARNINGS.append(f"not committed: cannot read the Gate Rules' secret patterns ({exc})")
        return
    if secrets:
        WARNINGS.append("not committed, because a trail file holds a secret: " + "; ".join(secrets) +
                        ". Remove it; the next transition commits the trail")
        return
    added = _git(root, "add", "-A", "--", *rels)
    if added.returncode != 0:
        WARNINGS.append(f"not committed: git add failed: {added.stderr.strip()[:300]}")
        return
    if _git(root, "diff", "--cached", "--quiet", "--", *rels).returncode == 0:
        return  # nothing new in the trail
    done = _git(root, "commit", "--quiet", "--only", "-m", message, "--", *rels)
    if done.returncode != 0:
        WARNINGS.append(f"not committed: git commit failed: {(done.stderr or done.stdout).strip()[:300]}")


def unpushed(cfg: "Config") -> int | None:
    """Trail commits on the workspace branch that its upstream doesn't have; None without an upstream."""
    if not gitutil.is_repo(cfg.root) or _git(cfg.root, "rev-parse", "--verify", "--quiet", "@{u}").returncode != 0:
        return None
    rel = cfg.factory_dir.relative_to(cfg.root).as_posix() + "/intents"
    out = _git(cfg.root, "rev-list", "--count", "@{u}..HEAD", "--", rel)
    return int(out.stdout.strip() or 0) if out.returncode == 0 else None


def unpushed_note(count: int | None) -> str:
    if not count:
        return ""
    noun = "commit is" if count == 1 else "commits are"
    return f"\n! {count} Intent Trail {noun} not pushed: push the workspace so teammates see them"
