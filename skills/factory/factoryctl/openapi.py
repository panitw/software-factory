"""The paths and methods of an OpenAPI spec, each with its own text, for the SDS's API pages.

Standard library only, so YAML isn't parsed: a block-style YAML spec is sliced by indentation, which keeps each
path's and method's text exactly as written. JSON is parsed. A spec whose paths can't be read this way (flow-style
YAML, or not OpenAPI at all) has no paths, and no method pages.

v2.21: `load` reads the whole spec as data for the method pages' tables (JSON parsed, block-style YAML read by a
small reader), and the helpers below follow its `$ref`s."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_YAML_PATH_RE = re.compile(r"""^(?P<indent> +)(?P<q>['"]?)(?P<path>/[^'"]*?)(?P=q)\s*:\s*(#.*)?$""")
_YAML_KEY_RE = re.compile(r"^(?P<indent> +)(?P<key>[A-Za-z_$][\w$-]*)\s*:")


@dataclass
class PathItem:
    path: str
    text: str  # the whole path item, as written
    methods: dict[str, str] = field(default_factory=dict)  # lower-case method → its text, as written


@dataclass
class Spec:
    language: str  # yaml | json | "" (another format)
    paths: dict[str, PathItem] | None  # None: the paths can't be read


def language_of(name: str) -> str:
    lower = name.lower()
    return "yaml" if lower.endswith((".yaml", ".yml")) else "json" if lower.endswith(".json") else ""


def parse(text: str, name: str) -> Spec:
    language = language_of(name)
    if language == "json":
        return Spec(language, _json_paths(text))
    if language == "yaml":
        return Spec(language, _yaml_paths(text))
    return Spec(language, None)


def _json_paths(text: str) -> dict[str, PathItem] | None:
    try:
        doc = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None
    paths = doc.get("paths") if isinstance(doc, dict) else None
    if not isinstance(paths, dict):
        return None
    out = {}
    for path, item in paths.items():
        if not isinstance(item, dict):
            continue
        methods = {m: json.dumps({m: op}, indent=2, ensure_ascii=False) for m, op in item.items() if m in METHODS}
        out[path] = PathItem(path, json.dumps({path: item}, indent=2, ensure_ascii=False), methods)
    return out


def _significant(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _block(lines: list[str], start: int, indent: int) -> int:
    """The end (exclusive) of the block that starts at `start` with a key at `indent`: up to the next significant
    line indented at most as far. Trailing blank and comment lines are left out."""
    end = start + 1
    last = start + 1
    while end < len(lines):
        if _significant(lines[end]):
            if _indent(lines[end]) <= indent:
                break
            last = end + 1
        end += 1
    return last


def _dedent(lines: list[str], by: int) -> str:
    return "\n".join(ln[by:] if ln[:by].strip() == "" else ln.lstrip() for ln in lines).rstrip("\n")


def _yaml_paths(text: str) -> dict[str, PathItem] | None:
    lines = text.replace("\r\n", "\n").split("\n")
    top = next((i for i, ln in enumerate(lines) if re.match(r"^paths\s*:\s*(#.*)?$", ln)), None)
    if top is None:
        return None
    end = _block(lines, top, 0)
    out: dict[str, PathItem] = {}
    i = top + 1
    path_indent = None
    while i < end:
        line = lines[i]
        if not _significant(line):
            i += 1
            continue
        m = _YAML_PATH_RE.match(line)
        if path_indent is None:
            path_indent = _indent(line)
        if not m or _indent(line) != path_indent:
            return None  # something this slicer doesn't understand: no paths rather than wrong ones
        stop = _block(lines, i, path_indent)
        item = lines[i:stop]
        methods: dict[str, str] = {}
        method_indent = None
        j = i + 1
        while j < stop:
            if _significant(lines[j]):
                if method_indent is None:
                    method_indent = _indent(lines[j])
                k = _YAML_KEY_RE.match(lines[j])
                if k and _indent(lines[j]) == method_indent:
                    mstop = _block(lines, j, method_indent)
                    if k.group("key").lower() in METHODS:
                        methods[k.group("key").lower()] = _dedent(lines[j:mstop], method_indent)
                    j = mstop
                    continue
            j += 1
        out[m.group("path")] = PathItem(m.group("path"), _dedent(item, path_indent), methods)
        i = stop
    return out


def slug(path: str) -> str:
    """A file-name-safe name for a path: /payments/{id} → payments-id, / → root."""
    s = re.sub(r"[^A-Za-z0-9]+", "-", path).strip("-").lower()
    return s or "root"


def slugs(paths: list[str]) -> dict[str, str]:
    """A unique slug per path; paths whose slugs collide (/a-b and /a/b) get a short hash."""
    plain = {p: slug(p) for p in paths}
    counts: dict[str, int] = {}
    for s in plain.values():
        counts[s] = counts.get(s, 0) + 1
    return {p: s if counts[s] == 1 else f"{s}-{hashlib.sha1(p.encode()).hexdigest()[:6]}" for p, s in plain.items()}


@dataclass
class Change:
    path: str
    method: str
    kind: str  # added | changed | removed
    text: str  # the method's text after the change ("" when removed)


def diff(before: Spec | None, after: Spec) -> list[Change]:
    """The methods an Intent added, changed or removed, path by path, in the order of the spec after the change."""
    old = before.paths if before and before.paths else {}
    new = after.paths or {}
    out: list[Change] = []
    for path in list(new) + [p for p in old if p not in new]:
        o, n = old.get(path), new.get(path)
        o_methods, n_methods = (o.methods if o else {}), (n.methods if n else {})
        for method in [m for m in METHODS if m in n_methods or m in o_methods]:
            if method not in o_methods:
                out.append(Change(path, method, "added", n_methods[method]))
            elif method not in n_methods:
                out.append(Change(path, method, "removed", ""))
            elif o_methods[method] != n_methods[method]:
                out.append(Change(path, method, "changed", n_methods[method]))
    return out


# --- v2.21: the spec as data, for an endpoint page's tables ----------------------------------------------------
class Unreadable(ValueError):
    """YAML this reader doesn't take: anchors, aliases, tags, or a layout it can't follow."""


def load(text: str, name: str) -> Any:
    """The whole spec as data: JSON parsed, block-style YAML read by a small reader that covers what OpenAPI files
    use (mappings, sequences, plain and quoted scalars, block scalars, flow collections). None when it can't be read:
    the endpoint pages then show each method's text as written, without tables."""
    language = language_of(name)
    try:
        if language == "json":
            return json.loads(text)
        if language == "yaml":
            return _Yaml(text).document()
    except (Unreadable, json.JSONDecodeError, ValueError, IndexError, RecursionError):
        return None
    return None


_PLAIN_SPECIAL = {"true": True, "True": True, "TRUE": True, "false": False, "False": False, "FALSE": False,
                  "null": None, "Null": None, "NULL": None, "~": None}
_INT_RE = re.compile(r"^[-+]?(0|[1-9][0-9]*)$")
_FLOAT_RE = re.compile(r"^[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?$")


def _uncomment(s: str) -> str:
    """The line without its comment: a `#` at the start or after a space, outside quotes."""
    quote, i = "", 0
    while i < len(s):
        ch = s[i]
        if quote:
            if quote == '"' and ch == "\\":
                i += 2
                continue
            if ch == quote:
                if quote == "'" and s[i + 1:i + 2] == "'":
                    i += 2
                    continue
                quote = ""
        elif ch in "'\"" and (i == 0 or s[i - 1] in " \t[{,:-"):
            quote = ch
        elif ch == "#" and (i == 0 or s[i - 1] in " \t"):
            return s[:i].rstrip()
        i += 1
    return s.rstrip()


def _scalar(s: str) -> Any:
    s = s.strip()
    if not s:
        return None
    if s[0] in "&*!" or s.startswith(("%", "@", "`")):
        raise Unreadable(s)
    if s[0] == '"':
        if not s.endswith('"') or len(s) < 2:
            raise Unreadable(s)
        return _unescape(s[1:-1])
    if s[0] == "'":
        if not s.endswith("'") or len(s) < 2:
            raise Unreadable(s)
        return s[1:-1].replace("''", "'")
    if s in _PLAIN_SPECIAL:
        return _PLAIN_SPECIAL[s]
    if _INT_RE.match(s):
        return int(s)
    if _FLOAT_RE.match(s) and any(c.isdigit() for c in s):
        return float(s)
    return s


_ESCAPES = {"0": "\0", "a": "\a", "b": "\b", "t": "\t", "\t": "\t", "n": "\n", "v": "\v", "f": "\f", "r": "\r",
            "e": "\x1b", " ": " ", '"': '"', "/": "/", "\\": "\\", "N": "\x85", "_": "\xa0", "L": "\u2028",
            "P": "\u2029"}


def _unescape(body: str) -> str:
    """A double-quoted scalar's text, its YAML escapes decoded."""
    out, i = [], 0
    while i < len(body):
        ch = body[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        nxt = body[i + 1:i + 2]
        if nxt in _ESCAPES:
            out.append(_ESCAPES[nxt])
            i += 2
        elif nxt in ("x", "u", "U"):
            size = {"x": 2, "u": 4, "U": 8}[nxt]
            out.append(chr(int(body[i + 2:i + 2 + size], 16)))
            i += 2 + size
        else:
            raise Unreadable(body)
    return "".join(out)


def _split_key(s: str) -> tuple[str, str] | None:
    """`key: rest` → (key, rest); None when the line holds no mapping key."""
    if not s:
        return None
    if s[0] in "'\"":
        q = s[0]
        i = 1
        while i < len(s):
            if s[i] == q:
                if q == "'" and s[i + 1:i + 2] == "'":
                    i += 2
                    continue
                if q == '"' and s[i - 1] == "\\":
                    i += 1
                    continue
                break
            i += 1
        rest = s[i + 1:]
        if not rest.startswith(":") or (len(rest) > 1 and rest[1] not in " \t"):
            return None
        return str(_scalar(s[:i + 1])), rest[1:].strip()
    if s[0] in "[{":
        return None
    m = re.match(r"^([^#:][^:]*?|):(\s+|$)", s)
    if not m or not m.group(1).strip():
        return None
    return m.group(1).strip(), s[m.end():].strip()


class _Yaml:
    def __init__(self, text: str) -> None:
        self.lines = text.replace("\r\n", "\n").split("\n")
        self.i = 0

    def document(self) -> Any:
        self._skip()
        if self.i < len(self.lines) and self.lines[self.i].strip() == "---":
            self.i += 1
            self._skip()
        if self.i >= len(self.lines):
            return None
        value = self._node(self._indent())
        self._skip()
        if self.i < len(self.lines) and self.lines[self.i].strip() not in ("...", "---"):
            raise Unreadable(self.lines[self.i])
        return value

    def _skip(self) -> None:
        while self.i < len(self.lines) and not _uncomment(self.lines[self.i]).strip():
            self.i += 1

    def _indent(self) -> int:
        line = self.lines[self.i]
        if "\t" in line[:len(line) - len(line.lstrip())]:
            raise Unreadable("tab indentation")
        return len(line) - len(line.lstrip(" "))

    def _content(self) -> str:
        return _uncomment(self.lines[self.i]).strip()

    def _node(self, indent: int) -> Any:
        c = self._content()
        if c == "-" or c.startswith("- "):
            return self._seq(indent)
        if _split_key(c) is not None:
            return self._map(indent)
        self.i += 1  # a scalar or flow collection on a line of its own, below its key
        return self._flow_or_plain(c, indent - 1)

    def _map(self, indent: int) -> dict[str, Any]:
        out: dict[str, Any] = {}
        while self.i < len(self.lines):
            self._skip()
            if self.i >= len(self.lines) or self._indent() != indent:
                break
            c = self._content()
            if c.startswith("- ") or c == "-" or c in ("---", "..."):
                break
            kv = _split_key(c)
            if kv is None:
                raise Unreadable(c)
            key, rest = kv
            if key == "<<":
                raise Unreadable("merge key")
            self.i += 1
            out[key] = self._value(rest, indent, in_map=True)
        return out

    def _seq(self, indent: int) -> list[Any]:
        out: list[Any] = []
        while self.i < len(self.lines):
            self._skip()
            if self.i >= len(self.lines) or self._indent() != indent:
                break
            c = self._content()
            if not (c == "-" or c.startswith("- ")):
                break
            rest = c[1:].lstrip()
            if not rest:
                self.i += 1
                out.append(self._value("", indent, in_map=False))
                continue
            col = indent + (len(c) - len(rest))
            if rest.startswith("- ") or rest == "-" or _split_key(rest) is not None:
                self.lines[self.i] = " " * col + rest  # the item's first line, as if it began where its text does
                out.append(self._node(col))
                continue
            self.i += 1
            out.append(self._value(rest, indent, in_map=False))
        return out

    def _value(self, rest: str, indent: int, in_map: bool) -> Any:
        """A key's or item's value: `rest` on its line, or the block below it."""
        if rest and rest[0] in "|>":
            return self._block_scalar(rest, indent)
        if rest:
            return self._flow_or_plain(rest, indent)
        self._skip()
        if self.i >= len(self.lines):
            return None
        below = self._indent()
        c = self._content()
        if below > indent:
            return self._node(below)
        if in_map and below == indent and (c == "-" or c.startswith("- ")):
            return self._seq(indent)  # a sequence may sit at its key's own indentation
        return None

    def _flow_or_plain(self, s: str, indent: int) -> Any:
        if s[:1] in "[{":
            text = s
            while not _balanced(text):
                if self.i >= len(self.lines):
                    raise Unreadable("unclosed flow collection")
                text += " " + _uncomment(self.lines[self.i]).strip()
                self.i += 1
            value, end = _flow(text, 0)
            if text[end:].strip():
                raise Unreadable(text)
            return value
        if s[:1] in "'\"" and not (len(s) > 1 and s.endswith(s[0]) and _closed(s)):
            text, blank = s, 0  # a quoted scalar over several lines, folded as YAML does
            while not (len(text) > 1 and text.endswith(text[0]) and _closed(text)):
                if self.i >= len(self.lines):
                    raise Unreadable("unclosed quote")
                line = self.lines[self.i].strip()
                self.i += 1
                if not line:
                    blank += 1
                    continue
                escaped = text[0] == '"' and (len(text) - len(text.rstrip("\\"))) % 2 == 1
                if escaped:
                    text = text[:-1] + "\n" * blank
                else:
                    text = text.rstrip(" ") + ("\\n" * blank if blank and text[0] == '"' else "\n" * blank if blank
                                               else " ")
                text += line
                blank = 0
            return _scalar(text)
        parts = [s]  # a plain scalar may go on over more indented lines
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if not line.strip():
                j = self.i
                while j < len(self.lines) and not self.lines[j].strip():
                    j += 1
                if j < len(self.lines) and len(self.lines[j]) - len(self.lines[j].lstrip(" ")) > indent \
                        and s[:1] not in "'\"":
                    parts.append("\n")
                    self.i = j
                    continue
                break
            if len(line) - len(line.lstrip(" ")) <= indent or line.strip().startswith("#"):
                break
            nxt = _uncomment(line).strip()
            if _split_key(nxt) is not None or nxt.startswith("- "):
                break
            parts.append(nxt)
            self.i += 1
        if len(parts) == 1:
            return _scalar(s)
        return re.sub(r" ?\n ?", "\n", " ".join(parts)).strip()

    def _block_scalar(self, header: str, indent: int) -> str:
        m = re.match(r"^([|>])([-+]?)([1-9]?)([-+]?)\s*$", header)
        if not m:
            raise Unreadable(header)
        style, chomp = m.group(1), m.group(2) or m.group(4)
        lines: list[str] = []
        block = int(m.group(3)) + indent if m.group(3) else None
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if line.strip():
                ind = len(line) - len(line.lstrip(" "))
                if ind <= indent:
                    break
                if block is None:
                    block = ind
                if ind < block:
                    break
                lines.append(line[block:])
            else:
                lines.append("")
            self.i += 1
        while lines and lines[-1] == "" and chomp != "+":
            lines.pop()
        if style == "|":
            text = "\n".join(lines)
        else:
            text, prev_blank = "", True
            for ln in lines:
                if not ln:
                    text += "\n"
                    prev_blank = True
                elif ln[:1] == " ":
                    text += ("\n" if text and not text.endswith("\n") else "") + ln + "\n"
                    prev_blank = True
                else:
                    text += ("" if prev_blank else " ") + ln
                    prev_blank = False
            text = text.rstrip("\n") if chomp != "+" else text
        return text if chomp == "-" else text + "\n" if text else text


def _closed(s: str) -> bool:
    body = s[1:-1]
    if s[0] == "'":
        return "'" not in body.replace("''", "")
    return not re.search(r'(?<!\\)"', body.replace("\\\\", ""))


def _balanced(s: str) -> bool:
    depth, quote = 0, ""
    for i, ch in enumerate(s):
        if quote:
            if ch == quote and not (quote == '"' and s[i - 1] == "\\"):
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
    return depth == 0 and not quote


def _flow(s: str, i: int) -> tuple[Any, int]:
    """A flow collection or scalar starting at s[i]; returns it and the index after it."""
    while i < len(s) and s[i] == " ":
        i += 1
    if s[i] == "[":
        out: list[Any] = []
        i += 1
        while True:
            while i < len(s) and s[i] in " ,":
                i += 1
            if s[i] == "]":
                return out, i + 1
            value, i = _flow(s, i)
            out.append(value)
    if s[i] == "{":
        obj: dict[str, Any] = {}
        i += 1
        while True:
            while i < len(s) and s[i] in " ,":
                i += 1
            if s[i] == "}":
                return obj, i + 1
            key, i = _flow_scalar(s, i, key=True)
            while s[i] == " ":
                i += 1
            if s[i] in ",}":  # a key with no value
                obj[str(key).strip()] = None
                continue
            if s[i] != ":":
                raise Unreadable(s)
            value, i = _flow(s, i + 1)
            obj[str(key).strip()] = value
    return _flow_scalar(s, i)


def _flow_scalar(s: str, i: int, key: bool = False) -> tuple[Any, int]:
    if s[i] in "'\"":
        q, j = s[i], i + 1
        while j < len(s):
            if s[j] == q:
                if q == "'" and s[j + 1:j + 2] == "'":
                    j += 2
                    continue
                if q == '"' and s[j - 1] == "\\":
                    j += 1
                    continue
                break
            j += 1
        return _scalar(s[i:j + 1]), j + 1
    j = i
    while j < len(s) and s[j] not in ",]}" and not (s[j] == ":" and (key or s[j + 1:j + 2] in (" ", ""))):
        j += 1
    return _scalar(s[i:j]), j


# --- references and tables ---------------------------------------------------------------------------------------
def pointer(doc: Any, ref: str) -> Any:
    """What a local `$ref` (`#/components/schemas/Payment`) points at; None for another file's, or a broken one."""
    if not isinstance(ref, str) or not ref.startswith("#/"):
        return None
    node = doc
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            return None
    return node


def resolve(doc: Any, node: Any, depth: int = 0) -> Any:
    """The node with its `$ref` followed, a few times at most."""
    while isinstance(node, dict) and "$ref" in node and depth < 8:
        target = pointer(doc, node["$ref"])
        if target is None:
            return node
        node, depth = target, depth + 1
    return node


def refs(doc: Any, node: Any) -> list[str]:
    """Every local `$ref` the node uses, and those they use in turn, in the order first met."""
    out: list[str] = []

    def walk(n: Any) -> None:
        if isinstance(n, dict):
            ref = n.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/") and ref not in out:
                out.append(ref)
                walk(pointer(doc, ref))
            for k, v in n.items():
                if k != "$ref":
                    walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(node)
    return out


def ref_name(ref: str) -> str:
    return ref.rsplit("/", 1)[-1].replace("~1", "/").replace("~0", "~")


def operation(doc: Any, path: str, method: str) -> dict[str, Any] | None:
    paths = doc.get("paths") if isinstance(doc, dict) else None
    item = paths.get(path) if isinstance(paths, dict) else None
    op = item.get(method) if isinstance(item, dict) else None
    return op if isinstance(op, dict) else None


def parameters(doc: Any, path: str, method: str) -> list[dict[str, Any]]:
    """The method's parameters, the path item's included, each with its `$ref` followed; the method's own win."""
    item = doc["paths"][path]
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for p in (item.get("parameters") or []) + ((item.get(method) or {}).get("parameters") or []):
        p = resolve(doc, p)
        if isinstance(p, dict):
            found[(str(p.get("name", "")), str(p.get("in", "")))] = p
    return list(found.values())


def single(schema: Any) -> Any:
    """`allOf` of one schema, the usual way to give a `$ref` a description of its own: that schema."""
    if isinstance(schema, dict) and isinstance(schema.get("allOf"), list) and len(schema["allOf"]) == 1 \
            and not {"type", "properties", "items", "oneOf", "anyOf"} & set(schema):
        return schema["allOf"][0]
    return schema


def type_of(doc: Any, schema: Any) -> str:
    """A schema's type as a reader names it: `string (date-time)`, `array of Payment`, `Payment`."""
    schema = single(schema)
    if isinstance(schema, dict) and "$ref" in schema:
        target = resolve(doc, schema)
        name = ref_name(schema["$ref"])
        if isinstance(target, dict) and target.get("type") not in (None, "object") and "properties" not in target:
            return f"{type_of(doc, target)} ({name})"
        return name
    if not isinstance(schema, dict):
        return ""
    for combo, word in (("oneOf", "one of"), ("anyOf", "any of")):
        if isinstance(schema.get(combo), list):
            return f"{word} " + ", ".join(type_of(doc, s) or "?" for s in schema[combo])
    if isinstance(schema.get("allOf"), list) and "type" not in schema:
        named = [ref_name(s["$ref"]) for s in schema["allOf"] if isinstance(s, dict) and "$ref" in s]
        return ("object (" + ", ".join(named) + ")") if named else "object"
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = " or ".join(str(k) for k in kind)
    if kind == "array" or (kind is None and "items" in schema):
        return f"array of {type_of(doc, schema.get('items')) or 'any'}"
    if kind is None:
        kind = "object" if "properties" in schema or "additionalProperties" in schema else ""
    fmt = schema.get("format")
    return f"{kind} ({fmt})" if fmt and kind else str(kind or "")


def rules(schema: Any) -> str:
    """The schema's constraints: allowed values, lengths, ranges, pattern, default."""
    if not isinstance(schema, dict):
        return ""
    out = []
    if isinstance(schema.get("enum"), list):
        out.append("one of " + ", ".join(f"`{v}`" for v in schema["enum"]))
    for lo, hi, what in (("minLength", "maxLength", "length"), ("minimum", "maximum", "value"),
                         ("minItems", "maxItems", "items")):
        if lo in schema and hi in schema:
            out.append(f"{what} {schema[lo]}–{schema[hi]}")
        elif lo in schema:
            out.append(f"{what} ≥ {schema[lo]}")
        elif hi in schema:
            out.append(f"{what} ≤ {schema[hi]}")
    if schema.get("pattern"):
        out.append(f"pattern `{schema['pattern']}`")
    if "default" in schema:
        out.append(f"default `{json.dumps(schema['default'], ensure_ascii=False)}`")
    if schema.get("nullable"):
        out.append("nullable")
    return "; ".join(out)


def _merged(doc: Any, schema: Any, seen: tuple[str, ...]) -> tuple[dict[str, Any], list[str], tuple[str, ...]]:
    """An object schema's properties and required names, its `$ref` and `allOf` parts merged."""
    if isinstance(schema, dict) and "$ref" in schema:
        ref = schema["$ref"]
        if ref in seen:
            return {}, [], seen
        seen = seen + (ref,)
        schema = resolve(doc, schema)
    if not isinstance(schema, dict):
        return {}, [], seen
    props = dict(schema.get("properties") or {}) if isinstance(schema.get("properties"), dict) else {}
    required = [r for r in (schema.get("required") or []) if isinstance(r, str)]
    for part in schema.get("allOf") or []:
        p, r, seen = _merged(doc, part, seen)
        props.update(p)
        required += r
    return props, required, seen


def fields(doc: Any, schema: Any, prefix: str = "", seen: tuple[str, ...] = (), depth: int = 0) -> list[list[str]]:
    """A body's fields, one row each as [field, type, required, rules, description], nested fields as `a.b` and an
    array's items as `a[]`. A schema met again inside itself is named, not opened again."""
    rows: list[list[str]] = []
    if depth > 8:
        return rows
    target = resolve(doc, schema) if isinstance(schema, dict) else schema
    if isinstance(schema, dict) and "$ref" in schema and schema["$ref"] in seen:
        return rows
    here = seen + ((schema["$ref"],) if isinstance(schema, dict) and "$ref" in schema else ())
    if isinstance(target, dict) and (target.get("type") == "array" or "items" in target) and not prefix:
        return fields(doc, target.get("items"), "[]", here, depth + 1)
    props, required, here = _merged(doc, schema, seen)
    for name, prop in props.items():
        field_name = f"{prefix}.{name}" if prefix and prefix != "[]" else f"[].{name}" if prefix == "[]" else name
        sub = resolve(doc, single(prop))
        desc = (prop.get("description") if isinstance(prop, dict) and prop.get("description") else
                sub.get("description") if isinstance(sub, dict) else "") or ""
        rows.append([field_name, type_of(doc, prop), "Y" if name in required else "", rules(sub), str(desc)])
        recursive = isinstance(prop, dict) and prop.get("$ref") in here
        if recursive:
            rows[-1][1] += " (recursive)"
            continue
        if isinstance(sub, dict) and (sub.get("type") == "array" or "items" in sub):
            item = sub.get("items")
            if isinstance(item, dict) and item.get("$ref") in here:
                continue
            rows += fields(doc, item, f"{field_name}[]", here + ((prop["$ref"],) if "$ref" in prop else ()), depth + 1) \
                if _has_props(doc, item) else []
        elif _has_props(doc, prop):
            rows += fields(doc, prop, field_name, here, depth + 1)
    return rows


def _has_props(doc: Any, schema: Any) -> bool:
    props, _, _ = _merged(doc, schema, ())
    return bool(props)


def written(text: str, name: str, ref: str) -> str | None:
    """A component as the spec writes it (`#/components/schemas/Payment` → its block, comments kept): YAML sliced by
    indentation, JSON shown from the parsed file. None when it isn't there."""
    if not ref.startswith("#/"):
        return None
    keys = [k.replace("~1", "/").replace("~0", "~") for k in ref[2:].split("/")]
    if language_of(name) == "json":
        try:
            node = pointer(json.loads(text), ref)
        except (json.JSONDecodeError, ValueError):
            return None
        return None if node is None else json.dumps({keys[-1]: node}, indent=2, ensure_ascii=False)
    lines = text.replace("\r\n", "\n").split("\n")
    lo, hi, indent = 0, len(lines), 0
    at = -1
    for depth, key in enumerate(keys):
        at = -1
        i = lo
        while i < hi:
            line = lines[i]
            if _significant(line) and _indent(line) == indent:
                kv = _split_key(_uncomment(line).strip())
                if kv is not None and kv[0] == key:
                    at = i
                    break
            i += 1
        if at < 0:
            return None
        lo, hi = at + 1, _block(lines, at, indent)
        if depth < len(keys) - 1:
            nxt = next((j for j in range(lo, hi) if _significant(lines[j])), None)
            if nxt is None:
                return None
            indent = _indent(lines[nxt])
    return _dedent(lines[at:hi], indent)
