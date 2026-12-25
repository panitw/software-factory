"""Superseded rows (v2.14, ADR-0018). A later Intent changes behaviour an earlier published Intent specified: a row of
its Edge-Case Matrix names, in a last `Supersedes` column, the earlier rows whose outcome it replaces, such as
`PAY-1/EC-3`. The earlier trail stays as it was delivered; the Test Coverage page shows the earlier row as superseded,
and the Quality Gate lets this Intent remove an earlier Intent's test only when every row the test proves is superseded."""
from __future__ import annotations

import re
from typing import Any

from . import gitutil
from .config import Config
from .trail import WORKSPACE, Trail, _parse_matrix, all_intents, repo_root
from .util import read_json

ROW_RE = re.compile(r"([A-Z][A-Z0-9]*-\d+(?:\.\d+)*)/(EC-\d+)")
Row = tuple[str, str]  # (Intent, EC-n)


def named(t: Trail) -> dict[str, list[Row]]:
    """EC-n -> the earlier Intents' rows it supersedes, from the Supersedes column."""
    rows, problems = _parse_matrix(t)
    if problems:
        return {}
    return {row["ec"]: ROW_RE.findall(row.get("supersedes", "")) for row in rows if row.get("supersedes")}


def _published(cfg: Config) -> dict[str, dict[str, Any]]:
    return {s["id"]: s for s in all_intents(cfg) if s["state"] == "published"}


def superseded(cfg: Config, skip: str = "", published: dict[str, dict[str, Any]] | None = None) -> dict[Row, Row]:
    """Every row a published Intent (other than `skip`) supersedes -> the row that replaced it."""
    out: dict[Row, Row] = {}
    for iid in sorted(published if published is not None else _published(cfg)):
        if iid == skip:
            continue
        for ec, rows in named(Trail(cfg, iid)).items():
            for row in rows:
                out.setdefault(row, (iid, ec))
    return out


def _apps(t: Trail, state: dict[str, Any]) -> set[str] | None:
    """The Apps this Intent changes or tests, once its plan says so; None before then."""
    from .backfill import plan_apps
    if state.get("backfill"):
        return set(plan_apps(t)) or None
    plan = read_json(t.file("plan.json"))
    repos = plan.get("repos") if isinstance(plan, dict) else None
    if not isinstance(repos, list):
        return None
    return {t.cfg.app_of(r["name"]) for r in repos if isinstance(r, dict) and r.get("name") in t.cfg.repos} or None


def matrix_problems(t: Trail, state: dict[str, Any]) -> list[str]:
    """Each Supersedes names current rows of published Intents of the same Apps, from a row whose outcome the
    Source Issue or an answer gave. A Bug fixes the code to its rows, so it supersedes none, unless it is a Test
    Backfill, where only an answer may (the App changed before v2.14 without a record)."""
    rows, problems = _parse_matrix(t)
    if problems or not any(r.get("supersedes") for r in rows):
        return []
    from .backfill import apps_of
    published = _published(t.cfg)
    taken = superseded(t.cfg, skip=t.id, published=published)
    apps = _apps(t, state)
    backfill = bool(state.get("backfill"))
    out = []
    for row in rows:
        text, ec = row.get("supersedes", ""), row["ec"]
        if not text:
            continue
        found = ROW_RE.findall(text)
        if not found or ROW_RE.sub("", text).strip(" ,;") != "":
            out.append(f"{ec} Supersedes {text!r} must name earlier rows as <Intent>/EC-n, such as PAY-1/EC-3")
            continue
        origin = row["origin"].split(" ")[0].lower()
        if state.get("kind") == "bug" and not backfill:
            out.append(f"{ec}: a Bug fixes the code to its rows, so it supersedes none. When an earlier row was wrong, "
                       "Reopen its Intent, or file a Story that changes it")
            continue
        if backfill and origin != "answer":
            out.append(f"{ec}: a Test Backfill describes the App as it is, so only the DEV's answer (Origin 'answer n') "
                       "may supersede an earlier row, naming the Intent or commit that changed it")
        elif origin not in ("source", "answer"):
            out.append(f"{ec}: only a row whose outcome the Source Issue or an answer gave (Origin 'source' or 'answer') "
                       f"may supersede an earlier row, not one with Origin {origin!r}: ask the DEV first")
        for iid, earlier in found:
            target = published.get(iid)
            if iid == t.id or (state.get("parent") and iid == state["parent"]):
                out.append(f"{ec} supersedes {iid}/{earlier}, a row of this Intent: change the row instead")
                continue
            if target is None:
                out.append(f"{ec} supersedes {iid}/{earlier}, but {iid} is not a published Intent: publish it first")
                continue
            if apps is not None and not apps & set(apps_of(t.cfg, target)):
                out.append(f"{ec} supersedes {iid}/{earlier}, but {iid} was delivered to "
                           f"{apps_of(t.cfg, target) or 'no App'}, not to this Intent's Apps {sorted(apps)}")
                continue
            if earlier not in {r["ec"] for r in _parse_matrix(Trail(t.cfg, iid))[0]}:
                out.append(f"{ec} supersedes {iid}/{earlier}, which is not a row of {iid}'s Edge-Case Matrix")
                continue
            by = taken.get((iid, earlier))
            if by:
                out.append(f"{ec} supersedes {iid}/{earlier}, which {by[0]}/{by[1]} already superseded: name "
                           f"{by[0]}/{by[1]}, the row that holds now")
    return out


