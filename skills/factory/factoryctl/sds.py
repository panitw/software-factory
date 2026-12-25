"""The SDS beyond one Intent's Publish (v2.16, ADR-0019): the people's pages of the Template Application Structure,
and the review and releases of a Service Request.

- `scaffold` lists the people's pages an App's space lacks, parents first, from `references/application-structure.toml`;
  the skill creates each through the Atlassian MCP and records it with `page`.
- `review` and `release` record a Service Request's review or a release to production in each App's ledger that has
  it, on a branch of their own made from the workspace's Base Branch without switching the checkout, and open its
  workspace pull request. Its change record and page 7 are then written again: locally on that branch, or through
  the same `publish next` / `publish page` loop as a Publish, with the Service Request as the ID."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import gitutil, intentbranch, mdhtml, techrecord
from .config import Config
from .util import FactoryError, check_id, now, read_json, today, write_json, write_text

CHN_RE = re.compile(r"^(?!SR-)[A-Z]{2,10}-?\d+$")  # the service desk's, such as CHG-3001 or CHG0030001
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
WORKTREE = "sds-worktree"


# --- the people's pages of the template ---------------------------------------------------------------------------
def _app(cfg: Config, app: str) -> dict[str, Any]:
    found = next((a for a in cfg.apps if a["name"] == app), None)
    if found is None:
        raise FactoryError(f"no App {app!r} in factory.toml")
    return found


def _people_pages() -> list[dict[str, Any]]:
    return list(techrecord.structure()["pages"])


def scaffold(cfg: Config, app: str, have: list[str]) -> dict[str, Any]:
    """The template's pages the App's space lacks, parents first: key, title, parent key and HTML. `have`: the keys
    the skill's search of the space found. The root is listed first when the App has none."""
    _app(cfg, app)
    ledger = techrecord.load_ledger(cfg, app)
    known = set(have) | set(ledger.get("template", {})) | {k for k, v in techrecord.TEMPLATE_KEYS.items()
                                                            if v in ledger["pages"]["confluence"]}
    if cfg.root_page(app):
        known.add("root")
    keys = {p["key"] for p in _people_pages()} | {"root"}
    unknown = sorted(set(have) - keys)
    if unknown:
        raise FactoryError(f"--have names keys the template doesn't have: {', '.join(unknown)}")
    pages = []
    if "root" not in known:
        title = techrecord.structure()["root_title"].format(app=app)
        pages.append({"key": "root", "title": title, "parent": "",
                      "html": mdhtml.render(f"The SDS of {app}, laid out as the Template Application "
                                            "Structure. People write its overview here.\n")})
    for page in _people_pages():
        if page["key"] in known:
            continue
        pages.append({"key": page["key"], "title": page["title"], "parent": page["parent"],
                      "html": mdhtml.render(page["body"] or ""), **({"publish": True} if page.get("publish") else {})})
    return {"app": app, "space": cfg.space(app), "pages": pages,
            "next": f"create each page in space {cfg.space(app) or '<the App space>'} under its parent, then "
                    f"'factoryctl sds page {app} <key> --page-id <id>'" if pages else "every page is there"}


def record(cfg: Config, app: str, key: str, page_id: str) -> dict[str, Any]:
    """Record the ID of a people's page of the template; the root also becomes the App's confluence_root."""
    from . import workspace
    _app(cfg, app)
    if not re.fullmatch(r"\d+", page_id or ""):
        raise FactoryError(f"--page-id must be a Confluence page ID (digits), got {page_id!r}")
    keys = {p["key"] for p in _people_pages()} | {"root"}
    if key not in keys:
        raise FactoryError(f"{key!r} isn't a page of the template: one of root, {', '.join(sorted(keys - {'root'}))}")
    ledger = techrecord.load_ledger(cfg, app)
    ledger.setdefault("template", {})[key] = page_id
    techrecord.save_ledger(cfg, app, ledger)
    if key == "root":
        workspace.set_app_value(cfg.root, app, "confluence_root", page_id)
    return {"app": app, "key": key, "page_id": page_id,
            "next": "commit factory.toml and .software-factory/sds/ when every page is recorded"}


# --- v2.21: sequence diagrams designed before the repo had an api_spec ------------------------------------------
def _methods(cfg: Config, app: str) -> dict[str, dict[str, Any]]:
    """`<repo> <METHOD> <path>` → the repo's merged spec, for each method of each api_spec of the App's repos."""
    out: dict[str, dict[str, Any]] = {}
    for repo in sorted(r for r, info in cfg.repos.items() if info["app"] == app and cfg.api_specs(r)):
        spec = techrecord.merged_spec(cfg, repo, {})
        for e in (spec.endpoints or {}) if spec else {}:
            out[f"{repo} {e}"] = {"repo": repo, "endpoint": e}
    return out


def sequences(cfg: Config, app: str) -> dict[str, Any]:
    """The sequence diagrams of the App's delivered Intents that no API method shows, and the methods that have no
    sequence diagram. A diagram is tied to a method by the API column of its Intent's Diagrams table, which stays
    empty while the repo has no api_spec: its method page then never shows it."""
    _app(cfg, app)
    from .paths import trail_dir
    cur = techrecord.load_ledger(cfg, app)["current"]
    shown = {(e["intent"], e.get("file")) for key in cur["sequences"] for e in techrecord.method_sequences(cur, key)}
    none = {(e["intent"], e["file"]) for e in cur.get(NO_METHOD, [])}
    untied, declined = [], []
    for iid in sorted(cur["intents"], key=lambda i: (cur["intents"][i].get("date", ""), i)):
        if not (trail_dir(cfg, iid) / "state.json").is_file():
            continue
        trail = techrecord.Trail(cfg, iid)
        apis = techrecord.diagram_apis(trail)
        for path, kind, _ in techrecord.diagrams(trail):
            if kind == "sequence" and path.name not in apis and (iid, path.name) not in shown:
                (declined if (iid, path.name) in none else untied).append(
                    {"intent": iid, "file": path.name, "date": cur["intents"][iid].get("date", ""),
                     "path": _rel(cfg, path)})
    methods = _methods(cfg, app)
    return {"app": app, "untied": untied, "declined": declined,
            "without": [m for m in methods if not techrecord.method_sequences(cur, m)],
            "next": (f"factoryctl sds tie {app} <INTENT> <file> --api \"<repo> <METHOD> <path>\" for each diagram the "
                     "DEV ties to the one method it follows, and --none for each the DEV leaves on its Intent's page"
                     if untied else "nothing to ask: every delivered sequence diagram is tied, or the DEV left it on "
                                    "its Intent's page")}


