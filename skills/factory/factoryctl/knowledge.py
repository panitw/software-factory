"""The Tech Gov KB's skills: list what the Skill Marketplace offers, and install the skills `[knowledge] tech_gov`
names (v2.9). Installing runs `npx skills add`, built here as an argv array from validated config, never a shell."""
from __future__ import annotations

import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

from . import config as cfgmod
from .util import ConfigError, FactoryError

MARKETPLACE_FILE = Path(__file__).resolve().parent.parent / "references" / "skill-marketplace.toml"

# A source `npx skills add` can take, and nothing it could read as a flag: owner/repo on GitHub, a GitHub repo
# URL, or a git URL (ending in .git, or git@). Any other link, such as a wiki page, stays instructions for the DEV.
GITHUB_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$")
URL_RE = re.compile(r"^(https://[^\s]+\.git|git@[^\s]+|https://github\.com/[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*/?)$")
SKILL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
INSTALL_TIMEOUT = 600


def marketplace() -> dict[str, Any]:
    data = tomllib.loads(MARKETPLACE_FILE.read_text(encoding="utf-8"))
    return {"source": data["source"], "recommended": list(data.get("recommended", []))}


def installable(source: Any) -> bool:
    """A source the helper installs from by itself; any other text is instructions for the DEV."""
    return isinstance(source, str) and bool(GITHUB_RE.match(source) or URL_RE.match(source))


def fix_hint(entry: dict[str, Any]) -> str:
    """What preflight and config check tell the DEV to do about a Tech Gov skill the agent doesn't have."""
    source = entry.get("source", "")
    if installable(source):
        return f"run /factory init to install the '{entry['name']}' skill from {source}"
    return f"install the '{entry['name']}' skill in your agent" + (f", from {source}" if source else "")


# Where `npx skills add -p` puts a skill in the workspace, so a clone of the workspace has it (v2.11).
WORKSPACE_SKILL_DIRS = (".agents/skills", ".claude/skills")


def in_workspace(cfg: cfgmod.Config, name: str) -> bool:
    """Whether the skill is installed in the workspace itself, not only somewhere the DEV's agent finds it."""
    return any((cfg.root / d / name / "SKILL.md").is_file() for d in WORKSPACE_SKILL_DIRS)


def install_command(source: str, names: list[str]) -> list[str]:
    argv = ["npx", "skills", "add", source]
    for name in names:
        argv += ["-s", name]
    return argv + ["-p", "-y"]


def _clone_url(source: str) -> str:
    return source if URL_RE.match(source) else f"https://github.com/{source}.git"


def _skill_meta(text: str) -> dict[str, str]:
    """`name` and `description` from a SKILL.md's front matter. Reads folded (`>`) and literal (`|`) values too,
    and is lenient where strict YAML isn't: a description holding `: ` is still read."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    meta: dict[str, str] = {}
    key = ""
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if key and line[:1] in (" ", "\t"):
            meta[key] = (meta[key] + " " + line.strip()).strip()
            continue
        name, sep, value = line.partition(":")
        if not sep or name.startswith((" ", "#")):
            key = ""
            continue
        key = name.strip()
        value = value.strip()
        if value in (">", "|", ">-", "|-", ">+", "|+"):
            value = ""
        elif len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        meta[key] = value
    return {k: meta[k] for k in ("name", "description") if k in meta}


def available(cfg: cfgmod.Config, source: str | None = None, refresh: bool = False) -> dict[str, Any]:
    """The skills a marketplace offers, read from its `skills/<name>/SKILL.md` files in a shallow clone. When it
    can't be read, only the bundled recommended skills, with a note."""
    market = marketplace()
    source = source or market["source"]
    if not source:  # none is bundled: the DEV names the organisation's, if it has one
        return {"source": "", "live": False, "skills": [],
                "note": "no Skill Marketplace is bundled: give your organisation's with --source, as owner/repo or a "
                        "git URL"}
    if not installable(source):
        raise FactoryError(f"'{source}' is not a skill source the factory can read: give owner/repo or a git URL")
    recommended = market["recommended"] if source == market["source"] else []
    configured = {e["name"] for e in cfg.get("knowledge", "tech_gov") if e["kind"] == "skill"}
    skills: list[dict[str, Any]] = []
    note = ""
    try:
        root = cfgmod.resolve_location(cfg, {"kind": "git", "url": _clone_url(source)}, refresh)
        for path in sorted((root / "skills").glob("*/SKILL.md")):
            meta = _skill_meta(path.read_text(encoding="utf-8", errors="replace"))
            skills.append({"name": meta.get("name") or path.parent.name, "description": meta.get("description", "")})
        live = True
    except ConfigError as exc:
        live = False
        note = (f"couldn't read {source}, so only the recommended skills are listed: {exc}. Check you can clone it "
                "with git, then run this again with --refresh")
        skills = [{"name": n, "description": ""} for n in recommended]
    for skill in skills:
        skill["recommended"] = skill["name"] in recommended
        skill["in_tech_gov"] = skill["name"] in configured
    skills.sort(key=lambda s: (not s["recommended"], s["name"]))
    return {"source": source, "live": live, "note": note, "skills": skills}


def _tail(text: str, limit: int = 800) -> str:
    lines = [ANSI_RE.sub("", ln).strip(" │") for ln in text.splitlines()]
    lines = [ln for ln in lines if ln and "Cloning repository" not in ln]
    return "\n".join(lines)[-limit:]


def install(cfg: cfgmod.Config, names: list[str]) -> dict[str, Any]:
    """Install the named Tech Gov skills into the workspace with `npx skills add -p`, one run per source. Each name
    must be a skill entry in `[knowledge] tech_gov`, so factory.toml stays the one record of what is installed."""
    if not names:
        raise FactoryError("name the Tech Gov skills to install")
    entries = {e["name"]: e for e in cfg.get("knowledge", "tech_gov") if e["kind"] == "skill"}
    unknown = [n for n in names if n not in entries]
    if unknown:
        raise FactoryError(f"not a skill entry in [knowledge] tech_gov: {', '.join(unknown)}. Add each one to "
                           "factory.toml first")
    bad = [n for n in names if not SKILL_NAME_RE.match(n)]
    if bad:
        raise FactoryError(f"not a skill name the factory can install: {', '.join(bad)}")
    by_source: dict[str, list[str]] = {}
    manual: list[dict[str, str]] = []
    for name in dict.fromkeys(names):
        source = entries[name].get("source", "")
        if installable(source):
            by_source.setdefault(source, []).append(name)
        else:
            manual.append({"name": name, "fix": fix_hint(entries[name])})
    installed: list[str] = []
    failed: list[dict[str, Any]] = []
    for source, group in by_source.items():
        argv = install_command(source, group)
        error = run_npx(cfg, argv)
        if error:
            failed.append({"source": source, "skills": group, "command": argv, "error": error})
        else:
            installed += group
    return {"installed": installed, "failed": failed, "manual": manual, "_exit": 1 if failed else 0}


def run_npx(cfg: cfgmod.Config, argv: list[str]) -> str:
    """Run an `npx skills` argv in the workspace, with no input. Returns "" on success, else what went wrong."""
    npx = shutil.which("npx")
    if not npx:
        return "npx was not found: install Node.js, or run the command yourself"
    try:
        proc = subprocess.run([npx, *argv[1:]], cwd=cfg.root, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=INSTALL_TIMEOUT)
    except subprocess.TimeoutExpired:
        return f"timed out after {INSTALL_TIMEOUT}s"
    if proc.returncode != 0:
        return _tail(proc.stdout + "\n" + proc.stderr) or f"exit {proc.returncode}"
    return ""