def covered_problem(cfg: Config, ec: str, iid: str, earlier: str, skip: str = "") -> str:
    """A Test Backfill covers only current rows: a superseded one no longer holds."""
    by = superseded(cfg, skip=skip).get((iid, earlier))
    return (f"{ec} covers {iid}/{earlier}, which {by[0]}/{by[1]} superseded: cover {by[0]}/{by[1]} instead"
            if by else "")


def _earlier_tests(t: Trail, repos: set[str]) -> dict[tuple[str, str, str], list[Row]]:
    """(repo, file, test) -> the published Intents' rows it proves, for the tests in `repos`."""
    out: dict[tuple[str, str, str], list[Row]] = {}
    state = t.load()
    for iid in sorted(_published(t.cfg)):
        if iid in (t.id, state.get("parent")):
            continue
        cover = read_json(Trail(t.cfg, iid).file("coverage.json"))
        for ec, entries in (cover.items() if isinstance(cover, dict) else []):
            for e in entries if isinstance(entries, list) else [entries]:
                if isinstance(e, dict) and e.get("repo") in repos and e.get("file") and e.get("test"):
                    out.setdefault((e["repo"], e["file"], e["test"]), []).append((iid, ec))
    return out


def _gone(t: Trail, repo: str, rel: str, test: str) -> bool:
    path = repo_root(t.cfg, repo) / rel
    if not path.is_file():
        return True
    return not re.search(r"(?<!\w)" + re.escape(test) + r"(?!\w)", path.read_text(encoding="utf-8", errors="replace"))


HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.M)
# Where a test starts, in the usual frameworks: a Python def or class, a JavaScript test(), it() or describe() call
TEST_START_RE = re.compile(r"^\s*(?:(?:async\s+)?def\s|class\s|(?:test|it|describe)(?:\.\w+)?\s*\()")


def _base(t: Trail, repo: str) -> str:
    from . import e2e
    if repo == WORKSPACE:
        return e2e.base_sha(t.cfg)
    return t.load().get("repos", {}).get(repo, {}).get("base_sha", "")


def _changed_lines(t: Trail, repo: str, rel: str) -> set[int] | None:
    """The lines of the file as it is now that differ from the Intent's base: added or changed lines, and the line
    before a deletion. None when the base is unknown."""
    base = _base(t, repo)
    if not base:
        return None
    diff = gitutil.git(repo_root(t.cfg, repo), "diff", "-U0", base, "--", rel, check=False)
    lines: set[int] = set()
    for m in HUNK_RE.finditer(diff):
        start, count = int(m.group(1)), int(m.group(2) or 1)
        lines |= set(range(start, start + count)) if count else {start}
    return lines


