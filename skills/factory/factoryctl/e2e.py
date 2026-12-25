"""The End-to-End Suite (v2.12, ADR-0016): the API and UI tests at the top of the Factory Workspace, under tests/,
which exercise the Apps from outside. App unit tests stay in their repos. Here: what the Intent changed under
tests/, the Test levels design chose per Edge-Case Matrix row, and the coverage report for QA."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable

from . import gitutil, intentbranch
from .config import Config, e2e_configured
from .trail import WORKSPACE, Trail, _parse_matrix, section_table
from .util import FactoryError, path_matches, read_json, safe_relative, url_path
from .workspace import manifest_branch

SUITE_DIR = "tests"
LEVELS = ("unit", "api", "ui")
LEVEL_LABELS = {"unit": "Unit", "api": "API", "ui": "UI"}
LEVEL_ARTICLES = {"unit": "a Unit", "api": "an API", "ui": "a UI"}
LEVEL_DIRS = {"api": "tests/api/", "ui": "tests/ui/"}
PRIORITIES = ("P0", "P1", "P2", "P3")
TEST_LEVELS = "Test levels"


# --- what the Intent changed in the workspace -----------------------------------------------------------------------

def base_sha(cfg: Config) -> str:
    """Where the Intent's own suite changes start: the merge-base of the Intent Branch and the workspace's Base
    Branch, so tests other Intents merged since don't count. "" when the workspace has no git history to compare."""
    if not intentbranch.active(cfg) or not gitutil.ok(cfg.root, "rev-parse", "--verify", "--quiet", "HEAD"):
        return ""
    try:
        start = intentbranch.start_point(cfg, fetch=False)
    except FactoryError:
        return ""
    return gitutil.git(cfg.root, "merge-base", "HEAD", start, check=False).strip()


def changed_files(cfg: Config) -> list[str]:
    """Files under tests/ that differ from base_sha in the working tree, plus untracked ones. Only tests/: the
    workspace's own files (factory.toml, the trails, the App submodules) are not the Intent's scope."""
    if not intentbranch.active(cfg):
        return []
    base = base_sha(cfg)
    tracked = gitutil.git(cfg.root, "diff", "--name-only", "-z", base, "--", SUITE_DIR).split("\0") if base else []
    untracked = gitutil.git(cfg.root, "ls-files", "--others", "--exclude-standard", "-z", "--", SUITE_DIR).split("\0")
    return sorted({p for p in tracked + untracked if p})


