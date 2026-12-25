"""Proof (v2.24, ADR-0026): what shows people that an Intent's acceptance criteria hold, made once the Quality Gate
has passed. It comes first from the End-to-End Suite's own tests, run once more with recording on; the agent
captures what they leave out, and that is labelled. The files stay out of git; proofs.json, with their hashes, is
committed with the trail."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import e2e, gates, gitutil
from .config import e2e_configured
from .trail import WORKSPACE, Trail, _parse_matrix, cycle, parent_acs
from .util import FactoryError, now, read_json, write_json, write_text

if TYPE_CHECKING:
    from .config import Config

FILE = "proofs.json"
FOLDER = "proofs"
FAILED_MARK = "FAILED"  # a suite writes this file in a recording folder whose test failed
RESULTS = ("test", "agent", "failed", "none")
RESULT_LABELS = {"test": "shown by a gated test", "agent": "captured by the agent, not a test",
                 "failed": "FAILED", "none": "nothing to show"}
IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
VIDEOS = {".webm", ".mp4", ".mov"}
TEXTS = {".txt", ".json", ".md", ".log", ".csv", ".xml", ".yaml", ".yml", ".http"}
EC_FOLDER = re.compile(r"EC-\d+(?:_EC-\d+)*")
SECRET_HEADERS = {"authorization", "proxy-authorization", "cookie", "set-cookie", "x-api-key"}
REMOVED = "[removed]"
_NAMES = "|".join(sorted(SECRET_HEADERS, key=len, reverse=True))
# A header in text: `Authorization: Bearer x`, and quoted in something that isn't whole JSON: `"cookie": "x"`.
HEADER_LINE = re.compile(rf"(?im)^([\s<>*]*(?:{_NAMES})\s*:).*$")
HEADER_QUOTED = re.compile(rf"(?i)([\"'](?:{_NAMES})[\"']\s*:\s*)(\"(?:[^\"\\]|\\.)*\"|'[^']*'|\[[^\]]*\])")


# --- which code was tested -------------------------------------------------------------------------------------------

def tested(t: Trail, state: dict[str, Any]) -> dict[str, str]:
    """The code as it is now: a git tree per plan repo, and of the workspace's tests/. The gate records it, so that a
    Proof can be held to the code that passed. A tree, not a commit: committing the same files changes nothing."""
    out = {name: gitutil.snapshot(t.cfg.repo_path(name)) for name in state["repos"]
           if gitutil.is_repo(t.cfg.repo_path(name))}
    root = t.cfg.root
    if gitutil.is_repo(root) and (root / e2e.SUITE_DIR).is_dir():
        tree = gitutil.snapshot(root, e2e.SUITE_DIR)
        out[WORKSPACE] = gitutil.git(root, "rev-parse", "--verify", "--quiet", f"{tree}:{e2e.SUITE_DIR}", check=False).strip()
    return out


def _gate(t: Trail, state: dict[str, Any]) -> dict[str, Any]:
    number = state.get("gate_runs", 0)
    record = read_json(t.file(f"gates/round-{number:02d}.json"))
    if not isinstance(record, dict) or not record.get("passed"):
        raise FactoryError(f"{t.id}: gates/round-{number:02d}.json, the Quality Gate round that passed, is missing")
    return record


def _same_code(t: Trail, state: dict[str, Any], gate: dict[str, Any]) -> None:
    before = gate.get("tested")
    if not before:
        return  # a round from before v2.24 didn't record it
    after = tested(t, state)
    moved = sorted(name for name in {*before, *after} if before.get(name) != after.get(name))
    if moved:
        raise FactoryError(f"{t.id}: {', '.join(moved)} changed since Quality Gate round {gate['round']} passed, so a "
                           "Proof would show code the gate hasn't checked. Put the files back as the gate had them; a "
                           "change that is needed goes through Output Review: the DEV rejects, and build makes it")


# --- acceptance criteria and their rows -------------------------------------------------------------------------------

def _rows(t: Trail) -> dict[str, dict[str, Any]]:
    """EC-n -> its case, the AC-n it refines, and its tests in coverage.json with their kind."""
    rows, problems = _parse_matrix(t)
    if problems:
        raise FactoryError(f"{t.id}: " + "; ".join(problems))
    cover = read_json(t.file("coverage.json"), {})
    out = {}
    for r in rows:
        entries = cover.get(r["ec"]) or [] if isinstance(cover, dict) else []
        entries = entries if isinstance(entries, list) else [entries]
        tests = [{"ec": r["ec"], "repo": x["repo"], "file": x["file"], "test": x["test"],
                  "level": e2e.kind_of(x["repo"], x["file"])}
                 for x in entries if isinstance(x, dict) and all(x.get(k) for k in ("repo", "file", "test"))]
        out[r["ec"]] = {"then": r.get("then", ""), "case": f"Given {r.get('given', '')}, when {r.get('when', '')}, then {r.get('then', '')}",
                        "acs": re.findall(r"AC-\d+", r.get("refines", "")), "tests": tests}
    return out


def _number(ec: str) -> int:
    return int(ec.split("-")[1])


def _acs_of(rows: dict[str, dict[str, Any]], ecs: list[str]) -> list[str]:
    acs = {ac for ec in ecs for ac in rows[ec]["acs"]}
    return sorted(acs, key=lambda ac: int(ac.split("-")[1]))


# --- proofs.json ------------------------------------------------------------------------------------------------------

def _load(t: Trail) -> dict[str, Any]:
    data = read_json(t.file(FILE), {"rounds": []})
    if not isinstance(data, dict) or not isinstance(data.get("rounds"), list):
        raise FactoryError(f"{t.id}: {FILE} is not one factoryctl wrote")
    return data


def _current(t: Trail, state: dict[str, Any], data: dict[str, Any]) -> dict[str, Any] | None:
    """The latest round, when it is of this Delivery Cycle and of the gate round that passed last."""
    last = data["rounds"][-1] if data["rounds"] else None
    if last and last["cycle"] == cycle(state) and last["gate_round"] == state.get("gate_runs", 0):
        return last
    return None


def _ac_results(t: Trail, round_: dict[str, Any] | None) -> dict[str, str]:
    """AC-n -> its result: the worst news first, then the strongest showing; "" when it has none."""
    out = {}
    for ac in parent_acs(t):
        found = {p["result"] for p in (round_ or {}).get("proofs", []) if ac in p["acs"]}
        out[ac] = next((r for r in ("failed", "test", "agent", "none") if r in found), "")
    return out


def _next_id(round_: dict[str, Any]) -> str:
    return f"P-{max([int(p['id'][2:]) for p in round_['proofs']], default=0) + 1}"


def _open(t: Trail) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """(state, proofs.json, its current round), for a command that adds to it."""
    state = _in_state(t, "gate-passed")
    data = _load(t)
    round_ = _current(t, state, data)
    if round_ is None:
        raise FactoryError(f"{t.id}: no Proof round for Quality Gate round {state.get('gate_runs', 0)} yet: run "
                           f"factoryctl proof run {t.id} first")
    return state, data, round_


def _in_state(t: Trail, *allowed: str) -> dict[str, Any]:
    state = t.load()
    if state["state"] not in allowed:
        raise FactoryError(f"{t.id}: this is done in '{' or '.join(allowed)}' (state is '{state['state']}')")
    return state


# --- files ------------------------------------------------------------------------------------------------------------

def _patterns(cfg: "Config") -> list[re.Pattern[str]]:
    return [re.compile(p) for p in cfg.gate_rules()["secret_patterns"]]


def _without_headers(value: Any) -> Any:
    """JSON without the values of credential headers, as {"cookie": …} or as {"name": "Cookie", "value": …}."""
    if isinstance(value, list):
        return [_without_headers(v) for v in value]
    if not isinstance(value, dict):
        return value
    out = {k: REMOVED if str(k).lower() in SECRET_HEADERS else _without_headers(v) for k, v in value.items()}
    if str(value.get("name", "")).lower() in SECRET_HEADERS and "value" in value:
        out["value"] = REMOVED
    return out


def clean(text: str, patterns: list[re.Pattern[str]]) -> str:
    """Text safe to share: no credential headers, no match of a secret pattern."""
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    if isinstance(parsed, (dict, list)):
        text = json.dumps(_without_headers(parsed), indent=2, ensure_ascii=False) + "\n"
    text = HEADER_LINE.sub(rf"\1 {REMOVED}", text)
    text = HEADER_QUOTED.sub(rf'\1"{REMOVED}"', text)
    return gates.scrub(text, patterns)


def _kind(path: Path) -> str:
    suffix = path.suffix.lower()
    return ("image" if suffix in IMAGES else "video" if suffix in VIDEOS else "text" if suffix in TEXTS else "other")


def _store(t: Trail, round_: dict[str, Any], ecs: list[str], src: Path, patterns: list[re.Pattern[str]],
           label: str = "") -> dict[str, Any]:
    """Copy one file into the round's folder under a name that says what it shows wherever it ends up, such as
    PAY-1-r01-EC-2-checkout.webm. Text is cleaned first. Anything that is neither text, image nor video (a Playwright
    trace) can't be cleaned, so it is `local`: never offered for Jira."""
    folder = t.file(f"{FOLDER}/round-{round_['round']:02d}")
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^\w.-]+", "-", label or src.stem).strip("-.")[:60] or "proof"
    base = f"{t.id}-r{round_['round']:02d}-{'_'.join(ecs)}-{stem}"
    dest, n = folder / f"{base}{src.suffix.lower()}", 2
    while dest.exists():
        dest, n = folder / f"{base}-{n}{src.suffix.lower()}", n + 1
    kind = _kind(src)
    if kind == "text":
        write_text(dest, clean(src.read_bytes().decode("utf-8", "replace"), patterns))
    else:
        shutil.copyfile(src, dest)
    return {"name": dest.name, "kind": kind, "size": dest.stat().st_size, "sha256": _sha(dest),
            **({"local": True} if kind == "other" else {})}


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _path(t: Trail, round_: dict[str, Any], name: str) -> Path:
    return t.file(f"{FOLDER}/round-{round_['round']:02d}/{name}")


