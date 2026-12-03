"""The paths and methods of an OpenAPI spec, each with its own text, for the Technical Record's API pages.

Standard library only, so YAML isn't parsed: a block-style YAML spec is sliced by indentation, which keeps each
path's and method's text exactly as written. JSON is parsed. A spec whose paths can't be read this way (flow-style
YAML, or not OpenAPI at all) has no paths: it gets a service page with the whole file, and no path pages."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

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
