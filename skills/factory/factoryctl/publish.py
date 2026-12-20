"""Publish bookkeeping (spec §9 factory-accept): the targets of one Publish, each affected App's Technical Record
(ADR-0009), and the deterministic local target.

A Publish has a target per Source Issue record (Jira, or a local delivery file) and a target per affected App. For an
App, `plan` applies this delivery to the App's ledger and renders the App's pages; the stage then writes them one at
a time (`next`, then `page`), and `mark` accepts the App only when every page is written."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import commits, intentbranch, mapping, techrecord
from .techrecord import APP_DIAGRAMS
from .trail import Trail, _first_statement, _section, change_history_problems, cycle, without_history
from .util import FactoryError, now, read_json, today, write_json, write_text


def _root_trail(trail: Trail) -> Trail:
    state = trail.load()
    while state.get("parent"):
        trail = Trail(trail.cfg, state["parent"])
        state = trail.load()
    return trail


def targets(trail: Trail) -> list[str]:
    cfg = trail.cfg
    state = trail.load()
    root = _root_trail(trail).load()
    out = []
    if root["source_type"] == "jira":
        out.append(f"jira:{root['source']}")
    else:
        src = Path(root["source"])
        suffix = "delivery.md" if state["id"] == root["id"] else f"{state['id']}.delivery.md"
        out.append(f"record:{src.with_name(f'{src.stem}.{suffix}').as_posix()}")
    kind = "confluence" if cfg.get("publish", "target") == "confluence" else "local"
    out += [f"{kind}:{app}" for app in techrecord.apps_of(cfg, state)]
    return out


def _app_targets(record: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(target, kind, App) for each App target still to be written."""
    out = []
    for target, info in record["targets"].items():
        kind, _, app = target.partition(":")
        if kind in ("confluence", "local") and info["status"] != "ok":
            out.append((target, kind, app))
    return out


def conflicts(trail: Trail, app: str, ledger: dict[str, Any], record: dict[str, Any]) -> list[str]:
    """Whole-App diagrams that another Intent published after this Intent's design read them: publishing this
    Intent's copy would drop that change, so the DEV approves a merge of both first."""
    state = trail.load()
    iid = state["id"]
    read = (state.get("read_diagrams") or {}).get(app)
    if read is None:
        return []  # designed before the factory recorded what design read
    changed = techrecord._changed(trail, state)
    out = []
    for kind in APP_DIAGRAMS:
        mine = [p for p, k, s in techrecord.diagrams(trail) if k == kind and s == app and changed(p)]
        current = ledger["current"].get(kind)
        if not mine or not current or current["intent"] == iid or current["digest"] == read.get(kind):
            continue
        merged = record.get("reconciled", {}).get(app, {}).get(kind)
        if merged and merged["based_on"] == current["digest"]:
            continue
        out.append(f"{app} {kind} diagram: {current['intent']} published a change to it on {current['date']}, after "
                   f"this Intent's design read it. Write both changes into one whole-App diagram at "
                   f"intents/{iid}/reconciled/{kind}-{app}.mmd, show it to the DEV, and on their yes run "
                   f"'factoryctl publish reconcile {iid} {app} {kind} --by dev'")
    read_mappings = read.get("mappings")
    if read_mappings is None:
        return out  # designed before the factory recorded the Field Mappings design read
    for path, key in techrecord.mappings(trail, app):
        current = (ledger["current"].get("mappings") or {}).get(key)
        if not changed(path) or not current or current["intent"] == iid or current["digest"] == read_mappings.get(key):
            continue
        merged = record.get("reconciled", {}).get(app, {}).get(path.stem)
        if merged and merged["based_on"] == current["digest"]:
            continue
        out.append(f"{app} Field Mapping of {key}: {current['intent']} published a change to it on {current['date']}, "
                   f"after this Intent's design read it. Write both changes into one Field Mapping of the whole method "
                   f"at intents/{iid}/reconciled/{path.name}, show it to the DEV, and on their yes run "
                   f"'factoryctl publish reconcile {iid} {app} {path.stem} --by dev'")
    return out