# --- proof run --------------------------------------------------------------------------------------------------------

def _attempt(t: Trail, tests: list[dict[str, str]], folder: Path,
             patterns: list[re.Pattern[str]]) -> dict[str, Any]:
    """Run the Intent's API and UI tests once with recording on. A suite that records writes each test's files to
    FACTORY_PROOF_DIR/<EC-n[_EC-m…]>/, and a file FAILED there when the test failed."""
    shutil.rmtree(folder, ignore_errors=True)
    recordings = folder / "recordings"
    recordings.mkdir(parents=True)
    listing = folder / "tests.json"
    write_json(listing, tests)
    levels = {x["level"] for x in tests}
    ran = gates.run_suite(t.cfg, t.cfg.gate_rules(), patterns,
                          {"FACTORY_PROOF_DIR": str(recordings), "FACTORY_PROOF_TESTS": str(listing)},
                          {"start", "stop", *levels})
    known = {x["ec"] for x in tests}
    recorded: dict[str, dict[str, Any]] = {}
    for sub in sorted(p for p in recordings.iterdir() if p.is_dir() and EC_FOLDER.fullmatch(p.name)):
        ecs = sub.name.split("_")
        if set(ecs) <= known:
            files = sorted(p for p in sub.rglob("*") if p.is_file() and not p.is_symlink())
            recorded[sub.name] = {"ecs": ecs, "failed": any(p.name == FAILED_MARK for p in files),
                                  "files": [p for p in files if p.name != FAILED_MARK]}
    # The commands themselves couldn't run: that says nothing about the code.
    broken = [r for r in ran if not r["passed"] and (r["kind"] == "e2e-start" or
                                                    (r["exit_code"] is None and r["kind"] != "e2e-stop"))]
    failed = {ec for r in recorded.values() if r["failed"] for ec in r["ecs"]}
    if not failed and not broken:  # a suite that doesn't say which test failed: every row of the command that did
        for r in ran:
            if not r["passed"] and r["kind"] in ("e2e-api", "e2e-ui"):
                failed |= {x["ec"] for x in tests if f"e2e-{x['level']}" == r["kind"]}
    return {"ran": ran, "recorded": recorded, "broken": broken, "failed": failed}


