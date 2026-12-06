"""Data flow diagrams (v2.6): a Mermaid flowchart drawn with the three DFD shapes, every flow labelled with the
data it carries, and every flow passing through a process.

    flowchart LR
        officer[Branch officer]
        p1((1. Submit request))
        d1[(D1 Tasks)]
        officer -->|request| p1
        p1 -->|new task| d1

Only what a reviewer would otherwise have to check by eye is read here; Mermaid itself renders the rest."""
from __future__ import annotations

import re

SHAPE_HELP = ("an external entity is id[name], a process id((1. name)) and a data store id[(D1 name)]")
# Statements that draw no node or flow.
SKIP_RE = re.compile(r"^(subgraph|end|classDef|class|style|linkStyle|click|direction|accTitle|accDescr)\b")
ID_RE = re.compile(r"\s*([A-Za-z_]\w*)")


def _shape(opening: str, closing: str) -> re.Pattern[str]:
    return re.compile(r"\s*" + re.escape(opening) + r'\s*(?:"([^"]*)"|(.*?))\s*' + re.escape(closing))


# Longest openings first: '(((' before '((' before '(', '[(' and '[[' before '['.
SHAPES = [("other", _shape("(((", ")))")), ("process", _shape("((", "))")), ("store", _shape("[(", ")]")),
          ("other", _shape("[[", "]]")), ("other", _shape("([", "])")), ("other", _shape("[/", "]")),
          ("other", _shape("[\\", "]")), ("entity", _shape("[", "]")), ("other", _shape("{{", "}}")),
          ("other", _shape("{", "}")), ("other", _shape("(", ")")), ("other", _shape(">", "]"))]
EDGE_RE = re.compile(r"\s*(?:-->\s*(?:\|(?P<pipe>[^|]*)\|)?|--\s+(?P<text>[^>]*?)\s*-->"
                     r"|(?P<other><-->|-\.->|-\.-|==>|===|---|~~~|--[ox]|<--))")
NUMBERED_RE = re.compile(r"^\d+(\.\d+)*\.?\s+\S")
KIND_NAMES = {"entity": "external entity", "process": "process", "store": "data store"}


def _node(line: str, pos: int) -> tuple[str, str, str, int] | None:
    """(id, kind, text, end) of the node at `pos`: kind '' when it has no shape here."""
    m = ID_RE.match(line, pos)
    if not m:
        return None
    end = m.end()
    for kind, pattern in SHAPES:
        s = pattern.match(line, end)
        if s:
            return m.group(1), kind, (s.group(1) if s.group(1) is not None else s.group(2) or "").strip(), s.end()
    return m.group(1), "", "", end


def _statements(text: str) -> tuple[str, list[tuple[int, str]]]:
    """The header, and (line number, statement) for each line after it, without front matter and %% comments."""
    lines = text.replace("\r\n", "\n").split("\n")
    i = 0
    if lines and lines[0].strip() == "---":
        i = next((n for n in range(1, len(lines)) if lines[n].strip() == "---"), len(lines)) + 1
    out, header = [], ""
    for n in range(i, len(lines)):
        line = lines[n].strip().rstrip(";").strip()
        if not line or line.startswith("%%"):
            continue
        if not header:
            header = line
            continue
        out.append((n + 1, line))
    return header, out


def problems(name: str, text: str) -> list[str]:
    first, statements = _statements(text)
    if not first.startswith("flowchart"):
        return [f"{name} is a data flow diagram, so it is a Mermaid flowchart (flowchart LR), drawn with the DFD "
                f"shapes: {SHAPE_HELP}"]
    out: list[str] = []
    kinds: dict[str, str] = {}
    texts: dict[str, str] = {}
    flows: list[tuple[int, str, str]] = []
    for n, line in statements:
        if SKIP_RE.match(line):
            continue
        where = f"{name} line {n}"
        if "&" in line:
            out.append(f"{where}: write one data flow per line, without '&'")
            continue
        node = _node(line, 0)
        if node is None:
            out.append(f"{where}: can't read this line as a node or a data flow")
            continue
        nodes = [node]
        pos, bad = node[3], False
        while pos < len(line):
            edge = EDGE_RE.match(line, pos)
            if not edge:
                out.append(f"{where}: can't read {line[pos:].strip()!r}: {SHAPE_HELP}, and a flow is a -->|data| b")
                bad = True
                break
            if edge.group("other"):
                out.append(f"{where}: write each data flow as a -->|data| b, not {edge.group('other')!r}: a flow "
                           "has one direction")
                bad = True
                break
            label = (edge.group("pipe") if edge.group("pipe") is not None else edge.group("text") or "").strip()
            nxt = _node(line, edge.end())
            if nxt is None:
                out.append(f"{where}: a data flow needs a node at each end")
                bad = True
                break
            if not label:
                out.append(f"{where}: the flow from {nodes[-1][0]} to {nxt[0]} has no label: write the data it "
                           "carries, as -->|data|")
            flows.append((n, nodes[-1][0], nxt[0]))
            nodes.append(nxt)
            pos = nxt[3]
        if bad:
            continue
        for nid, kind, label, _ in nodes:
            if not kind:
                continue
            if kind == "other":
                out.append(f"{where}: {nid} has a shape a data flow diagram doesn't use: {SHAPE_HELP}")
                kinds.setdefault(nid, kind)
                continue
            if nid in kinds and kinds[nid] != kind:
                out.append(f"{where}: {nid} is drawn as a {KIND_NAMES.get(kinds[nid], 'other shape')} and as a "
                           f"{KIND_NAMES[kind]}: give each node one shape")
                continue
            kinds.setdefault(nid, kind)
            texts.setdefault(nid, label)
    for nid in sorted({a for _, a, _ in flows} | {b for _, _, b in flows}):
        if nid not in kinds:
            out.append(f"{name}: {nid} has no shape: {SHAPE_HELP}")
    for nid, kind in sorted(kinds.items()):
        if kind == "process" and not NUMBERED_RE.match(texts.get(nid, "")):
            out.append(f"{name}: the process {nid} needs its number, as {nid}((1. {texts.get(nid) or 'name'}))")
    if not any(k == "process" for k in kinds.values()):
        out.append(f"{name} has no process: draw each step that takes in or hands on data as id((1. name))")
    for n, a, b in flows:
        if kinds.get(a) in ("entity", "store") and kinds.get(b) in ("entity", "store"):
            out.append(f"{name} line {n}: the flow from {a} ({KIND_NAMES[kinds[a]]}) to {b} ({KIND_NAMES[kinds[b]]}) "
                       "doesn't pass through a process: in a data flow diagram, data moves between external "
                       "entities and data stores only through a process")
    return out
