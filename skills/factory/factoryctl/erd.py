"""A reader for Mermaid ER diagrams (erDiagram): the entities and the attributes each one lists.

It reads enough of the syntax for the factory's checks: an entity's attribute block (`NAME { type name PK "comment" }`,
on one line or many, with an optional `NAME["Alias"]`), a relationship (`A ||--o{ B : label`), and a lone entity
name. Styling and accessibility statements are skipped."""
from __future__ import annotations

import re

NAME = r"[A-Za-z_][\w-]*"
ENTITY_RE = re.compile(rf"^({NAME})(?:\s*\[[^\]]*\])?\s*(\{{.*)?$")
RELATIONSHIP_RE = re.compile(rf"^({NAME})(?:\[[^\]]*\])?\s+(.+?)\s+({NAME})(?:\[[^\]]*\])?\s*:")
SKIP = ("direction", "style", "classdef", "class", "acctitle", "accdescr", "title")


def _statements(text: str) -> list[str] | None:
    """The lines of the diagram after `erDiagram`, without front matter and %% comments; None: not an erDiagram."""
    lines = text.replace("\r\n", "\n").split("\n")
    i = 0
    if lines and lines[0].strip() == "---":
        i = next((n for n in range(1, len(lines)) if lines[n].strip() == "---"), len(lines)) + 1
    body = [ln.strip() for ln in lines[i:] if ln.strip() and not ln.strip().startswith("%%")]
    if not body or body[0].split()[0] != "erDiagram":
        return None
    first = body[0][len("erDiagram"):].strip()
    return ([first] if first else []) + body[1:]


def _attribute(line: str) -> str:
    """The attribute name in `type name [keys] ["comment"]`, or "" for a line that isn't one."""
    parts = line.split()
    return parts[1].lstrip("*") if len(parts) >= 2 and not parts[0].startswith('"') else ""


def parse(text: str) -> dict[str, list[str]] | None:
    """Entity name → the names of its attributes, in order (an entity seen only in a relationship has none).
    None: the text isn't an erDiagram."""
    statements = _statements(text)
    if statements is None:
        return None
    entities: dict[str, list[str]] = {}
    block: str | None = None
    for line in statements:
        if block is not None:
            body, closed = (line.split("}", 1)[0], True) if "}" in line else (line, False)
            if body.strip() and _attribute(body):
                entities[block].append(_attribute(body))
            if closed:
                block = None
            continue
        if line.split()[0].rstrip(":").lower() in SKIP:
            continue
        rel = RELATIONSHIP_RE.match(line)
        if rel and re.search(r"--|\.\.|\bto\b", rel.group(2)):  # A <cardinality> B : label
            for name in (rel.group(1), rel.group(3)):
                entities.setdefault(name, [])
            continue
        m = ENTITY_RE.match(line)
        if not m:
            continue
        name, rest = m.group(1), m.group(2)
        entities.setdefault(name, [])
        if rest:
            inner = rest[1:]
            body, closed = (inner.split("}", 1)[0], True) if "}" in inner else (inner, False)
            if body.strip() and _attribute(body):
                entities[name].append(_attribute(body))
            if not closed:
                block = name
    return entities


def columns(entities: dict[str, list[str]]) -> dict[str, set[str]]:
    """Entity name (lower case) → its attribute names (lower case): SQL names don't depend on case."""
    return {name.lower(): {a.lower() for a in attrs} for name, attrs in entities.items()}