def _rel(cfg: Config, path: Path) -> str:
    """The diagram's path from the top of the workspace, to read it (v2.22)."""
    try:
        return path.relative_to(cfg.root).as_posix()
    except ValueError:
        return str(path)


def _off_intent_branch(cfg: Config, what: str) -> None:
    """v2.22: a ledger change outside any Intent is a change of its own, not part of an Intent Branch's pull request."""
    if not intentbranch.active(cfg):
        return
    here = intentbranch.current(cfg)
    if here and here != intentbranch.base(cfg) and intentbranch.pattern(cfg).match(here):
        raise FactoryError(f"the workspace is on {here}, an Intent Branch: {what} on the Base Branch "
                           f"({intentbranch.base(cfg)}) or a branch of its own, so the change merges through its own "
                           "workspace pull request")


# v2.23: the delivered sequence diagrams the DEV said no method's page shows, so `sds sequences` doesn't ask again
NO_METHOD = "no_method"


def _ledger_of(cfg: Config, app: str, iid: str) -> dict[str, Any]:
    _app(cfg, app)
    _off_intent_branch(cfg, "tie diagrams")
    ledger = techrecord.load_ledger(cfg, app)
    if iid not in ledger["current"]["intents"]:
        raise FactoryError(f"{iid} has delivered nothing to App {app}")
    return ledger


def _sequence_file(cfg: Config, iid: str, file: str) -> tuple[Path, str]:
    """The Intent's sequence diagram named `file` in its design/, checked."""
    from .paths import trail_dir
    if not (trail_dir(cfg, iid) / "state.json").is_file():
        raise FactoryError(f"{iid} has no trail in this workspace")
    found = {p.name: (p, k) for p, k, _ in techrecord.diagrams(techrecord.Trail(cfg, iid))}
    name = Path(file).name
    if name not in found or found[name][1] != "sequence":
        raise FactoryError(f"{iid} has no sequence diagram {name} in design/: "
                           + (", ".join(n for n, (_, k) in found.items() if k == "sequence") or "it has none"))
    return found[name][0], name


def no_method(cfg: Config, app: str, iid: str, file: str, undo: bool = False) -> dict[str, Any]:
    """v2.23: record that the DEV leaves a delivered sequence diagram on its Intent's page only, such as a flow
    across several calls or one a later design made obsolete: `sds sequences` no longer asks about it. `undo`
    asks about it again. No page changes."""
    ledger = _ledger_of(cfg, app, iid)
    cur = ledger["current"]
    name = Path(file).name
    known = any((e["intent"], e["file"]) == (iid, name) for e in cur.get(NO_METHOD, []))
    if undo:
        if not known:
            raise FactoryError(f"{iid} {name} was not left on its Intent's page")
        _drop_no_method(cur, iid, name)
    elif not known:
        _, name = _sequence_file(cfg, iid, file)
        tied = [k for k in cur["sequences"] if any((e["intent"], e.get("file")) == (iid, name)
                                                   for e in techrecord.method_sequences(cur, k))]
        if tied:
            raise FactoryError(f"{iid} {name} is shown on {', '.join(tied)}'s page: untie it first")
        cur[NO_METHOD] = sorted(cur.get(NO_METHOD, []) + [{"intent": iid, "file": name, "at": today()}],
                                key=lambda e: (e["intent"], e["file"]))
    changed = undo or not known
    if changed:
        techrecord.save_ledger(cfg, app, ledger)
    return {"app": app, "intent": iid, "file": name, "none": not undo, "changed": changed,
            "next": f"'factoryctl sds sequences {app}' {'asks about it again' if undo else 'no longer asks about it'}"}


def _drop_no_method(cur: dict[str, Any], iid: str, name: str) -> bool:
    """Take a diagram off the DEV's no-method list; False when it wasn't on it."""
    left = [e for e in cur.get(NO_METHOD, []) if (e["intent"], e["file"]) != (iid, name)]
    if len(left) == len(cur.get(NO_METHOD, [])):
        return False
    if left:
        cur[NO_METHOD] = left
    else:
        del cur[NO_METHOD]
    return True


def _tie_args(cfg: Config, app: str, iid: str, api: str) -> tuple[dict[str, Any], str, str]:
    """The App's ledger, and the method's key and page key, checked."""
    ledger = _ledger_of(cfg, app, iid)
    m = techrecord.API_RE.match(api.strip("` "))
    if not m:
        raise FactoryError(f"--api is '<repo> <METHOD> <path>', such as 'pay-api POST /payments', got {api!r}")
    repo, method, path = m.group(1), m.group(2).upper(), m.group(3)
    if repo not in cfg.repos or cfg.app_of(repo) != app:
        raise FactoryError(f"{repo} is not a repo of App {app}")
    return ledger, f"{repo} {method} {path}", techrecord.endpoint_page_key(repo, method, path)


