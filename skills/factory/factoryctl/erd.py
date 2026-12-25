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


# --- v2.16: the Data Dictionary (4.4 of the SDS) ------------------------------------------------------------------
TABLE_TYPES = {"M": "Master", "L": "Log", "T": "Transaction", "C": "Config", "R": "Reference", "I": "Interface"}
TABLE_RE = re.compile(r'^%%\s*table\s+(\S+)(?:\s+(\S+))?(?:\s+"(.*)")?\s*$')
KEYS = {"PK", "FK", "UK"}
LENGTH_RE = re.compile(r"\((\d+(?:\s*,\s*\d+)?)\)")
VALUES_RE = re.compile(r"\bvalues:\s*([^;]+?)\s*(?:;|$)", re.I)


def tables(text: str) -> dict[str, dict[str, str]]:
    """Entity name → {type, description} from its `%% table <NAME> <M|L|T|C|R|I> "<description>"` line; type is the
    letter as written, so a wrong one can be named."""
    out = {}
    for line in text.replace("\r\n", "\n").split("\n"):
        m = TABLE_RE.match(line.strip())
        if m:
            out[m.group(1)] = {"type": m.group(2) or "", "description": (m.group(3) or "").strip()}
    return out


def table_problems(name: str, text: str) -> list[str]:
    """An ER diagram names each entity's kind of table and what it holds, for the Data Dictionary (v2.16)."""
    entities = parse(text)
    if entities is None:
        return []
    named = tables(text)
    problems = []
    missing = [e for e in entities if e not in named]
    if missing:
        problems.append(f"{name}: add a line '%% table <NAME> <TYPE> \"<what it holds>\"' for "
                        f"{', '.join(missing)}, with TYPE one of {', '.join(TABLE_TYPES)} "
                        f"({', '.join(f'{k} = {v}' for k, v in TABLE_TYPES.items())}): the Data Dictionary lists them")
    for entity, info in named.items():
        if entity not in entities:
            problems.append(f"{name}: '%% table {entity}' names no entity of the diagram")
        elif info["type"].upper() not in TABLE_TYPES:
            problems.append(f"{name}: the table type of {entity} is {info['type'] or 'missing'}; it is one of "
                            f"{', '.join(TABLE_TYPES)}")
        elif not info["description"]:
            problems.append(f"{name}: '%% table {entity} {info['type']}' needs its description in quotes")
    return problems


def _column(line: str) -> dict[str, str] | None:
    """`type name [PK, FK] ["comment"]` → {type, name, keys, comment}."""
    m = re.match(r'^(\S+)\s+(\S+)\s*(.*?)\s*(?:"(.*)")?\s*$', line.strip())
    if not m or m.group(1).startswith('"'):
        return None
    keys = {k.strip().upper() for k in re.split(r"[,\s]+", m.group(3)) if k.strip()}
    return {"type": m.group(1), "name": m.group(2).lstrip("*"), "keys": sorted(keys & KEYS),
            "comment": (m.group(4) or "").strip()}


def dictionary(text: str) -> list[dict[str, object]]:
    """The tables of an ER diagram for the Data Dictionary: name, type letter, description and its columns, each
    with data type, length, description, required (PK, Y or blank) and accepted values. A column is required unless
    its comment starts with `null:`; its accepted values are the comment's `values: A|B`."""
    statements = _statements(text)
    if statements is None:
        return []
    named = tables(text)
    cols: dict[str, list[dict[str, str]]] = {}
    block: str | None = None

    def add(entity: str, body: str) -> None:
        col = _column(body) if body.strip() else None
        if col:
            cols[entity].append(col)
    for line in statements:
        if block is not None:
            body, closed = (line.split("}", 1)[0], True) if "}" in line else (line, False)
            add(block, body)
            if closed:
                block = None
            continue
        m = ENTITY_RE.match(line)
        if not m or line.split()[0].rstrip(":").lower() in SKIP or RELATIONSHIP_RE.match(line):
            continue
        cols.setdefault(m.group(1), [])
        if m.group(2):
            inner = m.group(2)[1:]
            body, closed = (inner.split("}", 1)[0], True) if "}" in inner else (inner, False)
            add(m.group(1), body)
            if not closed:
                block = m.group(1)
    out = []
    for entity, columns_ in cols.items():
        rows = []
        for c in columns_:
            comment = c["comment"]
            nullable = comment.lower().startswith("null:")
            values = VALUES_RE.search(comment)
            described = VALUES_RE.sub("", comment[5:] if nullable else comment).strip(" ;,")
            length = LENGTH_RE.search(c["type"])
            rows.append({"name": c["name"], "type": LENGTH_RE.sub("", c["type"]), "length": length.group(1).replace(" ", "") if length else "",
                         "description": described, "required": "PK" if "PK" in c["keys"] else ("" if nullable else "Y"),
                         "values": values.group(1).replace("|", ", ") if values else ""})
        info = named.get(entity, {})
        out.append({"name": entity, "type": info.get("type", "").upper(), "description": info.get("description", ""),
                    "columns": rows})
    return out