def plan(trail: Trail) -> dict[str, Any]:
    cfg = trail.cfg
    state = trail.load()
    iid = state["id"]
    if state["state"] not in ("merged", "published"):
        raise FactoryError(f"Publish happens after every PR has merged (state is '{state['state']}')")
    delivery = trail.file("delivery.md")
    if not delivery.exists():
        raise FactoryError("delivery.md (the Delivery Record) must be written before Publish")
    problems = change_history_problems(trail, state)
    if state.get("kind") == "bug" and not (_section(without_history(delivery.read_text(encoding="utf-8")),
                                                    "Root cause") or "").strip():
        problems.append("a Bug's Delivery Record needs a '## Root cause' section: the root cause from solution.md")
    if problems:
        raise FactoryError(f"{iid}: cannot publish:\n  - " + "\n  - ".join(problems))
    if intentbranch.active(cfg):  # build on every ledger change merged so far, and on no unmerged one (ADR-0012)
        intentbranch.ready_to_merge(cfg, state, "publish")
    this_cycle = [f for f in trail.findings() if f.get("cycle", 0) == cycle(state)]  # earlier ones went with their delivery
    write_text(delivery, with_deferred_work(delivery.read_text(encoding="utf-8"), this_cycle))
    record = read_json(trail.file("publish.json"), {"targets": {}})
    wanted = targets(trail)
    record["targets"] = {t: info for t, info in record["targets"].items() if t in wanted or info["status"] == "ok"}
    for target in wanted:
        record["targets"].setdefault(target, {"status": "pending"})
    for target, info in record["targets"].items():
        kind, _, app = target.partition(":")
        if kind in ("confluence", "local") and info["status"] == "ok" and not _in_ledger(cfg, app, iid, cycle(state)):
            record["targets"][target] = {"status": "pending"}  # a rebase kept the Base Branch's ledger: write again
    date = record.setdefault("dates", {}).setdefault(str(cycle(state)), today())
    ledgers = {app: techrecord.load_ledger(cfg, app, skip=iid) for _, _, app in _app_targets(record)}
    problems = [p for app, ledger in ledgers.items() for p in conflicts(trail, app, ledger, record)]
    if problems:
        write_json(trail.file("publish.json"), record)
        raise FactoryError(f"{iid}: cannot publish yet:\n  - " + "\n  - ".join(problems))
    pages: dict[str, list[dict[str, Any]]] = {}
    for target, kind, app in _app_targets(record):
        ledger = ledgers[app]
        techrecord.apply_delivery(trail, ledger, app, date, reconciled=record.get("reconciled", {}).get(app))
        merged = {}
        for repo in sorted(r for r, info in cfg.repos.items() if info["app"] == app and info.get("api_spec")):
            merged[repo] = techrecord.merged_spec(cfg, repo, state)
            if merged[repo]:
                techrecord.update_api(ledger, merged[repo], iid, date)
        built = techrecord.build(trail, app, ledger, merged)
        techrecord.save_ledger(cfg, app, ledger)
        techrecord.save_manifest(cfg, iid, app, kind, built)
        pages[app] = [{"key": p.key, "title": p.title, "parent": p.parent,
                       "action": "write" if techrecord.needs_write(p, lambda a: ledgers[a] if a in ledgers else
                                                                   techrecord.load_ledger(cfg, a), app, kind)
                       else "unchanged"}
                      for p in built]
        record["targets"][target]["pages"] = sum(1 for p in pages[app] if p["action"] == "write")
    write_json(trail.file("publish.json"), record)
    commits.commit_paths(cfg, [techrecord.ledger_file(cfg, app) for app in ledgers],
                         f"{iid}: Technical Record of {', '.join(sorted(ledgers))} planned" if ledgers else "")
    return {**record, "pages": pages}


def _in_ledger(cfg, app: str, iid: str, n: int) -> bool:
    """Whether the App's ledger has this cycle of the Intent's delivery: not when a rebase took the Base Branch's."""
    ledger = read_json(techrecord.ledger_file(cfg, app))
    return bool(ledger) and any(e["cycle"] == n for e in ledger["current"]["changelog"].get(iid, []))


