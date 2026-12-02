"""Publish bookkeeping and the deterministic local publish target (spec §9 factory-accept)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .trail import (DIAGRAM_KINDS, Trail, change_history_problems, cycle, latest_reopen, short_reason,
                    without_history)
from .util import FactoryError, now, read_json, today, write_json, write_text

SECTIONS = [
    ("app-overview", "App overview (draft, generated from code)"),
    ("api-spec", "API spec"),
    ("sequence-diagrams", "Sequence diagrams"),
    ("state-diagrams", "State diagrams"),
    ("activity-diagrams", "Activity diagrams"),
    ("component-diagrams", "Component diagrams"),
    ("data-model", "Data model"),
    ("architecture-decisions", "Architecture decisions"),
    ("changelog", "Change log"),
]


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
    apps = sorted({cfg.app_of(name) for name in state["repos"]})
    for app in apps:
        if cfg.get("publish", "target") == "confluence":
            out.append(f"confluence:{app}")
        else:
            out.append(f"local:{cfg.get('publish', 'local_dir')}/{app}.md")
    return out


def plan(trail: Trail) -> dict[str, Any]:
    state = trail.load()
    if state["state"] not in ("merged", "published"):
        raise FactoryError(f"Publish happens after every PR has merged (state is '{state['state']}')")
    delivery = trail.file("delivery.md")
    if not delivery.exists():
        raise FactoryError("delivery.md (the Delivery Record) must be written before Publish")
    problems = change_history_problems(trail, state)
    if problems:
        raise FactoryError(f"{state['id']}: cannot publish:\n  - " + "\n  - ".join(problems))
    this_cycle = [f for f in trail.findings() if f.get("cycle", 0) == cycle(state)]  # earlier ones went with their delivery
    write_text(delivery, with_deferred_work(delivery.read_text(encoding="utf-8"), this_cycle))
    record = read_json(trail.file("publish.json"), {"targets": {}})
    for target in targets(trail):
        record["targets"].setdefault(target, {"status": "pending"})
    write_json(trail.file("publish.json"), record)
    return record


def mark(trail: Trail, target: str, status: str, detail: str = "") -> dict[str, Any]:
    if status not in ("ok", "failed"):
        raise FactoryError("status must be 'ok' or 'failed'")
    record = read_json(trail.file("publish.json"))
    if not record or target not in record["targets"]:
        raise FactoryError(f"unknown Publish target '{target}' (run publish plan first)")
    record["targets"][target] = {"status": status, "detail": detail, "at": now()}
    write_json(trail.file("publish.json"), record)
    if all(t["status"] == "ok" for t in record["targets"].values()) and trail.load()["state"] == "merged":
        trail.advance("published", "dev", "every Publish target written", internal=True)
    record["state"] = trail.load()["state"]
    return record


def publish_local(trail: Trail) -> dict[str, Any]:
    """Write the record:/local: targets; Jira and Confluence are written by the host agent."""
    record = plan(trail)
    cfg = trail.cfg
    state = trail.load()
    done = {}
    for target, info in record["targets"].items():
        if info["status"] == "ok":
            continue
        kind, _, where = target.partition(":")
        if kind == "record":
            dest = cfg.root / where
            write_text(dest, without_history(trail.file("delivery.md").read_text(encoding="utf-8")).rstrip("\n") + "\n")
        elif kind == "local":
            app = Path(where).stem
            dest = cfg.root / where
            write_text(dest, update_page(dest.read_text(encoding="utf-8") if dest.exists() else f"# {app}\n",
                                         app_sections(trail, app)))
        else:
            continue
        done[target] = str(dest.relative_to(cfg.root))
        record = mark(trail, target, "ok", done[target])
    return {"written": done, "state": trail.load()["state"], "targets": record["targets"]}


def app_sections(trail: Trail, app: str) -> dict[str, dict[str, str]]:
    """Items per factory-owned section, keyed so republishing replaces rather than duplicates."""
    cfg = trail.cfg
    state = trail.load()
    design = trail.file("design")
    items: dict[str, dict[str, str]] = {key: {} for key, _ in SECTIONS}
    reopen = latest_reopen(state)
    before = reopen.get("design", {}) if reopen else {}
    now_digests = trail.design_digests()

    def changed(path: Path) -> bool:
        """After a Reopen, only what this cycle changed is republished: an unchanged copy may be older than the page."""
        rel = path.relative_to(trail.dir).as_posix()
        return not reopen or before.get(rel) != now_digests.get(rel)

    def text_of(path: Path) -> str:
        return without_history(path.read_text(encoding="utf-8")).strip("\n")
    draft = design / f"app-{app}.md"
    if draft.is_file() and changed(draft):  # written by design only when the App had no page to read
        items["app-overview"][app] = f"**{app}** (draft by {state['id']}; replace with a written overview)\n\n{text_of(draft)}"
    api_dir = design / "api"
    if api_dir.is_dir():
        for path in sorted(p for p in api_dir.rglob("*") if p.is_file()):
            rel = path.relative_to(api_dir)
            repo = rel.parts[0]
            if repo in cfg.repos and cfg.app_of(repo) == app and changed(path):
                lang = "yaml" if path.suffix in (".yaml", ".yml") else "json" if path.suffix == ".json" else ""
                items["api-spec"][rel.as_posix()] = f"**{rel.as_posix()}**\n\n```{lang}\n{path.read_text(encoding='utf-8').rstrip()}\n```"
    for path in sorted(design.glob("*.mmd")) if design.is_dir() else []:
        kind = next((k for k in DIAGRAM_KINDS.values() if path.name.startswith(k["prefix"])), None)
        if kind is None or not changed(path):
            continue
        subject = path.stem[len(kind["prefix"]):]
        diagram = f"```mermaid\n{path.read_text(encoding='utf-8').rstrip()}\n```"
        if kind["key"] == "intent":  # flows accumulate, one item per Intent
            key = f"{state['id']}/{path.name}"
            items[kind["section"]][key] = f"**{key}**\n\n{diagram}"
        elif kind["key"] == "subject" and subject or kind["key"] == "app" and subject == app:  # the current one
            items[kind["section"]][subject] = f"**{subject}** (as of {state['id']})\n\n{diagram}"
    decisions = design / "decisions.md"
    if decisions.is_file() and changed(decisions):
        items["architecture-decisions"][state["id"]] = f"**{state['id']}**: {state['title']}\n\n{nested(text_of(decisions))}"
    prs = ", ".join(info.get("pr", "") for info in state["repos"].values() if info.get("pr"))
    if reopen:  # a line per delivery: the earlier ones stay in the log
        items["changelog"][f"{state['id']}/reopen-{reopen['n']}"] = \
            f"- {state['id']} · {today()} · {state['title']} (reopen {reopen['n']}: {short_reason(reopen, 160)}) · {prs}"
    else:
        items["changelog"][state["id"]] = f"- {state['id']} · {today()} · {state['title']} · {prs}"
    return items


def nested(text: str) -> str:
    """A design file's text set inside a factory-owned section: its top '# ' heading dropped and every other heading
    one level deeper, so the page's own level-2 headings stay the factory's sections."""
    lines = text.strip("\n").splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    out, fenced = [], False
    for ln in lines:
        if ln.lstrip().startswith("```"):
            fenced = not fenced
        out.append("#" + ln if not fenced and re.match(r"#{2,5} ", ln) else ln)  # never inside a code block
    return "\n".join(out).strip("\n")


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


ITEM_RE = re.compile(r"<!-- factory:item (.+?) -->\n(.*?)\n<!-- /factory:item -->", re.S)


def update_page(text: str, sections: dict[str, dict[str, str]]) -> str:
    """Replace only factory-owned items; everything outside the markers is left as it was."""
    for key, heading in SECTIONS:
        begin, end = f"<!-- factory:begin {key} -->", f"<!-- factory:end {key} -->"
        if begin not in text:
            if not sections.get(key):
                continue  # don't add an empty section the page never had
            text = text.rstrip("\n") + f"\n\n## {heading}\n\n{begin}\n{end}\n"
        start = text.index(begin) + len(begin)
        stop = text.index(end, start)
        existing = {m.group(1): m.group(2) for m in ITEM_RE.finditer(text[start:stop])}
        existing.update(sections.get(key, {}))
        body = "\n".join(f"<!-- factory:item {k} -->\n{v}\n<!-- /factory:item -->" for k, v in existing.items())
        text = text[:start] + ("\n" + body + "\n" if body else "\n") + text[stop:]
    return text