def run(t: Trail) -> dict[str, Any]:
    state = _in_state(t, "gate-passed")
    gate = _gate(t, state)
    _same_code(t, state, gate)
    data = _load(t)
    current = _current(t, state, data)
    if current is not None and not current.get("broken"):
        raise FactoryError(f"{t.id}: Proof round {current['round']} was already made for Quality Gate round "
                           f"{gate['round']}. Add what it lacks with proof add or proof none; a new round comes with "
                           "the next gate round")
    rows = _rows(t)
    number = max([r["round"] for r in data["rounds"]], default=0) + 1
    round_: dict[str, Any] = {"round": number, "cycle": cycle(state), "gate_round": gate["round"], "at": now(),
                              "tested": gate.get("tested") or tested(t, state), "commands": [], "proofs": []}
    # a folder left by a run that was cut short: no recorded round has this number
    shutil.rmtree(t.file(f"{FOLDER}/round-{number:02d}"), ignore_errors=True)
    patterns = _patterns(t.cfg)
    if not e2e_configured(t.cfg):
        for ac in parent_acs(t):
            _add_none(t, round_, rows, ac, "the workspace has no End-to-End Suite, so nothing starts the Apps to "
                                           "record them", "factoryctl")
    else:
        tests = [x for row in rows.values() for x in row["tests"] if x["repo"] == WORKSPACE and t.cfg.data["e2e"][x["level"]]]
        if tests:
            _record(t, round_, rows, tests, patterns)
    data["rounds"].append(round_)
    write_json(t.file(FILE), data)
    return report(t)