def tie(cfg: Config, app: str, iid: str, file: str, api: str) -> dict[str, Any]:
    """Show a delivered Intent's sequence diagram on a method's page (v2.21): the DEV ties a diagram designed while
    the repo had no api_spec. A method's page shows each diagram tied to it, newest first. It shows it from the
    App's next Publish; the Intent's trail is history and stays as it is."""
    ledger, key, page = _tie_args(cfg, app, iid, api)
    path, name = _sequence_file(cfg, iid, file)
    repo = key.split(" ", 1)[0]
    if not cfg.api_specs(repo):
        raise FactoryError(f"{repo} has no api_spec: 'factoryctl workspace add-app {app} --api-spec {repo}=<file>' first")
    if key not in _methods(cfg, app):
        raise FactoryError(f"{repo}'s api_spec on its Base Branch has no method {key.split(' ', 1)[1]}")
    cur = ledger["current"]
    dropped = _drop_no_method(cur, iid, name)  # the DEV left it on its Intent's page before, and changed their mind
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n").strip("\n")
    changed = techrecord.add_sequence(cur, key, iid, name, text, cur["intents"][iid].get("date") or today(),
                                      tied=today())
    if changed or dropped:
        techrecord.save_ledger(cfg, app, ledger)
    return {"app": app, "method": key, "intent": iid, "file": name, "page": page, "changed": changed,
            "shown": [f"{e['intent']} {e.get('file')}" for e in techrecord.method_sequences(cur, key)],
            "next": f"tie the others, then 'factoryctl sds pages {app}' writes the method pages now (else the App's "
                    "next Publish does)"}


def untie(cfg: Config, app: str, iid: str, file: str, api: str) -> dict[str, Any]:
    """Take one Intent's sequence diagram off a method's page (v2.21), such as one a later design made obsolete."""
    ledger, key, page = _tie_args(cfg, app, iid, api)
    cur = ledger["current"]
    name = Path(file).name
    left = [e for e in techrecord.method_sequences(cur, key) if (e["intent"], e.get("file")) != (iid, name)]
    if len(left) == len(techrecord.method_sequences(cur, key)):
        raise FactoryError(f"{key}'s page shows no {iid} {name}: "
                           + (", ".join(f"{e['intent']} {e.get('file')}" for e in techrecord.method_sequences(cur, key))
                              or "it has no sequence diagram"))
    if left:
        cur["sequences"][key] = left
    else:
        del cur["sequences"][key]
    techrecord.save_ledger(cfg, app, ledger)
    return {"app": app, "method": key, "page": page, "shown": [f"{e['intent']} {e.get('file')}" for e in left],
            "next": f"'factoryctl sds pages {app}' writes the method's page now (else the App's next Publish does)"}


# --- v2.22: the App's 4.6 pages written again after a tie, without an Intent's Publish ----------------------------
def pages(cfg: Config, app: str) -> dict[str, Any]:
    """The pages under 4.6 whose text a tie or untie changed, or that are otherwise stale, written now: on a local
    target to <local_dir>/<APP>/, on Confluence through `publish next|page|mark <APP>`, which records each in the
    App's ledger as Publish does. Nothing else of the SDS changes, and no Intent is published."""
    from .paths import trail_dir
    from .publish import HELD
    from .trail import all_intents
    _app(cfg, app)
    _off_intent_branch(cfg, "write the pages")
    kind = cfg.get("publish", "target")
    if kind == "confluence" and cfg.get("publish", "diagrams") == "image":
        raise FactoryError("with [publish] diagrams = \"image\" the pages go with an Intent's Publish, which renders "
                           "their diagrams: they are written at the App's next Publish")
    busy = []
    for s in all_intents(cfg):
        targets = (read_json(trail_dir(cfg, s["id"]) / "publish.json") or {}).get("targets", {})
        info = targets.get(f"{kind}:{app}")
        if s["state"] == "merged" and info and info["status"] not in ("ok", HELD):
            busy.append(s["id"])
    if busy:
        raise FactoryError(f"{', '.join(busy)} {'is' if len(busy) == 1 else 'are'} being published to {app}, and "
                           "that Publish writes these pages too: finish it first")
    ledger = techrecord.load_ledger(cfg, app)
    if not ledger["pages"][kind]:
        raise FactoryError(f"{app}'s SDS has no pages yet: its first Publish writes them")
    merged = {r: techrecord.merged_spec(cfg, r, {}) for r, info in cfg.repos.items()
              if info["app"] == app and cfg.api_specs(r)}
    baseline = [r for r, spec in sorted(merged.items()) if spec and r not in ledger["current"]["api"]]
    for repo in baseline:  # given its api_spec since the App's last Publish: the methods it has already
        techrecord.update_api(ledger, merged[repo], "", today())
    built = techrecord.api_pages(cfg, app, ledger, merged)
    for page in built:  # the page stays the page of the Intent that last wrote it
        page.intent = ledger["pages"][kind].get(page.key, {}).get("intent", "")
    get = lambda a: ledger if a == app else techrecord.load_ledger(cfg, a)  # noqa: E731
    stale = [p for p in built if techrecord.needs_write(p, get, app, kind)]
    out: dict[str, Any] = {"app": app, "target": kind, "pages": [{"key": p.key, "title": p.title} for p in stale],
                           "baseline": baseline}
    if baseline:
        techrecord.save_ledger(cfg, app, ledger)
    if not stale:
        return {**out, "next": f"nothing to write: {app}'s pages under 4.6 are up to date"}
    if kind == "local":
        written = _write_local(cfg, app, ledger, stale)
        return {**out, "written": [w.relative_to(cfg.root).as_posix() for w in written],
                "next": "commit .software-factory/sds/ and the pages written"}
    techrecord.save_manifest(cfg, app, app, kind, stale)
    write_json(cache_dir(cfg, app) / "publish.json",
               {"targets": {f"confluence:{app}": {"status": "pending"}}, "ledger": True, "at": now()})
    return {**out, "next": f"factoryctl publish next {app} {app}"}