def _pending(trail: Trail, app: str, kind: str) -> list[techrecord.Page]:
    """The pages still to write, in the plan's order (parents first). A page written while a page it links to had no
    page yet is written again once every new or changed page is written, so its links resolve and it is written again
    at most once (v2.7.1)."""
    cfg = trail.cfg
    ledgers = _ledgers(cfg)
    pending = [p for p in techrecord.load_manifest(cfg, trail.id, app) if techrecord.needs_write(p, ledgers, app, kind)]
    written = ledgers(app)["pages"][kind]
    changed = [p for p in pending if written.get(p.key, {}).get("digest") != p.digest]
    return changed or pending


def _ledgers(cfg) -> Any:
    cache: dict[str, dict[str, Any]] = {}

    def get(app: str) -> dict[str, Any]:
        if app not in cache:
            cache[app] = techrecord.load_ledger(cfg, app)
        return cache[app]
    return get


def _confluence_target(trail: Trail, app: str) -> None:
    record = read_json(trail.file("publish.json"), {"targets": {}})
    if f"confluence:{app}" not in record["targets"]:
        raise FactoryError(f"{trail.id} has no Publish target confluence:{app} (run 'factoryctl publish plan {trail.id}')")


def next_page(trail: Trail, app: str) -> dict[str, Any]:
    """The next page the stage writes to Confluence, parents first: its title, its parent's page ID, the page ID to
    update (none: find it under the parent by its exact title, or create it), and the body to send."""
    cfg = trail.cfg
    _confluence_target(trail, app)
    pending = _pending(trail, app, "confluence")
    if not pending:
        return {"done": True, "app": app,
                "next": f"factoryctl publish mark {trail.id} confluence:{app} ok"}
    page = pending[0]
    ledgers = _ledgers(cfg)
    written = ledgers(app)["pages"]["confluence"]
    parent_id = cfg.root_page(app) if page.parent == "" else written.get(page.parent, {}).get("id")
    if not parent_id:
        raise FactoryError(f"the parent of {page.key} ({page.parent}) has no page yet; write it first")
    out = {"done": False, "app": app, "key": page.key, "title": page.title, "parent_id": parent_id,
           "page_id": written.get(page.key, {}).get("id"), "remaining": len(pending),
           "html": techrecord.confluence_html(cfg, page, ledgers)}
    if cfg.get("publish", "diagrams") == "image":
        out["diagrams"] = [{"name": f"diagram-{n}.png",
                            "source": str(techrecord.diagram_source(cfg, trail.id, app, page.key, n).relative_to(cfg.root))}
                           for n in range(1, len(page.diagrams) + 1)]
    return out


def body(trail: Trail, app: str, key: str, media: dict[str, tuple[str, str]]) -> str:
    """A page's body again, with the attached diagram images (publish.diagrams = image)."""
    page = next((p for p in techrecord.load_manifest(trail.cfg, trail.id, app) if p.key == key), None)
    if page is None:
        raise FactoryError(f"no page {key!r} in the Publish plan of {trail.id} for {app}")
    missing = [f"diagram-{n}.png" for n in range(1, len(page.diagrams) + 1) if f"diagram-{n}.png" not in media]
    if missing and trail.cfg.get("publish", "diagrams") == "image":
        raise FactoryError(f"attach and pass --media for {', '.join(missing)}")
    return techrecord.confluence_html(trail.cfg, page, _ledgers(trail.cfg), media)


def record_page(trail: Trail, app: str, key: str, page_id: str) -> dict[str, Any]:
    """Record that the page with `key` was written to Confluence page `page_id` (created, adopted or updated)."""
    cfg = trail.cfg
    _confluence_target(trail, app)
    if not re.fullmatch(r"\d+", page_id or ""):
        raise FactoryError(f"--page-id must be a Confluence page ID (digits), got {page_id!r}")
    page = next((p for p in techrecord.load_manifest(cfg, trail.id, app) if p.key == key), None)
    if page is None:
        raise FactoryError(f"no page {key!r} in the Publish plan of {trail.id} for {app}")
    ledger = techrecord.load_ledger(cfg, app)
    taken = next((k for k, v in ledger["pages"]["confluence"].items() if v["id"] == page_id and k != key), None)
    if taken:
        raise FactoryError(f"page {page_id} is already the page of {taken!r}; a page holds one part of the Technical Record")
    ledger["pages"]["confluence"][key] = {"id": page_id, "title": page.title, "digest": page.digest,
                                          "intent": trail.id, "at": now()}
    others = _ledgers(cfg)
    links = techrecord.unresolved(page.markdown, lambda a: ledger if a == app else others(a))
    if links:
        ledger["pages"]["confluence"][key]["unresolved"] = links
    techrecord.save_ledger(cfg, app, ledger)
    commits.commit_paths(cfg, [techrecord.ledger_file(cfg, app)], f"{trail.id}: {app} page {page.title}")
    left = len(_pending(trail, app, "confluence"))
    return {"key": key, "page_id": page_id, "remaining": left,
            "next": f"factoryctl publish next {trail.id} {app}" if left else
                    f"factoryctl publish mark {trail.id} confluence:{app} ok"}