def _record(t: Trail, round_: dict[str, Any], rows: dict[str, dict[str, Any]], tests: list[dict[str, str]],
            patterns: list[re.Pattern[str]]) -> None:
    folder = t.file(f"{FOLDER}/.recording")
    try:
        first = attempt = _attempt(t, tests, folder, patterns)
        if first["failed"]:  # a test the gate passed: run once more, and say so either way
            first_failed = sorted(first["failed"], key=lambda ec: int(ec.split("-")[1]))
            attempt = _attempt(t, tests, folder, patterns)
            round_["first_run_failed"] = first_failed
        runs = [first] if attempt is first else [first, attempt]
        round_["commands"] = [{"attempt": i, "kind": r["kind"], "passed": r["passed"], "reason": r["reason"],
                               "seconds": r["seconds"], **({} if r["passed"] else {"output": r["output"]})}
                              for i, a in enumerate(runs, 1) for r in a["ran"]]
        if attempt["broken"]:
            round_["broken"] = "; ".join(f"{r['kind'].removeprefix('e2e-')}: {r['reason']}" for r in attempt["broken"])
        for item in sorted(attempt["recorded"].values(), key=lambda r: [_number(ec) for ec in r["ecs"]]):
            if not item["files"] and not item["failed"]:
                continue
            files = [_store(t, round_, item["ecs"], p, patterns) for p in item["files"]]
            _append(round_, rows, "failed" if item["failed"] else "test", "test", item["ecs"], files,
                    "its test failed twice after the gate passed" if item["failed"] else "")
        marked = {ec for item in attempt["recorded"].values() if item["failed"] for ec in item["ecs"]}
        # Rows known to have failed only by their command, and rows still failing when a second run couldn't start
        unproved = (attempt["failed"] | (first["failed"] if attempt["broken"] else set())) - marked
        for ec in sorted(unproved, key=lambda x: int(x.split("-")[1])):
            output = folder / "output.txt"
            levels = {f"e2e-{x['level']}" for x in tests if x["ec"] == ec}
            write_text(output, "\n\n".join(f"$ {' '.join(r['run'])} ({r['reason']})\n{r['output']}"
                                           for a in runs for r in a["ran"] if not r["passed"]
                                           and (r["kind"] in levels or r["kind"] == "e2e-start")))
            _append(round_, rows, "failed", "test", [ec], [_store(t, round_, [ec], output, patterns)],
                    "the command that runs its test failed after the gate passed; the suite doesn't say which test")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _append(round_: dict[str, Any], rows: dict[str, dict[str, Any]], result: str, source: str, ecs: list[str],
            files: list[dict[str, Any]], note: str = "", acs: list[str] | None = None) -> dict[str, Any]:
    proof = {"id": _next_id(round_), "result": result, "source": source, "acs": acs or _acs_of(rows, ecs), "ecs": ecs,
             "files": files, "note": note, "at": now()}
    round_["proofs"].append(proof)
    return proof