def _test_changed(t: Trail, repo: str, rel: str, test: str) -> bool:
    """Whether a changed line falls inside the test: from the line naming it to the next test's start. When it can't
    be told, it counts as changed, so the Review Pack asks about it."""
    changed = _changed_lines(t, repo, rel)
    if changed is None:
        return True
    text = (repo_root(t.cfg, repo) / rel).read_text(encoding="utf-8", errors="replace").splitlines()
    name = re.compile(r"(?<!\w)" + re.escape(test) + r"(?!\w)")
    first = next((n for n, line in enumerate(text, start=1) if name.search(line)), None)
    if first is None:
        return True
    last = next((n - 1 for n in range(first + 1, len(text) + 1) if TEST_START_RE.match(text[n - 1])), len(text))
    return any(first <= n <= last and text[n - 1].strip() for n in changed)  # blank lines between tests don't count


def earlier_tests(t: Trail, changes: dict[str, list[str]]) -> list[dict[str, Any]]:
    """The earlier Intents' tests this Intent changed or removed, each 'changed' or 'gone', with the rows it proves
    and whether each is superseded. A test is changed when a changed line is inside it, not when only its file
    changed. The Review Pack lists them; the gate fails a gone one whose rows still hold."""
    mine = {row for rows in named(t).values() for row in rows}
    replaced = superseded(t.cfg, skip=t.id)
    out = []
    for (repo, rel, test), rows in sorted(_earlier_tests(t, set(changes)).items()):
        if rel not in changes.get(repo, []):
            continue
        if _gone(t, repo, rel, test):
            status = "gone"
        elif _test_changed(t, repo, rel, test):
            status = "changed"
        else:
            continue
        out.append({"repo": repo, "file": rel, "test": test, "status": status,
                    "rows": [{"row": f"{i}/{ec}", "superseded": (i, ec) in mine or (i, ec) in replaced}
                             for i, ec in rows]})
    return out


def earlier_test_problems(t: Trail, changes: dict[str, list[str]]) -> list[str]:
    """An earlier Intent's test this Intent removed, or renamed, while a row it proves still holds."""
    out = []
    for e in earlier_tests(t, changes):
        holding = [r["row"] for r in e["rows"] if not r["superseded"]]
        if e["status"] == "gone" and holding:
            out.append(f"{e['repo']}/{e['file']} no longer has {e['test']!r}, the test of {', '.join(holding)}: keep "
                       "the test, or, when this Intent changes that behaviour, ask the DEV to supersede the row "
                       "(Supersedes in the Edge-Case Matrix)")
    return out


def changes_of(t: Trail) -> dict[str, list[str]]:
    """The files this Intent changed so far, per repo it builds in, and the End-to-End Suite's."""
    from . import e2e
    state = t.load()
    out: dict[str, list[str]] = {}
    for name, info in state.get("repos", {}).items():
        if name in t.cfg.repos and info.get("base_sha") and gitutil.is_repo(t.cfg.repo_path(name)):
            out[name] = gitutil.changed_files(t.cfg.repo_path(name), info["base_sha"])
    suite = e2e.changed_files(t.cfg) if (t.cfg.root / "tests").is_dir() else []
    if suite:
        out[WORKSPACE] = suite
    return out


def reopen_problems(t: Trail, state: dict[str, Any]) -> list[str]:
    """A reopened Intent keeps the rows a later Intent superseded as they were delivered: the later Intent's row
    holds now, and a correction to it is that Intent's."""
    if not state.get("reopens"):
        return []
    from . import techrecord
    from .backfill import apps_of
    replaced = {row: by for row, by in superseded(t.cfg, skip=t.id).items() if row[0] == t.id}
    if not replaced:
        return []
    delivered: dict[str, str] = {}
    for app in apps_of(t.cfg, state):
        entry = techrecord.load_ledger(t.cfg, app)["current"].get("coverage", {}).get(t.id, {})
        delivered.update({r["ec"]: r["case"] for r in entry.get("rows", [])})
    rows = {r["ec"]: r for r in _parse_matrix(t)[0]}
    out = []
    for (_, ec), by in sorted(replaced.items()):
        row = rows.get(ec)
        case = f"Given {row.get('given', '')}, when {row.get('when', '')}, then {row.get('then', '')}" if row else None
        if case is None or (ec in delivered and case != delivered[ec]):
            out.append(f"{ec} was superseded by {by[0]}/{by[1]}: keep it as it was delivered. A change to that "
                       f"behaviour now is {by[0]}'s, through a new Intent or its Reopen")
    return out