def added_lines(cfg: Config) -> list[tuple[str, str]]:
    """(file, line) for every line added under tests/ since base_sha, whole untracked files included."""
    if not intentbranch.active(cfg):
        return []
    out: list[tuple[str, str]] = []
    base = base_sha(cfg)
    if base:
        current = ""
        for line in gitutil.git(cfg.root, "diff", "-U0", "--no-color", "--no-ext-diff", base, "--",
                                SUITE_DIR).splitlines():
            if line.startswith("+++ "):
                current = line[6:] if line.startswith("+++ b/") else ""
            elif line.startswith("+") and current:
                out.append((current, line[1:]))
    for rel in gitutil.git(cfg.root, "ls-files", "--others", "--exclude-standard", "-z", "--", SUITE_DIR).split("\0"):
        if not rel:
            continue
        try:
            text = (cfg.root / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        out.extend((rel, ln) for ln in text.splitlines())
    return out


# --- plan.json "workspace" and solution.md '## Test levels' --------------------------------------------------------

def workspace_paths(plan: dict[str, Any]) -> list[str]:
    entry = plan.get(WORKSPACE)
    return list(entry.get("paths", [])) if isinstance(entry, dict) else []


def workspace_problems(t: Trail, plan: dict[str, Any]) -> list[str]:
    """plan.json's optional "workspace": {"paths": [...]}: the suite files the Intent may change, under tests/."""
    if WORKSPACE not in plan:
        return []
    entry = plan[WORKSPACE]
    if not e2e_configured(t.cfg):
        return ["plan.json has a 'workspace' entry, but factory.toml has no [e2e]: the End-to-End Suite is set up "
                "with /factory init first"]
    if not isinstance(entry, dict) or set(entry) - {"paths"}:
        return ["plan.json 'workspace' must be {\"paths\": [...]}: globs under tests/"]
    paths = entry.get("paths")
    if not (isinstance(paths, list) and paths and all(isinstance(p, str) and safe_relative(p) for p in paths)):
        return ["plan.json 'workspace' needs 'paths': relative globs under tests/"]
    return [f"plan.json 'workspace' path {p!r} is outside tests/: the factory changes only the End-to-End Suite "
            "in the workspace" for p in paths if not p.startswith(f"{SUITE_DIR}/")]


def test_levels(t: Trail) -> dict[str, dict[str, str]] | None:
    """EC-n -> {level, priority, why} from solution.md '## Test levels', or None when it has no such table."""
    rows = section_table(t.file("solution.md"), TEST_LEVELS, ("ec", "ec-n"))
    if rows is None:
        return None
    return {r["_first"]: {"level": r.get("level", "").strip().lower(), "priority": r.get("priority", "").strip().upper(),
                          "why": r.get("why", "").strip()} for r in rows}


def approved_without_levels(t: Trail) -> bool:
    """The DEV approved this solution before [e2e] reached the workspace: it has no '## Test levels', and adding one
    in build would change locked content. It is checked as before until the design is redone."""
    state = t.load()
    approved = state.get("content_fingerprint")
    return bool(approved) and f"solution.md {TEST_LEVELS}" not in approved and Trail.content_locked(state)


def level_problems(t: Trail, plan: dict[str, Any]) -> list[str]:
    """'## Test levels' (v2.12): with [e2e], design picks each Edge-Case Matrix row's lowest test level that proves it,
    and its priority (references/test-design.md); API and UI rows get workspace Development Tasks that write them."""
    levels = test_levels(t)
    configured = e2e_configured(t.cfg)
    if levels is None:
        if configured and not approved_without_levels(t):
            return ["solution.md needs '## Test levels' (| EC | Level | Priority | Why |): [e2e] is configured, so "
                    "design picks each Edge-Case Matrix row's test level and priority (references/test-design.md)"]
        return []
    rows, problems = _parse_matrix(t)
    if problems:
        return []  # the matrix check reports it
    ecs = [r["ec"] for r in rows]
    e2e = t.cfg.data["e2e"]
    out = [f"Test levels names {ec}, which is not an Edge-Case Matrix row" for ec in levels if ec not in ecs]
    named = [r["_first"] for r in section_table(t.file("solution.md"), TEST_LEVELS, ("ec", "ec-n")) or []]
    out += [f"Test levels has {ec} more than once: give each Edge-Case Matrix row one level"
            for ec in sorted({ec for ec in named if named.count(ec) > 1})]
    for ec in ecs:
        row = levels.get(ec)
        if row is None:
            out.append(f"{ec} has no row in '## Test levels'")
            continue
        if row["level"] not in LEVELS:
            out.append(f"{ec} test level {row['level']!r} must be Unit, API or UI")
            continue
        if row["priority"] not in PRIORITIES:
            out.append(f"{ec} priority {row['priority']!r} must be P0, P1, P2 or P3")
        if not row["why"]:
            out.append(f"{ec} needs a reason in the Why column: why this level is the lowest that proves it")
        if row["level"] in LEVEL_DIRS and not e2e[row["level"]]:
            out.append(f"{ec} is {LEVEL_ARTICLES[row['level']]} test, but factory.toml [e2e] has no "
                       f"{row['level']} command to run it")
        if row["priority"] == "P0" and row["level"] == "unit" and configured:
            out.append(f"{ec} is P0: a P0 case is also proven from outside, at API or UI level")
    wanted = {row["level"] for ec, row in levels.items() if ec in ecs and row["level"] in LEVEL_DIRS}
    if not wanted and t.load().get("backfill"):
        out.append("a Test Backfill writes End-to-End Suite tests: Test levels needs at least one API or UI row")
    if wanted and WORKSPACE not in plan:
        out.append("Test levels has API or UI rows, so plan.json needs 'workspace': {\"paths\": [\"tests/...\"]} and "
                   "Development Tasks that write them")
    tasks = [x for x in plan.get("tasks", []) if isinstance(x, dict) and WORKSPACE in (x.get("repos") or [])]
    for level in sorted(wanted):
        if not any(str(f).startswith(LEVEL_DIRS[level]) for x in tasks for f in x.get("files") or []):
            out.append(f"Test levels has {LEVEL_LABELS[level]} rows, but no Development Task on 'workspace' "
                       f"changes files under {LEVEL_DIRS[level]}")
    return out


def coverage_level_problems(t: Trail) -> list[str]:
    """Each API or UI row of '## Test levels' is covered by a test where its level lives: tests/api/ or tests/ui/
    of the workspace. Older solutions without the section are checked as before."""
    levels = test_levels(t)
    cover = read_json(t.file("coverage.json"))
    if not levels or not isinstance(cover, dict):
        return []
    problems = []
    for ec, row in levels.items():
        where = LEVEL_DIRS.get(row["level"])
        entries = cover.get(ec) or []
        entries = entries if isinstance(entries, list) else [entries]
        if where and not any(isinstance(e, dict) and e.get("repo") == WORKSPACE and str(e.get("file", "")).startswith(where)
                             for e in entries):
            problems.append(f"{ec} is {LEVEL_ARTICLES[row['level']]} test in '## Test levels', but coverage.json "
                            f"has no test for it under workspace {where}")
    return problems


# --- the coverage report for QA ------------------------------------------------------------------------------------

def kind_of(repo: str, rel: str) -> str:
    """Unit, API or UI, from where a test lives: an App repo holds unit tests, the workspace the End-to-End Suite."""
    if repo != WORKSPACE:
        return "unit"
    return next((level for level, where in LEVEL_DIRS.items() if rel.startswith(where)), "api")


GITHUB_RE = re.compile(r"^(?:git@github\.com:|ssh://git@github\.com/|https://github\.com/)([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")


def _github(repo_dir: Path) -> tuple[str, str] | None:
    if not gitutil.has_origin(repo_dir):
        return None
    m = GITHUB_RE.match(gitutil.git(repo_dir, "remote", "get-url", "origin", check=False).strip())
    return (m.group(1), m.group(2)) if m else None


def _line_of(path: Path, test: str) -> int:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return 0
    pattern = re.compile(r"(?<!\w)" + re.escape(test) + r"(?!\w)")
    return next((i for i, line in enumerate(lines, 1) if pattern.search(line)), 0)


def _cell(text: str, *also: str) -> str:
    """Text for one table cell. The matrix cells lost their code marks, so `PAY-<date>` must not read as a tag."""
    for ch in ("|", "<", ">", *also):
        text = text.replace(ch, "\\" + ch)
    return text.replace("\n", " ").strip()


def linker(cfg: Config, branch_of: Callable[[str], str] | None = None) -> Callable[[str, str, str], str]:
    """A cell for one test: linked to its file and line on its repo's Base Branch on GitHub, else plain text."""
    origins: dict[str, tuple[tuple[str, str] | None, str]] = {}

    def link(repo: str, rel: str, test: str) -> str:
        root = cfg.root if repo == WORKSPACE else cfg.repo_path(repo)
        if repo not in origins:
            try:
                branch = intentbranch.base(cfg) if repo == WORKSPACE else (
                    (branch_of(repo) if branch_of else "") or manifest_branch(cfg, repo))
            except FactoryError:  # a repo that isn't a submodule (any more) still gets a plain cell
                branch = ""
            origins[repo] = (_github(root) if root.is_dir() and branch else None, branch)
        gh, branch = origins[repo]
        if not gh:
            return _cell(f"{repo} · {rel} · {test}")
        line = _line_of(root / rel, test)
        url = (f"https://github.com/{gh[0]}/{gh[1]}/blob/{url_path(branch)}/{url_path(rel)}"
               + (f"#L{line}" if line else ""))
        return f"[{_cell(f'{rel} · {test}', '[', ']')}]({url})"
    return link


def table(rows: list[dict[str, Any]], link: Callable[[str, str, str], str],
          extra: Callable[[str, str], list[str]] | None = None,
          replaced: Callable[[str], str] | None = None) -> str:
    """The coverage table of report rows. `extra(ec, kind)` adds cells to a kind's column, such as the tests a
    later Test Backfill added for the row; a Covers column shows when a row covers an earlier Intent's, and a
    Supersedes column when a row replaces one (v2.14). `replaced(ec)`: the row that superseded this one, whose
    tests then aren't listed: they prove behaviour that no longer holds."""
    columns = [(key, title) for key, title in (("covers", "Covers"), ("supersedes", "Supersedes"))
               if any(r.get(key) for r in rows)]
    head = "| EC | Case | Level | Priority | Unit | API | UI |" + "".join(f" {title} |" for _, title in columns)
    lines = [head, "|---|---|---|---|---|---|---|" + "---|" * len(columns)]
    for row in rows:
        by = replaced(row["ec"]) if replaced else ""
        cells = ["—" if by else "; ".join([link(e["repo"], e["file"], e["test"]) for e in row[k]]
                                          + (extra(row["ec"], k) if extra else [])) or "—" for k in LEVELS]
        case = _cell(row["case"]) + (f" **Superseded by {by}**" if by else "")
        named = [", ".join(f"{i}/{ec}" for i, ec in row.get(key) or []) or "—" for key, _ in columns]
        lines.append(f"| {row['ec']} | {case} | {LEVEL_LABELS.get(row['level'], '—')} | "
                     f"{row['priority'] or '—'} | " + " | ".join(cells) + " |" + "".join(f" {n} |" for n in named))
    return "\n".join(lines)


def report(t: Trail) -> dict[str, Any]:
    """Per Edge-Case Matrix row, its test level and priority and the tests that cover it, by kind (Unit, API, UI),
    each linked to the file on its Base Branch on GitHub (where it lands once the PRs merge). A Test Backfill's
    rows also name the earlier Intents' rows they cover (v2.13)."""
    from . import backfill  # backfill reads the trail and the workspace; e2e is imported by both
    rows, problems = _parse_matrix(t)
    if problems:
        raise FactoryError(f"{t.id}: " + "; ".join(problems))
    cover = read_json(t.file("coverage.json"))
    if not isinstance(cover, dict):
        raise FactoryError(f"{t.id}: coverage.json is missing; build writes it (each EC-n to the tests that cover it)")
    levels = test_levels(t) or {}
    state = t.load()
    covers = backfill.covers(t) if backfill.is_backfill(state) else {}
    from .supersede import named
    replaces = named(t)  # v2.14
    out_rows = []
    for row in rows:
        ec = row["ec"]
        entries = cover.get(ec) or []
        entries = [e for e in (entries if isinstance(entries, list) else [entries])
                   if isinstance(e, dict) and all(e.get(k) for k in ("repo", "file", "test"))]
        by_kind: dict[str, list[dict[str, str]]] = {k: [] for k in LEVELS}
        for e in entries:
            by_kind[kind_of(e["repo"], e["file"])].append({"repo": e["repo"], "file": e["file"], "test": e["test"]})
        lv = levels.get(ec, {})
        case = f"Given {row.get('given', '')}, when {row.get('when', '')}, then {row.get('then', '')}"
        out_rows.append({"ec": ec, "case": case, "level": lv.get("level", ""), "priority": lv.get("priority", ""),
                         **by_kind, **({"covers": [list(c) for c in covers[ec]]} if covers.get(ec) else {}),
                         **({"supersedes": [list(c) for c in replaces[ec]]} if replaces.get(ec) else {})})
    link = linker(t.cfg, lambda repo: state["repos"].get(repo, {}).get("base_branch", ""))
    missing = [r["ec"] for r in out_rows if not any(r[k] for k in LEVELS)]
    return {"markdown": table(out_rows, link), "rows": out_rows, "uncovered": missing}


SETUP_MARK = ".software-factory/cache/e2e-setup.json"  # this machine's, gitignored like the KB caches


def setup_fingerprint(cfg: Config) -> str:
    """The [e2e] setup commands and the suite's dependency manifests under tests/ (package.json, package-lock.json
    and the like): when either changes, the dependencies have to be installed again."""
    names = set(cfg.gate_rules()["dependency_manifests"])
    tracked = gitutil.git(cfg.root, "ls-files", "--", SUITE_DIR, check=False).splitlines()
    digest = hashlib.sha256(json.dumps(cfg.data["e2e"]["setup"]).encode())
    for rel in sorted(r for r in tracked if Path(r).name in names and "node_modules/" not in r):
        path = cfg.root / rel
        digest.update(rel.encode() + b"\0" + (path.read_bytes() if path.is_file() else b""))
    return digest.hexdigest()


def setup_state(cfg: Config) -> str:
    """'none' without [e2e] setup; else 'ok', 'never' (not run on this machine) or 'stale' (the manifests or the
    commands changed since it ran)."""
    if not cfg.data["e2e"]["setup"]:
        return "none"
    mark = read_json(cfg.root / SETUP_MARK)
    if not isinstance(mark, dict):
        return "never"
    return "ok" if mark.get("fingerprint") == setup_fingerprint(cfg) else "stale"


def suite_steps(cfg: Config) -> list[tuple[str, list[str]]]:
    """The [e2e] commands in the order the gate runs them; stop is run last, whatever happened before it."""
    e2e = cfg.data["e2e"]
    return [(step, e2e[step]) for step in ("start", "api", "ui", "stop") if e2e[step]]


def repeats(cfg: Config) -> dict[str, list[str]]:
    """The levels whose tests this Intent changed, each with those files that are still there (v2.28, ADR-0029):
    what runs a second time, to catch a test that passes only sometimes or only on fresh data."""
    changed = [rel for rel in changed_files(cfg) if (cfg.root / rel).is_file()]
    found = {level: [rel for rel in changed if rel.startswith(where)] for level, where in LEVEL_DIRS.items()}
    return {level: files for level, files in found.items() if files and cfg.data["e2e"][level]}


def in_scope(rel: str, plan: dict[str, Any]) -> bool:
    return path_matches(rel, workspace_paths(plan))
