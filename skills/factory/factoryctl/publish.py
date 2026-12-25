"""Publish bookkeeping (spec §9 factory-accept): the targets of one Publish, each affected App's SDS (ADR-0009,
ADR-0019), and the deterministic local target.

A Publish has a target per Source Issue record (Jira, or a local delivery file) and a target per affected App. For an
App, `plan` applies this delivery to the App's ledger and renders the App's pages; the stage then writes them one at
a time (`next`, then `page`), and `mark` accepts the App only when every page is written."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import commits, gitutil, intentbranch, mapping, techrecord
from .techrecord import APP_DIAGRAMS
from .trail import Trail, _first_statement, _section, change_history_problems, cycle, without_history
from .util import FactoryError, now, read_json, today, write_json, write_text


HELD = "held"  # v2.19 (ADR-0022): a Child Intent's Confluence target, written with its last sibling
DONE = ("ok", HELD)
BATCH_CHARS = 24_000  # v2.31: the bodies `publish pages` gives at once; more, and an agent's shell may cut the output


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
    mine = techrecord.apps_of(cfg, state)
    out += [f"{kind}:{app}" for app in mine]
    if kind == "confluence" and state.get("parent") and not holds(trail):  # v2.19: it writes its group's pages
        out += [f"confluence:{app}" for app in held_apps(cfg, state["parent"]) if app not in mine]
    return out


# --- v2.19 (ADR-0022): a Child Intent's Confluence pages wait for its last sibling ---------------------------------
def _child_states(cfg, parent: str) -> list[dict[str, Any]]:
    """The parent's Child Intents as their trails are here, in the breakdown's order."""
    from .paths import trail_dir
    out = []
    for child in Trail(cfg, parent).load().get("children", []):
        if (trail_dir(cfg, child) / "state.json").is_file():
            out.append(Trail(cfg, child).load())
        else:
            out.append({"id": child, "state": "unknown"})
    return out


def holds(trail: Trail) -> bool:
    """Whether this Child Intent's Confluence targets are held: `children = "with-parent"`, and a sibling isn't
    published yet. The last sibling to publish writes them all."""
    cfg = trail.cfg
    state = trail.load()
    if not state.get("parent") or cfg.get("publish", "children") != "with-parent" \
            or cfg.get("publish", "target") != "confluence":
        return False
    return any(s["state"] != "published" for s in _child_states(cfg, state["parent"]) if s["id"] != state["id"])


def held_children(cfg, parent: str, unwritten: bool = False) -> dict[str, list[str]]:
    """The parent's published Child Intents whose Confluence targets are held, with those Apps. `unwritten`: only the
    Apps whose pages aren't written yet, by the last sibling or `/factory <PARENT> publish` (v2.19): the child's
    Intent page in that App's ledger is older than the time its target was held."""
    get = _ledgers(cfg)
    out = {}
    for s in _child_states(cfg, parent):
        if s["state"] != "published":
            continue
        record = read_json(Trail(cfg, s["id"]).file("publish.json"), {"targets": {}})
        apps = [t.partition(":")[2] for t, info in record["targets"].items()
                if t.startswith("confluence:") and info["status"] == HELD
                and not (unwritten and _written_since(get(t.partition(":")[2]), s["id"], info.get("at", "")))]
        if apps:
            out[s["id"]] = apps
    return out


def _written_since(ledger: dict[str, Any], child: str, at: str) -> bool:
    page = ledger["pages"]["confluence"].get(f"intent:{child}")
    return bool(page) and page.get("at", "") >= at


def held_apps(cfg, parent: str) -> list[str]:
    return sorted({app for apps in held_children(cfg, parent, unwritten=True).values() for app in apps})


def waiting(cfg, state: dict[str, Any]) -> list[str]:
    """For `status`: a parent's delivered Child Intents whose Confluence pages are still held."""
    if state.get("state") != "broken-down" or not state.get("children") \
            or cfg.get("publish", "target") != "confluence":
        return []
    try:
        return sorted(held_children(cfg, state["id"], unwritten=True))
    except FactoryError:
        return []


def held_for(cfg, state: dict[str, Any]) -> str:
    """For `status` (v2.19): the parent whose last Child Intent, or `/factory <PARENT> publish`, still has to write
    this published Child Intent's held pages; "" when none."""
    parent = state.get("parent")
    if state.get("state") != "published" or not parent or cfg.get("publish", "target") != "confluence":
        return ""
    try:
        return parent if state["id"] in held_children(cfg, parent, unwritten=True) else ""
    except FactoryError:
        return ""