def reconcile(trail: Trail, app: str, kind: str, by: str) -> dict[str, Any]:
    """The DEV approved a whole-App diagram, or a method's Field Mapping (kind: the file's stem, mapping-<name>), that
    merges this Intent's change with another Intent's published since."""
    cfg = trail.cfg
    is_mapping = kind.startswith("mapping-")
    if kind not in APP_DIAGRAMS and not is_mapping:
        raise FactoryError(f"only the whole-App diagrams ({', '.join(APP_DIAGRAMS)}) and Field Mappings (mapping-<name>) "
                           "are reconciled")
    if by != "dev":
        raise FactoryError(f"the DEV approves the merged {'Field Mapping' if is_mapping else 'diagram'} (--by dev)")
    ledger = techrecord.load_ledger(cfg, app, skip=trail.id)["current"]
    if is_mapping:
        keys = {p.stem: key for p, key in techrecord.mappings(trail, app)}
        if kind not in keys:
            raise FactoryError(f"{trail.id} has no Field Mapping {kind}.md listed for a method of {app}")
        path = trail.file("reconciled") / f"{kind}.md"
        what = f"{app}'s Field Mapping of {keys[kind]}"
        current = (ledger.get("mappings") or {}).get(keys[kind])
    else:
        path = techrecord.reconciled_file(trail, kind, app)
        what = f"{app}'s {kind} diagram"
        current = ledger.get(kind)
    if not path.is_file():
        raise FactoryError(f"write the merged {'Field Mapping' if is_mapping else 'diagram'} to "
                           f"{path.relative_to(cfg.root)} first")
    text = path.read_text(encoding="utf-8")
    if kind == "er" and _first_statement(text) != "erDiagram":
        raise FactoryError(f"{path.name} is an ER diagram, so it must be a Mermaid erDiagram")
    if is_mapping and mapping.rows(text) is None:
        raise FactoryError(f"{path.name} needs a table whose first column is Field: | Field | Column | Rule | AC |")
    if not current or current["intent"] == trail.id:
        raise FactoryError(f"no other Intent has published {what}: there is nothing to merge")
    record = read_json(trail.file("publish.json"), {"targets": {}})
    record.setdefault("reconciled", {}).setdefault(app, {})[kind] = {
        "with": current["intent"], "based_on": current["digest"], "digest": techrecord.digest(text), "at": now()}
    write_json(trail.file("publish.json"), record)
    commits.commit_trails(cfg, [trail.id], f"{trail.id}: {what} merged with {current['intent']}'s")
    return {"app": app, "kind": kind, "with": current["intent"]}


def mark(trail: Trail, target: str, status: str, detail: str = "") -> dict[str, Any]:
    if status not in ("ok", "failed"):
        raise FactoryError("status must be 'ok' or 'failed'")
    record = read_json(trail.file("publish.json"))
    if not record or target not in record["targets"]:
        raise FactoryError(f"unknown Publish target '{target}' (run publish plan first)")
    kind, _, app = target.partition(":")
    if status == "ok" and kind in ("confluence", "local"):
        left = _pending(trail, app, kind)
        if left:
            raise FactoryError(f"{target} has {len(left)} page{'s' if len(left) != 1 else ''} not written yet, such as "
                               f"{left[0].title!r}: 'factoryctl publish next {trail.id} {app}' gives the next one")
    record["targets"][target] = {**{k: v for k, v in record["targets"][target].items() if k == "pages"},
                                 "status": status, "detail": detail, "at": now()}
    write_json(trail.file("publish.json"), record)
    if all(t["status"] == "ok" for t in record["targets"].values()) and trail.load()["state"] == "merged":
        trail.advance("published", "dev", "every Publish target written", internal=True)
    record["state"] = trail.load()["state"]
    return record


