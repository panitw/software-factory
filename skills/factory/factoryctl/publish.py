"""Publish bookkeeping and the deterministic local publish target (spec §9 factory-accept)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .trail import Trail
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
    if not trail.file("delivery.md").exists():
        raise FactoryError("delivery.md (the Delivery Record) must be written before Publish")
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
            write_text(dest, trail.file("delivery.md").read_text(encoding="utf-8"))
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
    draft = design / f"app-{app}.md"
    if draft.is_file():  # written by design only when the App had no page to read
        items["app-overview"][app] = f"**{app}** (draft by {state['id']}; replace with a written overview)\n\n{draft.read_text(encoding='utf-8').rstrip()}"
    api_dir = design / "api"
    if api_dir.is_dir():
        for path in sorted(p for p in api_dir.rglob("*") if p.is_file()):
            rel = path.relative_to(api_dir)
            repo = rel.parts[0]
            if repo in cfg.repos and cfg.app_of(repo) == app:
                lang = "yaml" if path.suffix in (".yaml", ".yml") else "json" if path.suffix == ".json" else ""
                items["api-spec"][rel.as_posix()] = f"**{rel.as_posix()}**\n\n```{lang}\n{path.read_text(encoding='utf-8').rstrip()}\n```"
    for path in sorted(design.glob("*.mmd")) if design.is_dir() else []:
        kind, _, subject = path.stem.partition("-")
        diagram = f"```mermaid\n{path.read_text(encoding='utf-8').rstrip()}\n```"
        if kind in ("sequence", "activity"):  # flows: one item per Intent, so they accumulate
            key = f"{state['id']}/{path.name}"
            items[f"{kind}-diagrams"][key] = f"**{key}**\n\n{diagram}"
        elif kind == "state" and subject:  # one current diagram per entity
            items["state-diagrams"][subject] = f"**{subject}** (as of {state['id']})\n\n{diagram}"
        elif kind in ("component", "data") and subject == app:  # one current diagram per App
            section = "component-diagrams" if kind == "component" else "data-model"
            items[section][app] = f"**{app}** (as of {state['id']})\n\n{diagram}"
    decisions = design / "decisions.md"
    if decisions.is_file():
        items["architecture-decisions"][state["id"]] = f"**{state['id']}**: {state['title']}\n\n{decisions.read_text(encoding='utf-8').rstrip()}"
    prs = ", ".join(info.get("pr", "") for info in state["repos"].values() if info.get("pr"))
    items["changelog"][f"{state['id']}"] = f"- {state['id']} · {today()} · {state['title']} · {prs}"
    return items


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