# --- what the agent adds ----------------------------------------------------------------------------------------------

def add(t: Trail, ecs: list[str], files: list[str], note: str, failed: bool = False) -> dict[str, Any]:
    """A Proof the agent captured itself, for a row no test recorded: labelled as such, and not a test."""
    state, data, round_ = _open(t)
    _same_code(t, state, _gate(t, state))
    rows = _rows(t)
    unknown = [ec for ec in ecs if ec not in rows]
    if not ecs or unknown:
        raise FactoryError("proof add needs --ec, the Edge-Case Matrix rows it shows" +
                           (f": {', '.join(unknown)} is not one" if unknown else ""))
    if not note.strip():
        raise FactoryError("proof add needs --note: what the files show, in a sentence the PO understands")
    paths = [Path(f).expanduser() for f in files]
    problems = [] if paths else ["proof add needs --file, at least once"]
    for p in paths:
        if not p.is_file():
            problems.append(f"{p} is not a file")
        elif not p.stat().st_size:
            problems.append(f"{p} is empty")
        elif _kind(p) == "other":
            problems.append(f"{p.name} is not a text, an image or a video, so it can't be shared")
    if problems:
        raise FactoryError(f"{t.id}: " + "; ".join(problems))
    ecs = list(dict.fromkeys(ecs))
    patterns = _patterns(t.cfg)
    acs = _acs_of(rows, ecs)
    round_["proofs"] = [p for p in round_["proofs"] if not (p["result"] == "none" and set(p["acs"]) & set(acs))]
    _append(round_, rows, "failed" if failed else "agent", "agent", ecs,
            [_store(t, round_, ecs, p, patterns) for p in paths], note.strip())
    write_json(t.file(FILE), data)
    return report(t)


def _add_none(t: Trail, round_: dict[str, Any], rows: dict[str, dict[str, Any]], ac: str, reason: str, source: str) -> None:
    _append(round_, rows, "none", source, [ec for ec, r in rows.items() if ac in r["acs"]], [], reason, [ac])


def none(t: Trail, ac: str, reason: str) -> dict[str, Any]:
    _, data, round_ = _open(t)
    results = _ac_results(t, round_)
    if ac not in results:
        raise FactoryError(f"{t.id}: {ac} is not an acceptance criterion of intent.md")
    if results[ac]:
        raise FactoryError(f"{t.id}: {ac} already has a result ({RESULT_LABELS[results[ac]]})")
    if not reason.strip():
        raise FactoryError("proof none needs --reason: why nothing can show this acceptance criterion")
    _add_none(t, round_, _rows(t), ac, reason.strip(), "agent")
    write_json(t.file(FILE), data)
    return report(t)


def drop(t: Trail, pid: str) -> dict[str, Any]:
    """Take back a capture of the agent's own, such as a screenshot of the wrong page. Never a test's, or a failure."""
    _, data, round_ = _open(t)
    proof = next((p for p in round_["proofs"] if p["id"] == pid), None)
    if proof is None:
        raise FactoryError(f"{t.id}: Proof round {round_['round']} has no {pid}")
    if proof["source"] != "agent" or proof["result"] == "failed":
        raise FactoryError(f"{t.id}: {pid} stays: only what the agent captured itself, and that didn't fail, is dropped")
    for f in proof["files"]:
        _path(t, round_, f["name"]).unlink(missing_ok=True)
    round_["proofs"].remove(proof)
    write_json(t.file(FILE), data)
    return report(t)