def _app_targets(record: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(target, kind, App) for each App target still to be written, or held (its delivery still goes in the
    App's ledger)."""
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
    from .drafts import fill_problems  # v2.30 (ADR-0034)
    problems = change_history_problems(trail, state) + fill_problems(trail, "delivery.md")
    cause = "Earlier fix" if state.get("backfill") else "Root cause"  # v2.13: a Bug's backfill names its earlier fix
    if state.get("kind") == "bug" and not (_section(without_history(delivery.read_text(encoding="utf-8")),
                                                    cause) or "").strip():
        problems.append(f"a Bug's Delivery Record needs a '## {cause}' section: the {cause.lower()} from solution.md")
    from . import supersede  # v2.14: another Intent may have published a Supersedes of the same row since design
    problems += [p + "; the design has to be redone on top of it: DEV reopens the Intent"
                 for p in supersede.matrix_problems(trail, state) if "already superseded" in p]
    if problems:
        raise FactoryError(f"{iid}: cannot publish:\n  - " + "\n  - ".join(problems))
    if intentbranch.active(cfg):  # build on every ledger change merged so far, and on no unmerged one (ADR-0012)
        intentbranch.ready_to_merge(cfg, state, "publish")
    this_cycle = [f for f in trail.findings() if f.get("cycle", 0) == cycle(state)]  # earlier ones went with their delivery
    write_text(delivery, with_deferred_work(delivery.read_text(encoding="utf-8"), this_cycle))
    if state.get("parent"):  # v2.17: a Child Intent's size, estimated in the breakdown and delivered
        state["size"] = child_size(trail, state)
        write_text(delivery, with_size(delivery.read_text(encoding="utf-8"), state["size"]))
        trail.save(state)
    hold = holds(trail) and bool(techrecord.apps_of(cfg, state))
    if state.get("parent"):  # v2.19: the Delivery Record says when its SDS pages are written
        write_text(delivery, with_held(delivery.read_text(encoding="utf-8"), state["parent"] if hold else ""))
    record = read_json(trail.file("publish.json"), {"targets": {}})
    wanted = targets(trail)
    record["targets"] = {t: info for t, info in record["targets"].items() if t in wanted or info["status"] == "ok"}
    for target in wanted:
        record["targets"].setdefault(target, {"status": "pending"})
    for target, info in record["targets"].items():
        kind, _, app = target.partition(":")
        if kind in ("confluence", "local") and info["status"] == "ok" and app in techrecord.apps_of(cfg, state) \
                and not _in_ledger(cfg, app, iid, cycle(state)):
            record["targets"][target] = {"status": "pending"}  # a rebase kept the Base Branch's ledger: write again
        if kind == "confluence" and record["targets"][target]["status"] != "ok":  # v2.19: held, or written now
            record["targets"][target] = {"status": HELD, "at": now()} if hold else \
                {**record["targets"][target], "status": "pending"} if record["targets"][target]["status"] == HELD \
                else record["targets"][target]
    date = record.setdefault("dates", {}).setdefault(str(cycle(state)), today())
    ledgers = {app: techrecord.load_ledger(cfg, app, skip=iid) for _, _, app in _app_targets(record)}
    problems = [p for app, ledger in ledgers.items() for p in conflicts(trail, app, ledger, record)]
    if problems:
        write_json(trail.file("publish.json"), record)
        raise FactoryError(f"{iid}: cannot publish yet:\n  - " + "\n  - ".join(problems))
    pages: dict[str, list[dict[str, Any]]] = {}
    large: list[dict[str, Any]] = []
    over: list[dict[str, Any]] = []
    staged: list[tuple[str, str, dict[str, Any], list[techrecord.Page] | None]] = []
    mine = techrecord.apps_of(cfg, state)
    get = lambda a: ledgers[a] if a in ledgers else techrecord.load_ledger(cfg, a)  # noqa: E731
    for target, kind, app in _app_targets(record):
        ledger = ledgers[app]
        own = app in mine  # v2.19: else an App only a held sibling changed, whose pages this Publish writes
        if own:
            techrecord.apply_delivery(trail, ledger, app, date, reconciled=record.get("reconciled", {}).get(app))
        merged = {}
        for repo in sorted(r for r, info in cfg.repos.items() if info["app"] == app and cfg.api_specs(r)):
            merged[repo] = techrecord.merged_spec(cfg, repo, state)
            if merged[repo] and own:
                techrecord.update_api(ledger, merged[repo], iid, date)
        if record["targets"][target]["status"] == HELD:  # in the ledger now; its pages are written by the last sibling
            record["targets"][target]["note"] = (f"held: written to Confluence with the last Child Intent of "
                                                 f"{state['parent']} to publish (or /factory {state['parent']} publish)")
            staged.append((app, kind, ledger, None))
            continue
        built = techrecord.build(trail, app, ledger, merged, kind, own=own)
        ledger["layout"] = techrecord.LAYOUT
        staged.append((app, kind, ledger, built))
        pages[app] = []
        for p in built:
            row = {"key": p.key, "title": p.title, "parent": p.parent,
                   "action": "write" if techrecord.needs_write(p, get, app, kind) else "unchanged"}
            known = ledger["pages"][kind].get(p.key)
            if known and not p.once:  # v2.16: a page written before under another title or parent
                if known.get("title") and known["title"] != p.title:
                    row["renamed_from"] = known["title"]
                if techrecord.recorded_parent(ledger, p.key, kind) != p.parent:
                    row["moved"] = True
            pages[app].append(row)
        record["targets"][target]["pages"] = sum(1 for p in pages[app] if p["action"] == "write")
        if kind == "confluence":  # v2.19: a page that large is costly to carry, and worth splitting
            writing = {p["key"] for p in pages[app] if p["action"] == "write"}
            warned, refused = large_pages(cfg, app, [p for p in built if p.key in writing], get)
            large += warned
            over += refused
        srid = techrecord.sr_of(ledger["current"], iid)
        if not ledger["current"]["service_requests"].get(srid, {}).get("found", True):
            record["targets"][target]["note"] = (f"no Service Request was found for {iid}: its change record is "
                                                 f"[{srid}], under " + ("the Intent's own ID" if srid == iid else "its parent's ID"))
    if over:  # v2.19: before any ledger or plan is saved, so nothing is half written
        raise too_large(iid, over, cfg.get("publish", "max_page_kb"))
    for app, kind, ledger, built in staged:
        techrecord.save_ledger(cfg, app, ledger)
        if built is not None:
            techrecord.save_manifest(cfg, iid, app, kind, built)
    write_json(trail.file("publish.json"), record)
    written = techrecord.write_coverage_file(cfg) if ledgers else []  # v2.13: the workspace's view of the tests
    commits.commit_paths(cfg, [f for app in ledgers for f in techrecord.ledger_paths(cfg, app)] + written,
                         f"{iid}: SDS of {', '.join(sorted(ledgers))} planned" if ledgers else "")
    out = {**record, "pages": pages}
    if large:
        out["large_pages"] = large
    moves = {app: [p for p in rows if p.get("moved") or p.get("renamed_from")] for app, rows in pages.items()}
    if any(moves.values()):  # Accept lists these and asks the DEV once before writing (ADR-0019)
        out["moves"] = {app: rows for app, rows in moves.items() if rows}
    return out


def large_pages(cfg, app: str, pages: list[techrecord.Page], ledgers: Any) -> tuple[list[dict[str, Any]],
                                                                                list[dict[str, Any]]]:
    """The pages whose body, as sent to Confluence, is over `[publish] warn_page_kb` (a warning), and those over
    `max_page_kb` (v2.19: refused, since the agent carries each body in one call and can't carry one that large)."""
    warn, most = cfg.get("publish", "warn_page_kb"), cfg.get("publish", "max_page_kb")
    large, over = [], []
    for p in pages:
        if p.once or not (warn or most):
            continue
        kb = len(techrecord.confluence_html(cfg, p, ledgers).encode()) / 1024
        row = {"app": app, "key": p.key, "title": p.title, "kb": round(kb)}
        if most and kb > most:
            over.append({**row, "parts": _biggest_parts(p.markdown)})
        elif warn and kb > warn:
            large.append(row)
    return large, over


def _biggest_parts(markdown: str, n: int = 3) -> list[str]:
    """The page's largest `##` sections, with their size in the page's markdown, to say what makes it large."""
    parts = re.split(r"(?m)^## ", markdown)[1:]
    sized = sorted(((len(part.encode()) / 1024, part.split("\n", 1)[0].strip()) for part in parts), reverse=True)
    return [f"{_plain_heading(title)} ({round(kb)} KB)" for kb, title in sized[:n] if kb >= 1]


def _plain_heading(title: str) -> str:
    return re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title)


def too_large(iid: str, over: list[dict[str, Any]], limit: int) -> FactoryError:
    lines = [f"{p['app']} {p['title']}: {p['kb']} KB" + (f"; largest parts: {', '.join(p['parts'])}" if p["parts"]
                                                           else "") for p in over]
    return FactoryError(f"{iid}: cannot publish: {'a page is' if len(over) == 1 else 'pages are'} larger than "
                        f"[publish] max_page_kb ({limit} KB), more than the agent can carry to Confluence in one "
                        "call:\n  - " + "\n  - ".join(lines) + "\nNothing was written. Ask the DEV: raise max_page_kb "
                        "in factory.toml if the agent can carry pages that large (0: no limit), or report the page so "
                        "the factory splits it")


def _in_ledger(cfg, app: str, iid: str, n: int) -> bool:
    """Whether the App's ledger has this cycle of the Intent's delivery: not when a rebase took the Base Branch's."""
    ledger = read_json(techrecord.ledger_file(cfg, app)) or read_json(techrecord.legacy_ledger_file(cfg, app))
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
    if record["targets"][f"confluence:{app}"]["status"] == HELD:
        raise FactoryError(f"{trail.id}'s confluence:{app} is held (v2.19): its pages are written with the last Child "
                           f"Intent of its parent to publish. Nothing to write now")


def next_page(trail: Trail, app: str) -> dict[str, Any]:
    """The next page the stage writes to Confluence, parents first: its title, its parent's page ID, the page ID to
    update (none: find it under the parent by its exact title, or create it), and the body to send."""
    cfg = trail.cfg
    _confluence_target(trail, app)
    pending = _pending(trail, app, "confluence")
    if not pending:
        return {"done": True, "app": app,
                "next": f"factoryctl publish mark {trail.id} confluence:{app} ok"}
    page, ledgers = pending[0], _ledgers(cfg)
    out = page_out(cfg, app, page, ledgers)
    techrecord.save_given(cfg, trail.id, app, [page], ledgers)
    out = {"done": False, **out, "remaining": len(pending)}
    if cfg.get("publish", "diagrams") == "image":
        out["diagrams"] = _diagrams(trail, app, page)
    return out


def next_pages(trail: Trail, app: str) -> dict[str, Any]:
    """Every page the stage can write now (v2.31, ADR-0035): see `batch`."""
    cfg = trail.cfg
    _confluence_target(trail, app)
    ledgers = _ledgers(cfg)
    pending = _pending(trail, app, "confluence")
    chosen = batch(pending, lambda page: page_out(cfg, app, page, ledgers), ready(cfg, app, pending, ledgers))
    techrecord.save_given(cfg, trail.id, app, [page for page, _ in chosen], ledgers)
    if cfg.get("publish", "diagrams") == "image":
        for page, out in chosen:
            out["diagrams"] = _diagrams(trail, app, page)
    return pages_out(trail.id, app, pending, chosen)


def page_out(cfg, app: str, page: techrecord.Page, ledgers: Any) -> dict[str, Any]:
    """One page as the stage writes it."""
    ledger = ledgers(app)
    written = ledger["pages"]["confluence"]
    parent_id = parent_page_id(cfg, ledger, app, page.parent)
    if not parent_id:
        raise FactoryError(f"the parent of {page.key} ({page.parent}) has no page yet; write it first")
    # a page /factory init created from the template (v2.16) is the factory's page from its first Publish
    page_id = written.get(page.key, {}).get("id") or ledger.get("template", {}).get(techrecord.TEMPLATE_KEYS.get(page.key, ""))
    out = {"app": app, "key": page.key, "title": page.title, "parent_id": parent_id, "page_id": page_id,
           "html": techrecord.confluence_html(cfg, page, ledgers)}
    if cfg.space(app):
        out["space"] = cfg.space(app)
    if page.once:  # v2.16: a people's page of the template: an existing one is kept as it is, never written
        out["adopt"] = "keep"
    elif not page_id:  # found under the parent by its exact title: with the banner adopt it, without it ask the DEV
        out["adopt"] = "ask"
        out["banner"] = techrecord.BANNER_START
    elif page.key in written and techrecord.recorded_parent(ledger, page.key) != page.parent:
        out["move"] = True  # written under an earlier layout: give it the new parent too (ADR-0019)
    return out


def _diagrams(trail: Trail, app: str, page: techrecord.Page) -> list[dict[str, str]]:
    cfg = trail.cfg
    return [{"name": f"diagram-{n}.png",
             "source": str(techrecord.diagram_source(cfg, trail.id, app, page.key, n).relative_to(cfg.root))}
            for n in range(1, len(page.diagrams) + 1)]


def ready(cfg, app: str, pending: list[techrecord.Page], ledgers: Any) -> Any:
    """Whether a page can be written now: its parent has a page. One that links only to pages planned before it that
    have none yet waits for them, since it would be written twice otherwise; one that links to a later page too is
    written twice anyway."""
    order = {f"{app}/{p.key}": n for n, p in enumerate(pending)}

    def check(page: techrecord.Page) -> bool:
        if not parent_page_id(cfg, ledgers(app), app, page.parent):
            return False
        missing = [order[key] for key in techrecord.unresolved(page.markdown, ledgers) if key in order]
        return not missing or max(missing) > order[f"{app}/{page.key}"]
    return check


def batch(pending: list[techrecord.Page], give: Any, can_write: Any) -> list[tuple[techrecord.Page, dict[str, Any]]]:
    """The pages that can be written side by side (v2.31, ADR-0035), as `can_write` says, in the plan's order, up to BATCH_CHARS of body as JSON. The first is given whatever its size, since a page is never split."""
    out, size = [], 0
    for page in pending:
        if not can_write(page):
            continue
        given = give(page)
        chars = len(json.dumps(given["html"], ensure_ascii=False))
        if out and size + chars > BATCH_CHARS:
            continue
        out.append((page, given))
        size += chars
    if pending and not out:
        raise FactoryError(f"the parent of {pending[0].key} ({pending[0].parent}) has no page yet; write it first")
    return out


def pages_out(ident: str, app: str, pending: list[techrecord.Page],
              chosen: list[tuple[techrecord.Page, dict[str, Any]]]) -> dict[str, Any]:
    if not pending:
        return {"done": True, "app": app, "pages": [], "remaining": 0,
                "next": f"factoryctl publish mark {ident} confluence:{app} ok"}
    return {"done": False, "app": app, "pages": [out for _, out in chosen], "remaining": len(pending),
            "next": f"write these pages, then factoryctl publish pages {ident} {app} '<key>=<page id>' …, once per page"}


def parent_page_id(cfg, ledger: dict[str, Any], app: str, key: str) -> str | None:
    """The Confluence page ID of a parent key: the App's root page, a factory page written, or a people's page of
    the template recorded with `sds page` (v2.16)."""
    if key == "":
        return cfg.root_page(app) or ledger.get("template", {}).get("root")
    template = ledger.get("template", {})
    return ledger["pages"]["confluence"].get(key, {}).get("id") or template.get(techrecord.TEMPLATE_KEYS.get(key, key))


def body(trail: Trail, app: str, key: str, media: dict[str, tuple[str, str]]) -> str:
    """A page's body again, with the attached diagram images (publish.diagrams = image)."""
    page = next((p for p in techrecord.load_manifest(trail.cfg, trail.id, app) if p.key == key), None)
    if page is None:
        raise FactoryError(f"no page {key!r} in the Publish plan of {trail.id} for {app}")
    missing = [f"diagram-{n}.png" for n in range(1, len(page.diagrams) + 1) if f"diagram-{n}.png" not in media]
    if missing and trail.cfg.get("publish", "diagrams") == "image":
        raise FactoryError(f"attach and pass --media for {', '.join(missing)}")
    ledgers = _ledgers(trail.cfg)
    techrecord.save_given(trail.cfg, trail.id, app, [page], ledgers)
    return techrecord.confluence_html(trail.cfg, page, ledgers, media)


def record_page(trail: Trail, app: str, key: str, page_id: str) -> dict[str, Any]:
    """Record that the page with `key` was written to Confluence page `page_id` (created, adopted or updated)."""
    return {"key": key, "page_id": page_id, **record_pages(trail, app, {key: page_id})}


def record_pages(trail: Trail, app: str, ids: dict[str, str]) -> dict[str, Any]:
    """Record several pages as written, all of them or none (v2.31): page key → Confluence page ID."""
    cfg = trail.cfg
    _confluence_target(trail, app)
    pages = find_pages(techrecord.load_manifest(cfg, trail.id, app), ids, f"the Publish plan of {trail.id} for {app}")
    ledger = techrecord.load_ledger(cfg, app)
    check_taken(ledger, ids)
    others = _ledgers(cfg)
    for page in pages:
        ledger["pages"]["confluence"][page.key] = {"id": ids[page.key], "title": page.title, "parent": page.parent,
                                                   "digest": page.digest, "intent": trail.id, "at": now()}
    for page in pages:
        links = techrecord.links_missing(cfg, trail.id, app, page, lambda a: ledger if a == app else others(a))
        if links:
            ledger["pages"]["confluence"][page.key]["unresolved"] = links
    techrecord.save_ledger(cfg, app, ledger)
    what = f"page {pages[0].title}" if len(pages) == 1 else f"{len(pages)} pages"
    commits.commit_paths(cfg, techrecord.ledger_paths(cfg, app), f"{trail.id}: {app} {what}")
    left = len(_pending(trail, app, "confluence"))
    return {"remaining": left, "next": f"factoryctl publish next {trail.id} {app}" if left else
                                       f"factoryctl publish mark {trail.id} confluence:{app} ok"}


def find_pages(manifest: list[techrecord.Page], ids: dict[str, str], where: str) -> list[techrecord.Page]:
    """The planned pages with these keys, with their page IDs checked, before anything is recorded."""
    known = {p.key: p for p in manifest}
    for key, page_id in ids.items():
        if not re.fullmatch(r"\d+", page_id or ""):
            raise FactoryError(f"the page ID of {key} must be a Confluence page ID (digits), got {page_id!r}")
        if key not in known:
            raise FactoryError(f"no page {key!r} in {where}")
        twice = next((k for k, v in ids.items() if v == page_id and k != key), None)
        if twice:
            raise FactoryError(f"page {page_id} is given for both {key!r} and {twice!r}; a page holds one part of the SDS")
    return [known[key] for key in ids]


def check_taken(ledger: dict[str, Any], ids: dict[str, str]) -> None:
    for key, page_id in ids.items():
        taken = next((k for k, v in ledger["pages"]["confluence"].items() if v.get("id") == page_id and k != key), None)
        if taken:
            raise FactoryError(f"page {page_id} is already the page of {taken!r}; a page holds one part of the SDS")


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
    if record["targets"][target]["status"] == HELD:
        raise FactoryError(f"{target} is held (v2.19): it counts as written, and its pages are written with the last "
                           "Child Intent of its parent to publish")
    if status == "ok" and kind in ("confluence", "local"):
        left = _pending(trail, app, kind)
        if left:
            raise FactoryError(f"{target} has {len(left)} page{'s' if len(left) != 1 else ''} not written yet, such as "
                               f"{left[0].title!r}: 'factoryctl publish next {trail.id} {app}' gives the next one")
    record["targets"][target] = {**{k: v for k, v in record["targets"][target].items() if k in ("pages", "note")},
                                 "status": status, "detail": detail, "at": now()}
    write_json(trail.file("publish.json"), record)
    if all(t["status"] in DONE for t in record["targets"].values()) and trail.load()["state"] == "merged":
        trail.advance("published", "dev", "every Publish target written", internal=True)
    record["state"] = trail.load()["state"]
    return record


ROOT_PAGE = ("The App's own page: people write its overview here, and the factory never changes this file. "
             "The factory's pages of its SDS are beside it: [4.2 Application Architecture](4.2.md), "
             "[4.3 ER Diagram](4.3.md), [4.4 Data Dictionary/Data Catalogue](4.4.md), "
             "[4.6 API Specification / Swagger](4.6.md) and [7. Change History & Traceability](7.md).\n")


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
            # v2.15: on the Intent Branch, so it merges with the workspace pull request
            commits.commit_paths(cfg, commits.committable(cfg, [dest]), f"{trail.id}: Delivery Record written")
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
    written: list[Path] = []
    if not root.exists():
        write_text(root, f"# {app}\n\n{ROOT_PAGE}")
        written.append(root)
    ledger = techrecord.load_ledger(cfg, app)
    ledgers = _ledgers(cfg)
    for page in techrecord.load_manifest(cfg, trail.id, app):
        if not page.local:  # v2.16: a people's page of the template is only on Confluence
            continue
        dest = folder / page.local
        known = ledger["pages"]["local"].get(page.key, {})
        if known.get("digest") == page.digest and dest.exists():
            continue
        write_text(dest, techrecord.local_markdown(page, app, ledgers))
        written.append(dest)
        ledger["pages"]["local"][page.key] = {"id": dest.relative_to(cfg.root).as_posix(), "title": page.title,
                                              "parent": page.parent, "digest": page.digest, "intent": trail.id,
                                              "at": now()}
    techrecord.save_ledger(cfg, app, ledger)
    # v2.15: the pages it wrote go with the ledger, when the workspace holds them (local_dir inside it, not ignored)
    commits.commit_paths(cfg, techrecord.ledger_paths(cfg, app) + commits.committable(cfg, written),
                         f"{trail.id}: {app} SDS written")
    return folder.relative_to(cfg.root).as_posix() + "/"


HELD_BEGIN, HELD_END = "<!-- factory:begin sds-held -->", "<!-- factory:end sds-held -->"
HELD_HEADING = "## SDS pages"


def with_held(text: str, parent: str) -> str:
    """The Delivery Record with a line saying the SDS pages wait for the parent's last Child Intent (v2.19), or
    without it (`parent` empty). Rewritten on every Publish; the Jira comment keeps it."""
    if HELD_BEGIN in text and HELD_END in text:
        start, stop = text.index(HELD_BEGIN), text.index(HELD_END) + len(HELD_END)
        head = text.rfind(HELD_HEADING, 0, start)
        if head != -1 and not text[head + len(HELD_HEADING):start].strip():
            start = head
        text = (text[:start].rstrip("\n") + "\n\n" + text[stop:].lstrip("\n")).rstrip("\n") + "\n"
    if not parent:
        return text
    section = (f"{HELD_HEADING}\n\n{HELD_BEGIN}\nThe SDS pages on Confluence are written once every Child Intent of "
               f"{parent} is delivered, with the last of them, or sooner with `/factory {parent} publish`."
               f"\n{HELD_END}\n\n")
    at = re.search(rf"^({re.escape(SIZE_HEADING)}|## Deferred Work)\s*$", text, re.M)
    return text[:at.start()] + section + text[at.start():] if at else text.rstrip("\n") + "\n\n" + section


DEFERRED_BEGIN, DEFERRED_END = "<!-- factory:begin deferred-work -->", "<!-- factory:end deferred-work -->"
SIZE_BEGIN, SIZE_END = "<!-- factory:begin size -->", "<!-- factory:end size -->"
SIZE_HEADING = "## Size: estimated and actual"


def child_size(trail: Trail, state: dict[str, Any]) -> dict[str, Any]:
    """v2.17 (ADR-0020): a Child Intent's estimated Development Tasks and lines from the parent's approved
    breakdown, and what was delivered: the tasks in plan.json, and each repo's changed lines (added and deleted)
    between its base and its branch, without dependency manifests and lockfiles. Kept in state.json as `size`;
    None where there is nothing to count, such as a breakdown from before v2.17 or a branch no longer here."""
    parent = Trail(trail.cfg, state["parent"], anywhere=True).load()
    row = next((r for r in parent.get("breakdown", []) if r["id"] == state["id"]), {})
    plan = read_json(trail.file("plan.json"), {})
    manifests = set(trail.cfg.gate_rules()["dependency_manifests"])
    lines: dict[str, int] = {}
    for name, info in state.get("repos", {}).items():
        repo = trail.cfg.repo_path(name)
        branch, base = info.get("branch", ""), info.get("base_sha", "")
        if not (branch and base and gitutil.has_ref(repo, branch) and gitutil.ok(repo, "cat-file", "-e", f"{base}^{{commit}}")):
            continue
        counts = gitutil.line_counts(repo, base, gitutil.resolve_commit(repo, branch))
        lines[name] = sum(n for rel, n in counts.items() if Path(rel).name not in manifests)
    return {"estimated_tasks": row.get("tasks"), "estimated_lines": row.get("lines"),
            "tasks": len(plan["tasks"]) if isinstance(plan.get("tasks"), list) else None, "lines": lines or None}


def with_size(text: str, size: dict[str, Any]) -> str:
    """The Delivery Record with its size section written by the helper, before Deferred Work. Rewritten on every
    Publish. It stays in the trail: the Jira comment leaves it out, like the change history."""
    dash = lambda v: "–" if v in (None, "") else str(v)  # noqa: E731
    lines = size["lines"]
    actual = f"{sum(lines.values())} ({', '.join(f'{r} {n}' for r, n in lines.items())})" if lines else "–"
    rows = ["Written by `factoryctl publish plan`: what the breakdown estimated for this Child Intent, and what was "
            "delivered. Lines are added and deleted, without dependency manifests and lockfiles.", "",
            "| | Estimated (breakdown.md) | Actual |", "|---|---|---|",
            f"| Development Tasks | {dash(size['estimated_tasks'])} | {dash(size['tasks'])} |",
            f"| Changed lines | {dash(size['estimated_lines'])} | {actual} |"]
    block = f"{SIZE_BEGIN}\n" + "\n".join(rows) + f"\n{SIZE_END}"
    if SIZE_BEGIN in text and SIZE_END in text:
        start, stop = text.index(SIZE_BEGIN), text.index(SIZE_END) + len(SIZE_END)
        return text[:start] + block + text[stop:]
    section = f"{SIZE_HEADING}\n\n{block}\n\n"
    at = re.search(r"^## Deferred Work\s*$", text, re.M)
    return text[:at.start()] + section + text[at.start():] if at else text.rstrip("\n") + "\n\n" + section


# v2.25: what the Jira comment leaves out, in this order, when the Delivery Record is too long for one. The Intent, the
# root cause and Deferred Work always stay: they are what the PO reads.
SHORTENED = ("Test coverage", "Development Tasks", "Proof", "Technical Solution (summary)")


def _section_re(heading: str) -> re.Pattern[str]:
    return re.compile(rf"^(## {re.escape(heading)})[ \t]*\n.*?(?=^## |\Z)", re.M | re.S)


def comment(trail: Trail, most: int | None = None) -> dict[str, Any]:
    """The Jira comment with the Delivery Record (v2.25), without the trail's own sections and the helper's markers,
    and short enough for Jira: over `most` characters, `[publish] max_comment_chars` by default, it leaves out the
    sections in SHORTENED one by one, saying where each is. Refused when that isn't enough. Writes nothing."""
    record = read_json(trail.file("publish.json"), {"targets": {}})
    target = next((t for t in record["targets"] if t.startswith("jira:")), None)
    if target is None:
        raise FactoryError(f"{trail.id} has no jira: target: run publish plan first, or its Source Issue is a file")
    limit = trail.cfg.get("publish", "max_comment_chars")
    most = limit if most is None else most
    if not 0 < most <= limit:
        raise FactoryError(f"--max must be from 1 to [publish] max_comment_chars ({limit})")
    delivery = trail.file("delivery.md")
    text = _section_re(SIZE_HEADING.removeprefix("## ")).sub("", without_history(delivery.read_text(encoding="utf-8")))
    text = re.sub(r"\n{3,}", "\n\n", re.sub(r"<!--.*?-->", "", text, flags=re.S)).strip() + "\n"
    if trail.load().get("parent"):
        text = f"Child Intent {trail.id}\n\n{text}"
    full, left_out = len(text), []
    where = delivery.relative_to(trail.cfg.root).as_posix()
    for heading in SHORTENED:
        if len(text) <= most:
            break
        note = f"Left out, as the whole record is too long for a Jira comment. It is in `delivery.md` (`{where}`)."
        shorter = _section_re(heading).sub(lambda m: f"{m.group(1)}\n\n{note}\n\n", text)
        if len(shorter) < len(text):
            text = shorter
            left_out.append(heading)
    if len(text) > most:
        parts = sorted(((len(p), p.splitlines()[0]) for p in re.split(r"(?=^## )", text, flags=re.M) if p.strip()),
                       reverse=True)[:3]
        raise FactoryError(f"{trail.id}: the Delivery Record is {len(text)} characters even without "
                           f"{', '.join(SHORTENED)}, over {most} for a Jira comment. Its longest parts: "
                           + ", ".join(f"{h} ({n})" for n, h in parts) + ". Shorten what you wrote in delivery.md")
    return {"target": target, "body": text, "chars": len(text), "full_chars": full, "left_out": left_out}


def deferred_stories(findings: list[dict[str, Any]], heading: str = "###") -> list[str]:
    """The candidate Stories of the Findings Triage deferred, one per root cause, as lines; empty without any."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for f in findings:
        if f.get("verdict") == "real" and f.get("route") == "defer":
            groups.setdefault(f["group"], []).append(f)
    deferred = [(next((m["story"] for m in members if m.get("story")), None), members) for members in groups.values()]
    lines: list[str] = []
    for story, members in deferred:
        if not story:
            continue
        if story.get("why"):  # v2.25: written for the PO at Triage; the lenses' own words stay in findings.json
            why = [f"- Why: {story['why']}"]
        else:  # deferred before v2.25
            why = [f"- Why: {members[0]['text']} ({members[0]['id']})"] + [f"  - also {m['text']} ({m['id']})" for m in members[1:]]
        lines += [f"{heading} {story['title']}", "", f"- App: {story['app']}", *why, f"- Evidence: {story['evidence']}",
                  f"- Suggested acceptance criterion: {story['ac']}", ""]
    return lines


def with_deferred_work(text: str, findings: list[dict[str, Any]]) -> str:
    """The Delivery Record with its Deferred Work section written from the Findings Triage deferred, so
    the local record and the Jira comment carry the same candidate Stories. Rewritten on every Publish."""
    lines = ["Found in review, outside this Intent. The PO decides whether each becomes a Story; the factory "
             "creates no tickets, and a Story the PO creates enters the factory like any other.", "",
             *(deferred_stories(findings) or ["None.", ""])]
    block = f"{DEFERRED_BEGIN}\n" + "\n".join(lines).rstrip("\n") + f"\n{DEFERRED_END}"
    if DEFERRED_BEGIN in text and DEFERRED_END in text:
        start, stop = text.index(DEFERRED_BEGIN), text.index(DEFERRED_END) + len(DEFERRED_END)
        return text[:start] + block + text[stop:]
    return text.rstrip("\n") + f"\n\n## Deferred Work\n\n{block}\n"
