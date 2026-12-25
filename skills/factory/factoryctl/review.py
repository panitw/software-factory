"""The Code Review's bookkeeping: the Intent diff as patch files, its size and depth, and the Review Lenses' reports
(spec §7 diff, review)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import e2e, gitutil
from .trail import WORKSPACE, Trail
from .util import FactoryError, file_lock, local_time, now, path_matches, write_text


def write_diff(trail: Trail, since_review: bool = False) -> dict[str, Any]:
    """Write review/diff-<repo>.patch for every plan repo, from its base_sha, and count changed lines (and
    review/diff-workspace.patch for the End-to-End Suite under tests/, from the Intent Branch's fork point); or, with
    `since_review`, review/fix-<repo>.patch from where the last review stopped, for re-reviewing a fix alone.
    Reviewers read these files rather than the implementer's account of what it did."""
    state = trail.load()
    if not state["repos"] and not (state.get("backfill") and state["state"] != "solution-approved"):
        raise FactoryError(f"{state['id']}: there is no diff before branch create")
    if since_review:
        _building(state, "a fix is reviewed")
    reviewed = state.get("reviewed_trees") or {}
    if since_review and not reviewed:
        raise FactoryError(f"{state['id']}: nothing has been reviewed yet; run review depth first")
    waiting = _incomplete((state.get("review_depth") or {}).get("fix") or {}) if since_review else []
    if waiting:  # writing the next fix diff would drop this one before anyone reviewed it
        raise FactoryError(f"{state['id']}: the last fix diff isn't reviewed yet ({'; '.join(waiting)}): review it, "
                           f"record it with review checked {state['id']} --lens {FIX_LENS} --fix, then run this again")
    repos: dict[str, dict[str, Any]] = {}
    trees: dict[str, str] = {}
    paths: list[str] = []
    for name, (repo, base, only) in _sources(trail, state).items():
        start = reviewed.get(name, base) if since_review else base
        if not gitutil.ok(repo, "cat-file", "-e", start):
            raise FactoryError(f"{name}: the last review's snapshot {start[:12]} is gone; run review depth again")
        trees[name] = gitutil.snapshot(repo, *only)
        dest = trail.file(f"review/{'fix' if since_review else 'diff'}-{name}.patch")
        write_text(dest, gitutil.patch(repo, start, trees[name], *only))
        counts = gitutil.line_counts(repo, start, trees[name], *only)
        paths += [f"{name}/{rel}" for rel in counts]
        repos[name] = {"patch": str(dest.relative_to(trail.cfg.root)), **_split(trail, state, name, counts)}
    changed = [n for n, r in repos.items() if r["files"]]
    state = trail.load()
    state["reviewed_trees"] = trees
    if since_review and paths and "lenses" in (state.get("review_depth") or {}):
        state["review_depth"]["fix"] = {"at": now(), "lenses": _unread([FIX_LENS], paths)}
    trail.save(state)  # the next fix diff starts here: what was reviewed, untracked files included
    due = {"report_files": _report_files(trail, [FIX_LENS], fix=True)} if since_review and paths else {}
    return {**due, "repos": repos, "changed_lines": sum(r["changed_lines"] for r in repos.values()), "changed_repos": changed,
            "paths": paths}


def _sources(trail: Trail, state: dict[str, Any]) -> dict[str, tuple[Path, str, tuple[str, ...]]]:
    """Where the Intent's diff comes from: per repo its folder, the commit it starts at and the paths it is limited to."""
    sources: dict[str, tuple[Path, str, tuple[str, ...]]] = {
        name: (trail.cfg.repo_path(name), info["base_sha"], ()) for name, info in state["repos"].items()}
    suite_base = e2e.base_sha(trail.cfg)
    if suite_base and (WORKSPACE in trail.plan() or e2e.changed_files(trail.cfg)):
        sources[WORKSPACE] = (trail.cfg.root, suite_base, (e2e.SUITE_DIR,))  # the End-to-End Suite, tests/ only
    return sources


def _split(trail: Trail, state: dict[str, Any], name: str, counts: dict[str, int]) -> dict[str, int]:
    """A repo's changed files and lines, code and tests apart. The whole suite is test code; for a Test Backfill
    (v2.13) it is the work itself, so it counts as code."""
    tests = ([] if state.get("backfill") else ["**"]) if name == WORKSPACE else trail.cfg.repo(name)["tests"]
    test_lines = sum(n for rel, n in counts.items() if path_matches(rel, tests))
    test_files = sum(1 for rel in counts if path_matches(rel, tests))
    return {"files": len(counts), "code_files": len(counts) - test_files, "test_files": test_files,
            "changed_lines": sum(counts.values()) - test_lines, "test_lines": test_lines}


def counts(trail: Trail) -> dict[str, dict[str, int]]:
    """What the Intent changed per repo, for the Review Pack (v2.30). Unlike write_diff, it records nothing."""
    state = trail.load()
    found = {name: _split(trail, state, name, gitutil.line_counts(repo, base, gitutil.snapshot(repo, *only), *only))
             for name, (repo, base, only) in _sources(trail, state).items()}
    return {name: c for name, c in found.items() if c["files"]}


def _building(state: dict[str, Any], what: str) -> None:
    """The record of the review is what the gate passed on, so nothing changes it afterwards (v2.29)."""
    if state["state"] != "building":
        raise FactoryError(f"{state['id']}: {what} in 'building' (state is '{state['state']}'); once the gate has "
                           "passed, only a reject Verdict takes the Intent back there")


# Above either of these, `code_review = "auto"` reviews with every lens rather than the quick one.
THOROUGH_LINES = 300
THOROUGH_REPOS = 1
# The Review Lenses of each depth, and the one that re-reviews a fix (references/lenses/README.md).
LENSES = {"quick": ("quick",),
          "thorough": ("blind-hunter", "edge-case-hunter", "verification-gap", "intent-alignment")}
FIX_LENS = "quick"
NAMED = 5  # files a problem names before it only counts the rest


def depth(trail: Trail) -> dict[str, Any]:
    """The Code Review depth for the Intent's diff: the setting, or under 'auto' a rule on its size."""
    _building(trail.load(), "the Code Review runs")
    diff = write_diff(trail)
    setting = trail.cfg.get("loop", "code_review")
    lines = diff["changed_lines"]
    repos = len([n for n in diff["changed_repos"] if n != WORKSPACE])  # the End-to-End Suite is test code, not a repo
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
        chosen, reason = "quick", (f"{lines} changed suite lines in a Test Backfill" if state.get("backfill")
                                   else f"{lines} changed lines in {repos} repo(s), tests excluded")
    record = {"depth": chosen, "setting": setting, "reason": reason, "changed_lines": lines,
              "changed_repos": diff["changed_repos"], "at": now(),
              "lenses": _unread(LENSES[chosen], diff["paths"]) if diff["paths"] else {}}
    state = trail.load()
    state["review_depth"] = record
    trail.save(state)
    return {**record, "patches": {n: r["patch"] for n, r in diff["repos"].items()},
            "report_files": _report_files(trail, record["lenses"])}


# --- what each lens checked (v2.27, ADR-0028) ---------------------------
def _unread(lenses: Any, paths: list[str]) -> dict[str, Any]:
    """Per lens, what is still to account for: every changed file, until its report is recorded."""
    return {lens: {"at": None, "missing": list(paths), "skipped": {}} for lens in lenses}


# Who handed a report over (v2.29, ADR-0030): the lens itself, the agent that runs build passing on a lens's words, or
# that agent reviewing as the lens because it can't start one. The caller's word, shown to the DEV.
VIA = {"lens": "the lens", "relayed": "passed on by the main agent", "inline": "reviewed by the main agent itself"}
REPORTS = "review/reports"
FINDING_RE = re.compile(r"^\s*[-*]\s+[*`]*\[(blocking|advisory)\]", re.I | re.M)


def report_file(trail: Trail, lens: str, fix: bool = False) -> Path:
    """Where a lens writes its report before it records it (v2.30, ADR-0031): a file of its own outside git, so that
    the report's text is never part of a command."""
    return trail.cfg.factory_dir / "cache" / "reports" / f"{trail.id}-{lens}{'-fix' if fix else ''}.md"


def _report_files(trail: Trail, lenses: Any, fix: bool = False) -> dict[str, str]:
    """Each lens's file, for its prompt. One that an earlier lens left there is removed: it isn't this review's."""
    files = {lens: report_file(trail, lens, fix) for lens in lenses}
    for path in files.values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
    return {lens: str(path) for lens, path in files.items()}


def checked(trail: Trail, lens: str, report: str, fix: bool = False, via: str = "lens") -> dict[str, Any]:
    """Keep a lens's report, record which changed files it says it checked or skipped, and add its findings (v2.30). A
    later report of the same lens adds to the earlier one, so a lens that left files out reviews those only. Lenses
    that run side by side record at the same moment, hence the lock."""
    if not report.strip():
        raise FactoryError(f"{trail.id}: the report is empty; a lens that ended without its report has reviewed nothing")
    trail.load()  # an Intent that isn't there leaves no lock file
    with file_lock(trail.cfg.factory_dir / "cache" / "locks" / f"{trail.id}.lock"):
        return _checked(trail, lens, report, fix, via)


def _checked(trail: Trail, lens: str, report: str, fix: bool, via: str) -> dict[str, Any]:
    state = trail.load()
    _building(state, "a lens's report is recorded")
    record = state.get("review_depth") or {}
    if "lenses" not in record:
        raise FactoryError(f"{state['id']}: no review to record; run review depth first")
    if fix and "fix" not in record:
        raise FactoryError(f"{state['id']}: no fix diff to record; diff --since-review writes it, unless nothing changed")
    lenses = (record["fix"] if fix else record)["lenses"]
    if lens not in lenses:
        raise FactoryError(f"{state['id']}: {lens} isn't a lens of this {'fix' if fix else record['depth'] + ' review'}; "
                           f"expected {', '.join(lenses) or 'none (the diff is empty)'}")
    entry = lenses[lens]
    read, skipped, unexplained = parse_report(report, [*entry["missing"], *entry["skipped"]])
    entry["skipped"] = {**{f: why for f, why in entry["skipped"].items() if f not in read}, **skipped}
    entry["missing"] = [f for f in entry["missing"] if f not in read and f not in skipped]
    entry["at"] = now()
    kept = {"file": _next_report(trail, lens, fix), "lens": lens, "fix": fix, "at": entry["at"], "via": via,
            "findings": len(parse_findings(report))}
    write_text(trail.file(kept["file"]), report if report.endswith("\n") else report + "\n")
    state.setdefault("lens_reports", []).append(kept)
    trail.save(state)
    added = trail.add_findings([(severity, "code-review", f"{lens}: {text}") for severity, text in parse_findings(report)])
    report_file(trail, lens, fix).unlink(missing_ok=True)  # recorded: the lens's next report is a new one
    return {**entry, **kept, "unexplained": unexplained,
            "added": [{"id": f["id"], "severity": f["severity"], "text": f["text"]} for f in added]}


def _next_report(trail: Trail, lens: str, fix: bool) -> str:
    """The next number among the files there, those of earlier Delivery Cycles too, so no report is ever replaced."""
    folder = trail.file(REPORTS)
    taken = [int(m.group(1)) for p in (folder.iterdir() if folder.is_dir() else ()) if (m := re.match(r"(\d+)-", p.name))]
    return f"{REPORTS}/{max(taken, default=0) + 1:02d}-{lens}{'-fix' if fix else ''}.md"


def reports_table(state: dict[str, Any]) -> str:
    """This Delivery Cycle's lens reports in the order they came in, for the Review Pack."""
    rows = [f"| `{r['file']}` | {r['lens']} | {'fix' if r['fix'] else 'whole diff'} | "
            f"{local_time(r['at']):%Y-%m-%d %H:%M} | {VIA[r['via']]} | {r['findings']} |"
            for r in state.get("lens_reports") or []]
    if not rows:
        return "No lens report is recorded."
    return "\n".join(["| Report | Lens | Reviewed | Reported at | Handed over by | Findings |", "|---|---|---|---|---|---|", *rows])


def parse_findings(report: str) -> list[tuple[str, str]]:
    """The severity and text of each finding, as the lens wrote it, with the lines that belong to it."""
    found: list[tuple[str, list[str]]] = []
    inside = False
    for line in report.splitlines():
        m = FINDING_RE.match(line)
        if m:
            found.append((m.group(1).lower(), [line[m.end():].lstrip("*`_ ")]))
            inside = True
        elif HEADING_RE.match(line) or line.startswith("#"):
            inside = False
        elif inside:
            found[-1][1].append(line)
    return [(severity, "\n".join(lines).strip()) for severity, lines in found if "\n".join(lines).strip()]


HEADING_RE = re.compile(r"^[#*\s]*(checked|skipped)\s*:?[*\s]*$", re.I)
ITEM_RE = re.compile(r"^\s*[-*]\s+(.+?)\s*$")


def parse_report(report: str, files: list[str]) -> tuple[set[str], dict[str, str], list[str]]:
    """The `Checked:` and `Skipped:` lists of a lens's report: the files it checked, those it skipped with why, and
    those it skipped without saying why. Only `files` count: a lens may also list the callers it read."""
    read: set[str] = set()
    skipped: dict[str, str] = {}
    unexplained: list[str] = []
    part = ""
    for line in report.splitlines():
        heading, item = HEADING_RE.match(line), ITEM_RE.match(line)
        if heading:
            part = heading.group(1).lower()
        elif not item:
            part = part if not line.strip() else ""  # any other text ends the list
        elif part:
            text = item.group(1).replace("`", "")
            # The longest name first: one file's name can start another's.
            found = next((f for f in sorted(files, key=len, reverse=True)
                          if text == f or text.startswith(f) and text[len(f)] in " :("), None)
            if found is None:
                continue
            why = text[len(found):].strip(" :()—–-")
            if part == "checked":
                read.add(found)
            elif why:
                skipped[found] = why
            else:
                unexplained.append(found)
    return read, {f: why for f, why in skipped.items() if f not in read}, unexplained


def _incomplete(record: dict[str, Any]) -> list[str]:
    found = []
    for lens, entry in (record.get("lenses") or {}).items():
        missing = entry["missing"]
        if entry["at"] is None:
            found.append(f"no report of the {lens} lens is recorded")
        elif missing:
            more = f" and {len(missing) - NAMED} more" if len(missing) > NAMED else ""
            found.append(f"the {lens} lens didn't account for {', '.join(missing[:NAMED])}{more}")
    return found


def problems(state: dict[str, Any]) -> list[str]:
    """Why the Code Review isn't complete, for the Quality Gate. A review whose depth was decided before v2.27 has no
    list to hold it to, so it passes until the next `review depth`."""
    record = state.get("review_depth")
    if not record:
        return [f"no Code Review is recorded: run review depth {state['id']}, then its Review Lenses"]
    entered = next((h for h in reversed(state["history"])
                    if h["to"] == "building" and h["from"] in ("solution-approved", "in-review")), None)
    if entered and record["at"] < entered["at"]:
        why = "a reject Verdict" if entered["from"] == "in-review" else "the solution was approved again"
        return [f"the whole diff hasn't been reviewed since {why}: run review depth {state['id']}, then its Review Lenses"]
    return _incomplete(record) + [f"fix diff: {p}" for p in _incomplete(record.get("fix") or {})]