# --- the Apps, for the agent to capture -------------------------------------------------------------------------------

def stack(t: Trail, up: bool) -> dict[str, Any]:
    """Bring the Apps up with [e2e] start, or down with stop, so the agent runs no command of its own for it."""
    cfg = t.cfg
    if up:
        state = _in_state(t, "gate-passed")
        _same_code(t, state, _gate(t, state))
    if not e2e_configured(cfg):
        raise FactoryError("factory.toml has no [e2e], so nothing starts the Apps: set the suite up with /factory init")
    urls = {k: v for k, v in cfg.data["e2e"]["env"].items() if k in ("BASE_URL", "API_BASE_URL")}
    patterns, rules = _patterns(cfg), cfg.gate_rules()
    ran = gates.run_suite(cfg, rules, patterns, None, {"start" if up else "stop"})
    failed = next((r for r in ran if not r["passed"]), None)
    if failed and up:
        ran += gates.run_suite(cfg, rules, patterns, None, {"stop"})
    return {"up": up and not failed, "urls": urls, "ran": ran, "failed": failed}


# --- report, guard, Jira ----------------------------------------------------------------------------------------------

def report(t: Trail) -> dict[str, Any]:
    """The Proof of each AC-n, as the Review Pack and the Delivery Record show it."""
    state, data = t.load(), _load(t)
    round_ = _current(t, state, data)
    rows = _rows(t)
    results = _ac_results(t, round_)
    attached = {f["file"] for f in (round_ or {}).get("attached", [])}
    reviewing = state["state"] in ("gate-passed", "in-review")
    lines = ["| AC | Proof | Rows shown | What it shows | Files |", "|---|---|---|---|---|"]
    for ac, result in results.items():
        found = sorted((p for p in (round_ or {}).get("proofs", []) if ac in p["acs"]),
                       key=lambda p: min(map(_number, p["ecs"]), default=0))
        if not found:
            lines.append(f"| {ac} | **missing** | — | — | — |")
        for p in found:
            # Once accepted, the table goes in the Delivery Record: it names only the files its readers can open
            named = [f for f in p["files"] if reviewing or f["name"] in attached]
            kept = len(p["files"]) - len(named)
            files = "<br>".join([f"`{f['name']}`" + (" (on the DEV's machine only)" if f.get("local") else
                                                   " (attached)" if f["name"] in attached else "") for f in named]
                                + ([f"{kept} with the DEV"] if kept else []))
            shown = [ec for ec in p["ecs"] if ac in rows.get(ec, {}).get("acs", [])]
            # What people read is the outcome the rows ask for; the tests' names are in the pack's coverage table.
            if p["result"] == "none":
                tested_ = any(rows[ec]["tests"] for ec in shown)
                what = p["note"].rstrip(". ") + ("; its tests are listed for QA" if tested_ else "")
            else:
                what = p["note"] or "; ".join(dict.fromkeys(rows[ec]["then"] for ec in shown if rows[ec]["then"]))
            label = RESULT_LABELS[p["result"]] + (" (captured by the agent)" if p["result"] == "failed" and p["source"] == "agent" else "")
            lines.append(f"| {ac} | {'**' + label + '**' if p['result'] == 'failed' else label} | "
                         f"{', '.join(shown) or '—'} | {e2e._cell(what) or '—'} | {files or '—'} |")
        # An AC-n with a Proof of one row isn't shown whole: say which rows nobody can see
        seen = {ec for p in found for ec in p["ecs"]}
        unseen = [ec for ec, r in rows.items() if ac in r["acs"] and ec not in seen]
        if found and unseen:
            lines.append(f"| {ac} | not shown | {', '.join(unseen)} | its tests are listed for QA | — |")
    missing = [{"ac": ac, "rows": [{"ec": ec, "case": r["case"]} for ec, r in rows.items() if ac in r["acs"]]}
               for ac, result in results.items() if not result]
    return {"markdown": "\n".join(lines), "round": round_, "results": results, "missing": missing,
            "failed": [ac for ac, r in results.items() if r == "failed"],
            "flaky": (round_ or {}).get("first_run_failed", []), "broken": (round_ or {}).get("broken", ""),
            "folder": str(t.file(f"{FOLDER}/round-{round_['round']:02d}")) if round_ else ""}