ROOT_PAGE = ("The App's own page: people write its overview here, and the factory never changes this file. "
             "The Technical Record is beside it: [Architecture](architecture.md), [ER diagram](er-diagram.md), "
             "[APIs](apis/index.md) and [Intents](intents/index.md).\n")


def publish_local(trail: Trail) -> dict[str, Any]:
    """Write the record: and local: targets; Jira and Confluence are written by the host agent."""
    record = plan(trail)
    cfg = trail.cfg
    done: dict[str, str] = {}
    for target, info in list(record["targets"].items()):
        if info["status"] == "ok":
            continue
        kind, _, where = target.partition(":")
        if kind == "record":
            dest = cfg.root / where
            write_text(dest, without_history(trail.file("delivery.md").read_text(encoding="utf-8")).rstrip("\n") + "\n")
            done[target] = str(dest.relative_to(cfg.root))
        elif kind == "local":
            done[target] = write_local(trail, where)
        else:
            continue
        record = mark(trail, target, "ok", done[target])
    return {"written": done, "state": trail.load()["state"], "targets": record["targets"]}


def write_local(trail: Trail, app: str) -> str:
    """Write the App's pages under <local_dir>/<APP>/, only those that changed; the root index.md is created once and
    then belongs to people."""
    cfg = trail.cfg
    folder = cfg.root / cfg.get("publish", "local_dir") / app
    root = folder / "index.md"
    if not root.exists():
        write_text(root, f"# {app}\n\n{ROOT_PAGE}")
    ledger = techrecord.load_ledger(cfg, app)
    ledgers = _ledgers(cfg)
    for page in techrecord.load_manifest(cfg, trail.id, app):
        dest = folder / page.local
        known = ledger["pages"]["local"].get(page.key, {})
        if known.get("digest") == page.digest and dest.exists():
            continue
        write_text(dest, techrecord.local_markdown(page, app, ledgers))
        ledger["pages"]["local"][page.key] = {"id": dest.relative_to(cfg.root).as_posix(), "title": page.title,
                                              "digest": page.digest, "intent": trail.id, "at": now()}
    techrecord.save_ledger(cfg, app, ledger)
    commits.commit_paths(cfg, [techrecord.ledger_file(cfg, app)], f"{trail.id}: {app} Technical Record written")
    return folder.relative_to(cfg.root).as_posix() + "/"


DEFERRED_BEGIN, DEFERRED_END = "<!-- factory:begin deferred-work -->", "<!-- factory:end deferred-work -->"


def with_deferred_work(text: str, findings: list[dict[str, Any]]) -> str:
    """The Delivery Record with its Deferred Work section written from the Findings Triage deferred, so
    the local record and the Jira comment carry the same candidate Stories. Rewritten on every Publish."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for f in findings:
        if f.get("verdict") == "real" and f.get("route") == "defer":
            groups.setdefault(f["group"], []).append(f)
    deferred = [(next((m["story"] for m in members if m.get("story")), None), members) for members in groups.values()]
    deferred = [(story, members) for story, members in deferred if story]  # one candidate Story per root cause
    lines = ["Found in review, outside this Intent. The PO decides whether each becomes a Story; the factory "
             "creates no tickets, and a Story the PO creates enters the factory like any other.", ""]
    for story, members in deferred:
        why = [f"- Why: {members[0]['text']} ({members[0]['id']})"] + [f"  - also {m['text']} ({m['id']})" for m in members[1:]]
        lines += [f"### {story['title']}", "", f"- App: {story['app']}", *why, f"- Evidence: {story['evidence']}",
                  f"- Suggested acceptance criterion: {story['ac']}", ""]
    if not deferred:
        lines += ["None.", ""]
    block = f"{DEFERRED_BEGIN}\n" + "\n".join(lines).rstrip("\n") + f"\n{DEFERRED_END}"
    if DEFERRED_BEGIN in text and DEFERRED_END in text:
        start, stop = text.index(DEFERRED_BEGIN), text.index(DEFERRED_END) + len(DEFERRED_END)
        return text[:start] + block + text[stop:]
    return text.rstrip("\n") + f"\n\n## Deferred Work\n\n{block}\n"