# --- review and release of a Service Request ----------------------------------------------------------------------
def _git(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def branch_name(srid: str, chn: str = "") -> str:
    return f"chore/sds-{srid}-release-{chn}" if chn else f"chore/sds-{srid}-review"


def cache_dir(cfg: Config, srid: str) -> Path:
    """Where a review or release keeps the pages it writes to Confluence (`publish next <SR>`)."""
    return cfg.factory_dir / "cache" / "publish" / f"sds-{srid}"


def is_service_request(cfg: Config, ident: str) -> bool:
    """Whether `publish next|page|mark <ident>` is for a review or release: the ID names one being written, and no
    Intent is being published under it."""
    from .paths import trail_dir
    state = read_json(trail_dir(cfg, ident) / "state.json") if re.fullmatch(r"[A-Za-z0-9.-]+", ident) else None
    if state and state.get("state") == "merged":
        return False
    return (cache_dir(cfg, ident) / "publish.json").is_file()


def review(cfg: Config, srid: str, by: str, date: str = "") -> dict[str, Any]:
    if not by.strip():
        raise FactoryError("give --by: who reviewed the change record")
    date = date or today()
    if not DATE_RE.match(date):
        raise FactoryError(f"--date is YYYY-MM-DD, got {date!r}")

    def change(entry: dict[str, Any]) -> str:
        entry["review"] = {"by": by.strip(), "date": date, "at": now()}
        if entry.get("status") != "Live":
            entry["status"] = "Approved"
        return f"reviewed by {by.strip()} on {date}"
    return _record(cfg, srid, branch_name(srid), change)


def release(cfg: Config, srid: str, chn: str, date: str) -> dict[str, Any]:
    if not CHN_RE.match(chn or ""):
        raise FactoryError(f"--change is a Change Number, capital letters and digits, such as CHG-3001, got {chn!r}")
    if not DATE_RE.match(date or ""):
        raise FactoryError(f"--date is the date of the release to production, YYYY-MM-DD, got {date!r}")

    def change(entry: dict[str, Any]) -> str:
        if not any(r["chn"] == chn for r in entry.setdefault("releases", [])):
            entry["releases"].append({"chn": chn, "date": date})
        entry["status"] = "Live"
        return f"released to production as {chn} on {date}"
    return _record(cfg, srid, branch_name(srid, chn), change)


def _record(cfg: Config, srid: str, branch: str, change: Any) -> dict[str, Any]:
    from .trail import Trail, all_intents
    check_id(srid)
    if not intentbranch.active(cfg):
        raise FactoryError("a review or release is recorded on a branch of its own: the Factory Workspace must be a "
                           "git repo")
    if any(name == branch for name, _ in intentbranch._refs(cfg)):
        raise FactoryError(f"{branch} already exists: it records this already; merge its pull request (or delete "
                           "the branch to record it again)")
    start = intentbranch.start_point(cfg)
    tree = cfg.factory_dir / "cache" / WORKTREE
    if tree.exists():  # left by a run that stopped half-way: it is only ever ours
        _git(cfg.root, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(tree, ignore_errors=True)
    _git(cfg.root, "worktree", "prune")
    added = _git(cfg.root, "worktree", "add", "--quiet", "-b", branch, str(tree), start)
    if added.returncode != 0:
        raise FactoryError(f"cannot start {branch} from {start}: {added.stderr.strip()[:300]}")
    try:
        there = Config(tree, cfg.data)
        open_ = sorted((s["id"], s["state"]) for s in all_intents(there)
                       if s["state"] not in ("published", "broken-down")
                       and techrecord.service_request_id(Trail(there, s["id"]))[0] == srid)
        if open_:
            names = ", ".join(f"{i} ({state})" for i, state in open_)
            raise FactoryError(f"{srid}: not published yet on {start}: {names}. Nothing was recorded: deliver "
                               f"{'it' if len(open_) == 1 else 'them'} first, then record the review or release "
                               "once every Intent of the Service Request is published and merged")
        apps, note, written = [], "", []
        for app in sorted(a["name"] for a in cfg.apps):
            if not (techrecord.ledger_file(there, app).is_file() or techrecord.legacy_ledger_file(there, app).is_file()):
                continue
            ledger = techrecord.load_ledger(there, app)
            entry = ledger["current"].get("service_requests", {}).get(srid)
            if entry is None:
                continue
            note = change(entry)
            techrecord.save_ledger(there, app, ledger)
            written += techrecord.ledger_paths(there, app)
            apps.append(app)
            pages = techrecord.sr_pages(there, app, ledger, srid)
            for p in pages:
                p.intent = srid
            if cfg.get("publish", "target") == "confluence":
                techrecord.save_manifest(cfg, srid, app, "confluence", pages)
            else:
                written += _write_local(there, app, ledger, pages)
        if not apps:
            raise FactoryError(f"no App's SDS on {start} has a Service Request {srid}: it is recorded once one of its "
                               "Intents is published")
        rels = [p.relative_to(tree).as_posix() for p in written if p.exists() or _git(
            tree, "ls-files", "--error-unmatch", "--", p.relative_to(tree).as_posix()).returncode == 0]
        _git(tree, "add", "-A", "--", *rels)
        message = f"{srid}: {note}"
        committed = _git(tree, "commit", "--quiet", "-m", message, "--", *rels)
        if committed.returncode != 0:
            raise FactoryError(f"cannot commit on {branch}: {(committed.stderr or committed.stdout).strip()[:300]}")
    except FactoryError:
        _git(cfg.root, "worktree", "remove", "--force", str(tree))
        _git(cfg.root, "branch", "-D", branch)
        raise
    _git(cfg.root, "worktree", "remove", "--force", str(tree))
    out: dict[str, Any] = {"service_request": srid, "apps": apps, "branch": branch, "recorded": note}
    if cfg.get("publish", "target") == "confluence":
        targets = {f"confluence:{app}": {"status": "pending"} for app in apps}
        write_json(cache_dir(cfg, srid) / "publish.json", {"targets": targets, "branch": branch, "at": now()})
        out["next"] = f"factoryctl publish next {srid} {apps[0]}"
    out["pr"] = _pull_request(cfg, branch, message)
    return out


def _write_local(cfg: Config, app: str, ledger: dict[str, Any], pages: list[techrecord.Page]) -> list[Path]:
    """The change record and page 7 written again under <local_dir>/<APP>/, on the review's or release's branch."""
    folder = cfg.root / cfg.get("publish", "local_dir") / app
    out = []
    for page in pages:
        dest = folder / page.local
        write_text(dest, techrecord.local_markdown(page, app, lambda a: ledger if a == app else
                                                   techrecord.load_ledger(cfg, a)))
        ledger["pages"]["local"][page.key] = {"id": dest.relative_to(cfg.root).as_posix(), "title": page.title,
                                              "parent": page.parent, "digest": page.digest, "intent": page.intent,
                                              "at": now()}
        out.append(dest)
    techrecord.save_ledger(cfg, app, ledger)
    from . import commits
    return commits.committable(cfg, out)


def _pull_request(cfg: Config, branch: str, title: str) -> str:
    from .housekeeping import _gh
    base = intentbranch.base(cfg)
    if cfg.get("workspace", "git_host") != "github" or not gitutil.has_origin(cfg.root):
        return f"local branch {branch} in the workspace (merge into {base})"
    gitutil.git(cfg.root, "push", "--quiet", "-u", "origin", branch)
    url = _gh(["pr", "create", "--base", base, "--head", branch, "--title", title, "--body",
               f"{title}.\n\nMade by `factoryctl publish` (Software Factory v2.16): it changes only the SDS ledgers"
               " and the pages written from them. Publish waits for it to merge.\n"], cfg.root)
    return url.splitlines()[-1]


# --- writing the pages of a review or release to Confluence --------------------------------------------------------
def _done(cfg: Config, srid: str) -> dict[str, Any]:
    return read_json(cache_dir(cfg, srid) / "publish.json") or {"targets": {}}


def _pending(cfg: Config, srid: str, app: str) -> list[techrecord.Page]:
    """The pages the review or release changed that aren't written yet: their digest is neither the one the
    workspace's ledger recorded nor the one written since."""
    done = _done(cfg, srid).get("written", {}).get(app, {})
    known = techrecord.load_ledger(cfg, app)["pages"]["confluence"]
    return [p for p in techrecord.load_manifest(cfg, srid, app)
            if done.get(p.key) != p.digest and known.get(p.key, {}).get("digest") != p.digest]


def _writable(cfg: Config, srid: str, app: str) -> list[techrecord.Page]:
    if f"confluence:{app}" not in _done(cfg, srid)["targets"]:
        raise FactoryError(f"{srid} has no change record of {app} to write (run 'factoryctl publish review' or "
                           "'publish release' first, or 'factoryctl sds pages <APP>' for an App's pages under 4.6)")
    return _pending(cfg, srid, app)


def _ids_of(cfg: Config, srid: str, app: str, page: techrecord.Page) -> tuple[str | None, str | None]:
    """The page's own ID and its parent's, from the ledger or from what this review or release wrote."""
    from .publish import parent_page_id
    ledger = techrecord.load_ledger(cfg, app)
    new = _done(cfg, srid).get("ids", {}).get(app, {})
    return (ledger["pages"]["confluence"].get(page.key, {}).get("id") or new.get(page.key),
            parent_page_id(cfg, ledger, app, page.parent) or new.get(page.parent))


def _page_out(cfg: Config, srid: str, app: str, page: techrecord.Page) -> dict[str, Any]:
    page_id, parent_id = _ids_of(cfg, srid, app, page)
    out = {"app": app, "key": page.key, "title": page.title, "parent_id": parent_id, "page_id": page_id,
           "html": techrecord.confluence_html(cfg, page, lambda a: techrecord.load_ledger(cfg, a))}
    if cfg.space(app):  # v2.22: as Publish gives it, for a page to create
        out["space"] = cfg.space(app)
    if not page_id:
        out.update(adopt="ask", banner=techrecord.BANNER_START)
    return out


def next_page(cfg: Config, srid: str, app: str) -> dict[str, Any]:
    pending = _writable(cfg, srid, app)
    if not pending:
        return {"done": True, "app": app, "next": f"factoryctl publish mark {srid} confluence:{app} ok"}
    return {"done": False, **_page_out(cfg, srid, app, pending[0]), "remaining": len(pending)}


def next_pages(cfg: Config, srid: str, app: str) -> dict[str, Any]:
    """Every page that can be written now (v2.31). These pages aren't written again for their links, so one that links
    to a page of the same batch without an ID waits for the next batch."""
    from .publish import batch, pages_out
    pending = _writable(cfg, srid, app)
    before: set[str] = set()

    def ready(page: techrecord.Page) -> bool:
        own, parent = _ids_of(cfg, srid, app, page)
        waits = before & set(techrecord.unresolved(page.markdown, lambda a: techrecord.load_ledger(cfg, a)))
        before.add(f"{app}/{page.key}")
        return bool(own or parent) and not waits
    return pages_out(srid, app, pending, batch(pending, lambda page: _page_out(cfg, srid, app, page), ready))


def record_page(cfg: Config, srid: str, app: str, key: str, page_id: str) -> dict[str, Any]:
    return {"key": key, "page_id": page_id, **record_pages(cfg, srid, app, {key: page_id})}


def record_pages(cfg: Config, srid: str, app: str, ids: dict[str, str]) -> dict[str, Any]:
    """Record pages of a review or release as written, all or none: kept in the cache, not the ledger, which the
    branch holds."""
    from .publish import find_pages
    pages = find_pages(techrecord.load_manifest(cfg, srid, app), ids, f"what {srid} writes for {app}")
    data = _done(cfg, srid)
    for page in pages:
        data.setdefault("written", {}).setdefault(app, {})[page.key] = page.digest
        data.setdefault("ids", {}).setdefault(app, {})[page.key] = ids[page.key]
    if data.get("ledger"):  # v2.22: `sds pages`, on no branch of its own, records the page as Publish does
        ledger = techrecord.load_ledger(cfg, app)
        for page in pages:
            known = ledger["pages"]["confluence"].get(page.key, {})
            ledger["pages"]["confluence"][page.key] = {
                **known, "id": ids[page.key], "title": page.title, "parent": page.parent, "digest": page.digest,
                "intent": known.get("intent", page.intent), "at": now()}
            ledger["pages"]["confluence"][page.key].pop("unresolved", None)
        techrecord.save_ledger(cfg, app, ledger)
    write_json(cache_dir(cfg, srid) / "publish.json", data)
    left = len(_pending(cfg, srid, app))
    return {"remaining": left, "next": f"factoryctl publish next {srid} {app}" if left else
                                       f"factoryctl publish mark {srid} confluence:{app} ok"}


def mark(cfg: Config, srid: str, target: str, status: str, detail: str = "") -> dict[str, Any]:
    if status not in ("ok", "failed"):
        raise FactoryError("status must be 'ok' or 'failed'")
    data = _done(cfg, srid)
    if target not in data["targets"]:
        raise FactoryError(f"unknown target {target!r} of {srid}")
    app = target.partition(":")[2]
    if status == "ok" and _pending(cfg, srid, app):
        raise FactoryError(f"{target} has pages not written yet: 'factoryctl publish next {srid} {app}' gives the next one")
    data["targets"][target] = {"status": status, "detail": detail, "at": now()}
    write_json(cache_dir(cfg, srid) / "publish.json", data)
    left = [t for t, info in data["targets"].items() if info["status"] != "ok"]
    return {"targets": data["targets"], "branch": data.get("branch"),
            "next": f"factoryctl publish next {srid} {left[0].partition(':')[2]}" if left else
                    f"merge the pull request of {data.get('branch')}" if data.get("branch") else
                    "commit .software-factory/sds/"}


# --- v2.19 (ADR-0022): /factory <PARENT> publish, the pages of a parent's held Child Intents -------------------------
def children_branch(parent: str) -> str:
    return f"chore/sds-{parent}-publish"


def _run_dir(cfg: Config, parent: str) -> Path:
    return cfg.factory_dir / "cache" / "publish" / f"children-{parent}"


def _cdata(cfg: Config, parent: str) -> dict[str, Any]:
    return read_json(_run_dir(cfg, parent) / "publish.json") or {"targets": {}}


def children_run(cfg: Config, ident: str) -> str:
    """The parent whose held Child Intents' pages `publish next|page|mark <ident>` writes: planned, and its branch
    not made yet. Empty otherwise."""
    if not re.fullmatch(r"[A-Za-z0-9.-]+", ident or ""):
        return ""
    data = read_json(_run_dir(cfg, ident) / "publish.json")
    return ident if data and data.get("targets") and not data.get("pr") else ""


class _AtBase(Config):
    """The workspace as the Base Branch has it, in a worktree, with the App repos of the workspace's own checkout:
    a worktree has no submodules checked out, and the pages read the repos' history."""
    def __init__(self, root: Path, cfg: Config):
        super().__init__(root, cfg.data)
        self._repos = cfg.root

    def repo_path(self, name: str) -> Path:
        return self._repos / name


def _manifest_id(parent: str) -> str:
    return f"children-{parent}"


def _snapshot(cfg: Config, parent: str, app: str) -> Path:
    return _run_dir(cfg, parent) / f"ledger-{app}.json"


def _cledgers(cfg: Config, parent: str, data: dict[str, Any], base: dict[str, Any] | None = None) -> Any:
    """Each App's ledger as the plan read it at the Base Branch, with the pages written since. `base`: ledgers the
    plan has read but not saved yet."""
    cache: dict[str, dict[str, Any]] = {}

    def get(app: str) -> dict[str, Any]:
        if app not in cache:
            cache[app] = json.loads(json.dumps((base or {})[app])) if app in (base or {}) else \
                read_json(_snapshot(cfg, parent, app)) or techrecord.load_ledger(cfg, app)
            for key, entry in data.get("written", {}).get(app, {}).items():
                cache[app]["pages"]["confluence"][key] = entry
        return cache[app]
    return get


def plan_children(cfg: Config, parent: str) -> dict[str, Any]:
    """Plan the pages of the parent's held Child Intents, as the Base Branch has them: what its last Child Intent's
    Publish would write for them. The skill writes them with `publish next|page <PARENT>`; the last `publish mark`
    records them in the ledgers on chore/sds-<PARENT>-publish and opens its workspace pull request."""
    from .publish import held_children, large_pages
    from .trail import Trail
    check_id(parent)
    state = Trail(cfg, parent).load()
    if state["state"] != "broken-down" or not state.get("children"):
        raise FactoryError(f"{parent} is {state['state']}: `publish plan {parent}` writes the pages of a broken-down "
                           "parent's Child Intents while its other Child Intents are under way")
    if cfg.get("publish", "target") != "confluence":
        raise FactoryError("only Confluence pages are held (publish.target is local): each Child Intent's Publish "
                           "wrote its pages already")
    if cfg.get("publish", "diagrams") == "image":
        raise FactoryError("with publish.diagrams = 'image', the held pages are written by the last Child Intent's "
                           f"Publish of {parent}, not before")
    if not intentbranch.active(cfg):
        raise FactoryError("the pages are recorded on a branch of their own: the Factory Workspace must be a git repo")
    branch = children_branch(parent)
    if any(name == branch for name, _ in intentbranch._refs(cfg)):
        raise FactoryError(f"{branch} already exists: merge its pull request (or delete the branch to write the "
                           "pages again)")
    start = intentbranch.start_point(cfg)
    others = intentbranch.unmerged_publishes(cfg, start)
    if others:
        raise FactoryError(f"other branches changed an SDS ledger and aren't merged into {start} yet: "
                           f"{', '.join(others)}. Publish runs one at a time: once they merge, run this again")
    sha = gitutil.git(cfg.root, "rev-parse", f"{start}^{{commit}}").strip()
    tree = cfg.factory_dir / "cache" / WORKTREE
    if tree.exists():
        _git(cfg.root, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(tree, ignore_errors=True)
    _git(cfg.root, "worktree", "prune")
    added = _git(cfg.root, "worktree", "add", "--quiet", "--detach", str(tree), sha)
    if added.returncode != 0:
        raise FactoryError(f"cannot read {start}: {added.stderr.strip()[:300]}")
    try:
        there = _AtBase(tree, cfg)
        from .paths import trail_dir
        if not (trail_dir(there, parent) / "state.json").is_file():
            raise FactoryError(f"{parent}'s Intent Branch hasn't merged into {start} yet: its Child Intents start "
                               "once it has")
        held = held_children(there, parent, unwritten=True)
        if not held:
            raise FactoryError(f"no Child Intent of {parent} published on {start} has Confluence pages still held: "
                               "there is nothing to write")
        old = _cdata(cfg, parent)  # an earlier plan: the pages it wrote are kept, and skipped when unchanged
        data: dict[str, Any] = {"parent": parent, "children": sorted(held), "start": sha, "targets": {},
                                "written": old.get("written", {}) if old.get("parent") == parent else {},
                                "at": now()}
        counts: dict[str, int] = {}
        large: list[dict[str, Any]] = []
        over: list[dict[str, Any]] = []
        staged = []
        notes = []
        for app in sorted({a for apps in held.values() for a in apps}):
            ledger = techrecord.load_ledger(there, app)
            merged = {repo: techrecord.merged_spec(cfg, repo, {}) for repo, info in sorted(cfg.repos.items())
                      if info["app"] == app and cfg.api_specs(repo)}
            built = techrecord.build_children(there, app, ledger, merged, parent)
            get = _cledgers(cfg, parent, data, {app: ledger})
            need = [p for p in built if techrecord.needs_write(p, get, app)]
            staged.append((app, ledger, built))
            data["targets"][f"confluence:{app}"] = {"status": "pending"}
            counts[app] = len(need)
            warned, refused = large_pages(cfg, app, need, get)
            large += warned
            over += refused
            srid = techrecord.sr_of(ledger["current"], parent)
            if not ledger["current"]["service_requests"].get(srid, {}).get("found", True):
                notes.append(f"no Service Request was found for {parent}: its change record in {app} is [{srid}], "
                             "under the parent's own ID")
    finally:
        _git(cfg.root, "worktree", "remove", "--force", str(tree))
    if over:  # v2.19: before the plan is saved, so no page is written for it
        from .publish import too_large
        raise too_large(parent, over, cfg.get("publish", "max_page_kb"))
    for app, ledger, built in staged:
        write_json(_snapshot(cfg, parent, app), ledger)
        techrecord.save_manifest(cfg, _manifest_id(parent), app, "confluence", built)
    write_json(_run_dir(cfg, parent) / "publish.json", data)
    first = next(iter(counts))
    out = {"parent": parent, "children": data["children"], "apps": list(counts), "pages": counts, "branch": branch,
           "next": f"factoryctl publish next {parent} {first}"}
    if large:
        out["large_pages"] = large
    if notes:
        out["notes"] = notes
    return out


def body_children(cfg: Config, parent: str, app: str, key: str) -> str:
    """A page's body again, in the run of `/factory <PARENT> publish` (diagrams are Mermaid macros there)."""
    data = _cdata(cfg, parent)
    _ctarget(data, parent, app)
    page = next((p for p in techrecord.load_manifest(cfg, _manifest_id(parent), app) if p.key == key), None)
    if page is None:
        raise FactoryError(f"no page {key!r} in what {parent} writes for {app}")
    get = _cledgers(cfg, parent, data)
    techrecord.save_given(cfg, _manifest_id(parent), app, [page], get)
    return techrecord.confluence_html(cfg, page, get)


def children_progress(cfg: Config, parent: str) -> dict[str, Any]:
    """For `status` (v2.19): a `/factory <PARENT> publish` under way: the pages it wrote, not recorded yet."""
    data = _cdata(cfg, parent)
    if data.get("parent") != parent or data.get("branch"):
        return {}
    written = sum(len(pages) for pages in data.get("written", {}).values())
    return {"written": written} if written else {}


def _cpending(cfg: Config, parent: str, app: str, data: dict[str, Any]) -> list[techrecord.Page]:
    get = _cledgers(cfg, parent, data)
    pending = [p for p in techrecord.load_manifest(cfg, _manifest_id(parent), app)
               if techrecord.needs_write(p, get, app)]
    written = get(app)["pages"]["confluence"]
    changed = [p for p in pending if written.get(p.key, {}).get("digest") != p.digest]
    return changed or pending


def _ctarget(data: dict[str, Any], parent: str, app: str) -> None:
    if f"confluence:{app}" not in data["targets"]:
        raise FactoryError(f"{parent} has no held pages of {app} to write (run 'factoryctl publish plan {parent}')")


def next_children(cfg: Config, parent: str, app: str) -> dict[str, Any]:
    from .publish import page_out
    data = _cdata(cfg, parent)
    _ctarget(data, parent, app)
    pending = _cpending(cfg, parent, app, data)
    if not pending:
        return {"done": True, "app": app, "next": f"factoryctl publish mark {parent} confluence:{app} ok"}
    get = _cledgers(cfg, parent, data)
    out = page_out(cfg, app, pending[0], get)
    techrecord.save_given(cfg, _manifest_id(parent), app, [pending[0]], get)
    return {"done": False, **out, "remaining": len(pending)}


def next_pages_children(cfg: Config, parent: str, app: str) -> dict[str, Any]:
    """Every page that can be written now (v2.31), as `publish.next_pages` gives them."""
    from .publish import batch, page_out, pages_out, ready
    data = _cdata(cfg, parent)
    _ctarget(data, parent, app)
    pending = _cpending(cfg, parent, app, data)
    get = _cledgers(cfg, parent, data)
    chosen = batch(pending, lambda page: page_out(cfg, app, page, get), ready(cfg, app, pending, get))
    techrecord.save_given(cfg, _manifest_id(parent), app, [page for page, _ in chosen], get)
    return pages_out(parent, app, pending, chosen)


def page_children(cfg: Config, parent: str, app: str, key: str, page_id: str) -> dict[str, Any]:
    return {"key": key, "page_id": page_id, **pages_children(cfg, parent, app, {key: page_id})}


def pages_children(cfg: Config, parent: str, app: str, ids: dict[str, str]) -> dict[str, Any]:
    """Record pages as written, all or none: in the cache until the last `publish mark` records them all on the
    branch."""
    from .publish import check_taken, find_pages
    data = _cdata(cfg, parent)
    _ctarget(data, parent, app)
    pages = find_pages(techrecord.load_manifest(cfg, _manifest_id(parent), app), ids, f"what {parent} writes for {app}")
    check_taken(_cledgers(cfg, parent, data)(app), ids)
    written = data.setdefault("written", {}).setdefault(app, {})
    for page in pages:
        written[page.key] = {"id": ids[page.key], "title": page.title, "parent": page.parent, "digest": page.digest,
                             "intent": parent, "at": now()}
    get = _cledgers(cfg, parent, data)
    for page in pages:
        links = techrecord.links_missing(cfg, _manifest_id(parent), app, page, get)
        if links:
            written[page.key]["unresolved"] = links
    write_json(_run_dir(cfg, parent) / "publish.json", data)
    left = len(_cpending(cfg, parent, app, data))
    return {"remaining": left, "next": f"factoryctl publish next {parent} {app}" if left else
                                       f"factoryctl publish mark {parent} confluence:{app} ok"}


def mark_children(cfg: Config, parent: str, target: str, status: str, detail: str = "") -> dict[str, Any]:
    if status not in ("ok", "failed"):
        raise FactoryError("status must be 'ok' or 'failed'")
    data = _cdata(cfg, parent)
    if target not in data["targets"]:
        raise FactoryError(f"unknown target {target!r} of {parent}")
    app = target.partition(":")[2]
    if status == "ok" and _cpending(cfg, parent, app, data):
        raise FactoryError(f"{target} has pages not written yet: 'factoryctl publish next {parent} {app}' gives the "
                           "next one")
    data["targets"][target] = {"status": status, "detail": detail, "at": now()}
    write_json(_run_dir(cfg, parent) / "publish.json", data)
    left = [t for t, info in data["targets"].items() if info["status"] != "ok"]
    if left:
        return {"targets": data["targets"], "next": f"factoryctl publish next {parent} {left[0].partition(':')[2]}"}
    data.update(_record_children(cfg, parent, data))
    write_json(_run_dir(cfg, parent) / "publish.json", data)
    return {"targets": data["targets"], "branch": data["branch"], "pr": data["pr"],
            "next": f"merge the pull request {data['pr']}" if data["pr"].startswith("http") else f"merge {data['pr']}"}


def _record_children(cfg: Config, parent: str, data: dict[str, Any]) -> dict[str, str]:
    """Record every page written in each App's ledger, on chore/sds-<PARENT>-publish from the Base Branch, and open
    its workspace pull request. Refused when another Publish changed a ledger since the plan."""
    branch = children_branch(parent)
    start = intentbranch.start_point(cfg)
    if _git(cfg.root, "diff", "--quiet", data["start"], start, "--", *intentbranch.LEDGER_PATHS).returncode != 0:
        raise FactoryError(f"another Publish changed an SDS ledger on {start} since 'publish plan {parent}': run it "
                           "again, then write what it lists (pages already written and unchanged are skipped)")
    others = intentbranch.unmerged_publishes(cfg, start)
    if others:
        raise FactoryError(f"other branches changed an SDS ledger and aren't merged into {start} yet: "
                           f"{', '.join(others)}: once they merge, run 'publish plan {parent}' again")
    if any(name == branch for name, _ in intentbranch._refs(cfg)):
        raise FactoryError(f"{branch} already exists: merge its pull request first")
    tree = cfg.factory_dir / "cache" / WORKTREE
    if tree.exists():
        _git(cfg.root, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(tree, ignore_errors=True)
    _git(cfg.root, "worktree", "prune")
    added = _git(cfg.root, "worktree", "add", "--quiet", "-b", branch, str(tree), start)
    if added.returncode != 0:
        raise FactoryError(f"cannot start {branch} from {start}: {added.stderr.strip()[:300]}")
    message = f"{parent}: SDS pages of {', '.join(data['children'])} written"
    try:
        there = Config(tree, cfg.data)
        written: list[Path] = []
        for app, pages in sorted(data.get("written", {}).items()):
            ledger = techrecord.load_ledger(there, app)
            ledger["pages"]["confluence"].update(pages)
            techrecord.save_ledger(there, app, ledger)
            written += techrecord.ledger_paths(there, app)
        rels = [p.relative_to(tree).as_posix() for p in written if p.exists() or _git(
            tree, "ls-files", "--error-unmatch", "--", p.relative_to(tree).as_posix()).returncode == 0]
        _git(tree, "add", "-A", "--", *rels)
        committed = _git(tree, "commit", "--quiet", "-m", message, "--", *rels)
        if committed.returncode != 0:
            raise FactoryError(f"cannot commit on {branch}: {(committed.stderr or committed.stdout).strip()[:300]}")
    except FactoryError:
        _git(cfg.root, "worktree", "remove", "--force", str(tree))
        _git(cfg.root, "branch", "-D", branch)
        raise
    _git(cfg.root, "worktree", "remove", "--force", str(tree))
    return {"branch": branch, "pr": _pull_request(cfg, branch, message)}