def problems(t: Trail, state: dict[str, Any]) -> list[str]:
    """What stops 'gate-passed' → 'in-review': every AC-n has a result, from this gate round, and its files are as
    recorded. Whether a picture really shows the criterion is for the people at Output Review."""
    round_ = _current(t, state, _load(t))
    if round_ is None:
        return [f"no Proof for Quality Gate round {state.get('gate_runs', 0)}: run factoryctl proof run {t.id}"]
    out = [f"{ac} has no Proof: capture it (proof add), or say why nothing can show it (proof none)"
           for ac, result in _ac_results(t, round_).items() if not result]
    for p in round_["proofs"]:
        for f in p["files"]:
            path = _path(t, round_, f["name"])
            if not path.is_file():
                out.append(f"{p['id']}: {f['name']} is gone from {FOLDER}/round-{round_['round']:02d}/")
            elif _sha(path) != f["sha256"]:
                out.append(f"{p['id']}: {f['name']} changed since it was recorded")
    return out


def attach_plan(t: Trail) -> dict[str, Any]:
    """The files to attach to the Jira Source Issue, for the DEV to agree to. A Child Intent's go to its parent's."""
    state = _in_state(t, "in-review")
    round_ = _current(t, state, _load(t))
    if round_ is None:
        return {"issue": "", "files": [], "left_out": [], "reason": "this review has no Proof round (from before v2.24)"}
    root = state
    while root.get("parent"):
        root = Trail(t.cfg, root["parent"], anywhere=True).load()
    issue = root["source"] if root["source_type"] == "jira" else ""
    limit = t.cfg.get("proof", "max_file_mb")
    done = {f["file"] for f in round_.get("attached", [])}
    files, left_out = [], []
    for p in round_["proofs"]:
        for f in p["files"]:
            item = {"file": f["name"], "path": str(_path(t, round_, f["name"])), "acs": p["acs"], "result": p["result"],
                    "size": f["size"], "kind": f["kind"]}
            why = ("already attached" if f["name"] in done else "can't be cleaned of secrets" if f.get("local") else
                   f"larger than {limit} MB" if f["size"] > limit * 1024 * 1024 else
                   "not on this machine, or changed" if not _path(t, round_, f["name"]).is_file()
                   or _sha(_path(t, round_, f["name"])) != f["sha256"] else "")
            (left_out if why else files).append({**item, **({"why": why} if why else {})})
    return {"issue": issue, "round": round_["round"], "child": t.id if state.get("parent") else "", "files": files,
            "left_out": left_out, "reason": "" if issue else "the Source Issue is not in Jira"}


def attached(t: Trail, names: list[str]) -> dict[str, Any]:
    """Record the files the DEV had attached, so the Delivery Record can name them."""
    from . import commits
    plan = attach_plan(t)
    known = {f["file"] for f in plan["files"]}
    unknown = [n for n in names if n not in known]
    if not plan["issue"]:
        raise FactoryError(f"{t.id}: nothing to attach: {plan['reason']}")
    if not names or unknown:
        raise FactoryError(f"{t.id}: name the files attached, as proof attach lists them" +
                           (f": {', '.join(unknown)} is not one" if unknown else ""))
    data = _load(t)
    round_ = data["rounds"][-1]
    round_.setdefault("attached", []).extend({"file": n, "issue": plan["issue"], "at": now()} for n in dict.fromkeys(names))
    write_json(t.file(FILE), data)
    commits.commit_trails(t.cfg, [t.id], f"{t.id}: Proof round {round_['round']} attached to {plan['issue']}")
    return report(t)
