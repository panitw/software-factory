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
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")


def secret_matches(cfg: "Config", folders: list[Path]) -> list[str]:
    """'<file> matches secret pattern #n' for every trail file that still holds a secret; never the text."""
    patterns = [re.compile(p) for p in cfg.gate_rules()["secret_patterns"]]
    found = []
    for folder in folders:
        for path in [folder] if folder.is_file() else sorted(p for p in folder.rglob("*") if p.is_file()):
            if (folder / "state.json").is_file() and path.relative_to(folder).parts[0] == "proofs":
                continue  # Proof files are never committed (ADR-0026); their text was cleaned when recorded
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
    from .paths import trail_dir

    folders = [trail_dir(cfg, i) for i in ids if trail_dir(cfg, i).is_dir()]
    commit_paths(cfg, folders, message)


def committable(cfg: "Config", paths: list[Path]) -> list[Path]:
    """The files among `paths` that the workspace repo can hold: inside the workspace and not gitignored. Publish
    commits the local SDS pages and the Delivery Record it writes only then (v2.15)."""
    root = cfg.root.resolve()
    out = []
    for p in paths:
        try:
            rel = p.resolve().relative_to(root).as_posix()
        except ValueError:
            continue
        if gitutil.is_repo(root) and _git(root, "check-ignore", "-q", rel).returncode != 0:
            out.append(cfg.root / rel)  # under cfg.root as given, as commit_paths takes it
    return out


def commit_paths(cfg: "Config", paths: list[Path], message: str) -> None:
    """Commit these workspace files and folders (Intent Trails, SDS ledgers), and nothing else."""
    root = cfg.root
    if not gitutil.is_repo(root):
        return
    # a tracked file that is gone is committed as deleted (v2.16: the ledger moved from technical-record/ to sds/)
    paths = [p for p in paths if p.exists() or _git(root, "ls-files", "--error-unmatch", "--",
                                                    p.relative_to(root).as_posix()).returncode == 0]
    if not paths or not message:
        return
    rels = [p.relative_to(root).as_posix() for p in paths]
    ignored = [r for r in rels if _git(root, "check-ignore", "-q", r + ("/" if (root / r).is_dir() else "")).returncode == 0]
    if ignored:
        WARNINGS.append(f"not committed: {', '.join(ignored)} is gitignored by an older factory block in "
                        ".gitignore; run /factory init (factoryctl workspace init) to commit Intent Trails")
        return
    try:
        secrets = secret_matches(cfg, paths)
    except FactoryError as exc:
        WARNINGS.append(f"not committed: cannot read the Gate Rules' secret patterns ({exc})")
        return
    if secrets:
        WARNINGS.append("not committed, because a file holds a secret: " + "; ".join(secrets) +
                        ". Remove it; the next transition commits it")
        return
    # a trail's attachments never go into git (ADR-0011), even before /factory init adds the v2.18 .gitignore lines;
    # ones a team committed earlier stay tracked and move with their trail
    # and neither do its Proof files (v2.24, ADR-0026): proofs.json has their hashes
    # git add refuses an exclude that names an ignored folder, so one .gitignore already covers isn't named (v2.24)
    kept_out = [f"{r}/{name}" for r in rels if (root / r / "state.json").is_file() for name in ("attachments", "proofs")]
    rels += [f":(exclude){k}" for k in kept_out if _git(root, "check-ignore", "-q", k + "/").returncode != 0]
    added = _git(root, "add", "-A", "--", *rels)
    if added.returncode != 0:
        WARNINGS.append(f"not committed: git add failed: {added.stderr.strip()[:300]}")
        return
    if _git(root, "diff", "--cached", "--quiet", "--", *rels).returncode == 0:
        return  # nothing new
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
