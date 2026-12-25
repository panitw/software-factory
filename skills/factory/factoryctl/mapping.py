"""Field Mappings (ADR-0010): for one API method, the table column each request and response field is read from or
written to. A file `design/mapping-<name>.md` holds one table whose first column is Field:

    | Field | Column | Rule | AC |
    |---|---|---|---|
    | `request.body.amount` | `PAYMENT.amount` | more than 0 | AC-1 |
    | `response.body.at` | `computed: time of the response` | | |

It describes the whole method as built. The AC column belongs to the Intent, so the method's page under 4.6 leaves it out."""
from __future__ import annotations

import re

COLUMNS = ("field", "column", "rule", "ac")
NOT_A_COLUMN = ("computed:", "external:")
COLUMN_RE = re.compile(r"^([A-Za-z_][\w-]*)\.([A-Za-z_]\w*)$")


def _cells(line: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def _plain(cell: str) -> str:
    return cell.replace("**", "").replace("`", "").strip("*_ ").strip()


def table(text: str) -> tuple[list[str], list[list[str]]] | None:
    """(header, rows) of the first table whose first column is Field, with each cell as written. None: no such table."""
    lines = text.replace("\r\n", "\n").split("\n")
    for i, line in enumerate(lines):
        if not line.strip().startswith("|"):
            continue
        header = _cells(line)
        if _plain(header[0]).lower() != "field":
            continue
        rows = []
        for ln in lines[i + 1:]:
            if not ln.strip().startswith("|"):
                break
            cells = _cells(ln)
            if all(set(c) <= set("-: ") for c in cells):
                continue
            rows.append(cells + [""] * (len(header) - len(cells)))
        return header, rows
    return None


def rows(text: str) -> list[dict[str, str]] | None:
    """The table's rows as {column name (lower case): plain cell}. None: the file has no Field table."""
    found = table(text)
    if found is None:
        return None
    header, body = found
    names = [_plain(h).lower() for h in header]
    return [{name: _plain(r[i]) for i, name in enumerate(names)} for r in body]


def render(text: str, with_ac: bool) -> str:
    """The Field table as Markdown, without the AC column unless `with_ac`."""
    found = table(text)
    if found is None:
        return ""
    header, body = found
    keep = [i for i, h in enumerate(header) if with_ac or _plain(h).lower() != "ac"]
    out = ["| " + " | ".join(header[i] for i in keep) + " |", "|" + "---|" * len(keep)]
    out += ["| " + " | ".join(r[i] if i < len(r) else "" for i in keep) + " |" for r in body]
    return "\n".join(out).replace("|  |", "| |")


def row_problems(name: str, rows: list[dict[str, str]], er: dict[str, set[str]] | None, app: str,
                 acs: list[str]) -> list[str]:
    """What is wrong with the rows of the Field Mapping `name`, against its App's ER diagram (entity → attributes,
    lower case; None: the App has none) and the Intent's acceptance criteria."""
    problems: list[str] = []
    needs_er = False
    for r in rows:
        field, column = r.get("field", ""), r.get("column", "")
        if not field.startswith(("request.", "response.")):
            problems.append(f"{name}: field {field!r} starts with 'request.' or 'response.', such as request.body.amount")
        for ac in [a.strip() for a in r.get("ac", "").split(",") if a.strip() and a.strip() not in ("-", "–")]:
            if ac not in acs:
                problems.append(f"{name}: {field!r} serves {ac}, which intent.md doesn't have")
        if not column or column in ("-", "–"):
            problems.append(f"{name}: {field!r} names no column: write table.column, 'computed: <how>' or "
                            "'external: <system>'")
            continue
        if column.lower().startswith(NOT_A_COLUMN):
            continue
        for ref in [c.strip() for c in column.split(",") if c.strip()]:
            m = COLUMN_RE.match(ref)
            if not m:
                problems.append(f"{name}: {field!r}: {ref!r} is not table.column")
            elif er is None:
                needs_er = True
            elif m.group(1).lower() not in er:
                problems.append(f"{name}: {field!r}: {m.group(1)} is not an entity of {app}'s ER diagram")
            elif m.group(2).lower() not in er[m.group(1).lower()]:
                problems.append(f"{name}: {field!r}: {ref} is not an attribute of {m.group(1)} in {app}'s ER diagram")
    if needs_er:
        problems.insert(0, f"{name}: {app} has no ER diagram to check its columns against: draw the whole App's "
                           f"er-{app}.mmd from the code (its first ER diagram), listing every column")
    return problems


def changed(text: str) -> tuple[str, int, int] | None:
    """v2.19: the Field table with only the rows an acceptance criterion names (the fields this Intent changed),
    as Markdown with the AC column, and (rows kept, rows in all). None: the file has no Field table or no AC column."""
    found = table(text)
    if found is None:
        return None
    header, body = found
    ac = next((i for i, h in enumerate(header) if _plain(h).lower() == "ac"), None)
    if ac is None:
        return None
    kept = [r for r in body if _plain(r[ac]) not in ("", "-", "–")]
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(r[:len(header)]) + " |" for r in kept]
    return "\n".join(out).replace("|  |", "| |"), len(kept), len(body)
