"""Markdown to the HTML the Atlassian MCP takes for a Confluence page (its ADF-backed HTML, not storage XML).

A Technical Record page is written once, as Markdown; the local target writes it as it is, and Confluence gets this
rendering. The subset covers what the factory writes and what design files hold: headings, paragraphs, bullet and
numbered lists, fenced code, tables, rules, block quotes, and inline code, bold, italic and links. Two additions:

- `> [!INFO]`, `> [!NOTE]`, `> [!WARNING]`, `> [!SUCCESS]`, `> [!ERROR]` quotes become panels;
- `:::expand Title` … `:::` becomes an expand (a collapsed block).

Raw HTML in the Markdown is escaped, never passed through. A ```mermaid block and a link are handed to callbacks,
so the caller decides how a diagram is drawn and where a link to another page goes."""
from __future__ import annotations

import html
import re
from typing import Callable

PANELS = {"info": "info", "note": "note", "tip": "info", "important": "note", "warning": "warning",
          "caution": "warning", "success": "success", "error": "error"}
_FENCE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})\s*([\w+-]*)\s*$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_LIST_RE = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
_HR_RE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$")

Diagram = Callable[[str], str]  # Mermaid source → HTML
Link = Callable[[str, str], str]  # (href, label HTML) → HTML


def _default_link(href: str, label: str) -> str:
    return f'<a href="{html.escape(href, quote=True)}">{label}</a>'


class Renderer:
    def __init__(self, diagram: Diagram | None = None, link: Link | None = None):
        self.diagram = diagram or (lambda src: f'<pre><code class="language-mermaid">{html.escape(src)}</code></pre>')
        self.link = link or _default_link

    # --- inline -----------------------------------------------------------
    def inline(self, text: str) -> str:
        out: list[str] = []
        i = 0
        while i < len(text):
            ch = text[i]
            if ch == "\\" and i + 1 < len(text) and text[i + 1] in "\\`*_[]()#|!-.+<>":
                out.append(html.escape(text[i + 1]))
                i += 2
                continue
            if ch == "`":
                ticks = len(text[i:]) - len(text[i:].lstrip("`"))
                close = text.find("`" * ticks, i + ticks)
                if close != -1:
                    out.append(f"<code>{html.escape(text[i + ticks:close].strip())}</code>")
                    i = close + ticks
                    continue
            if text.startswith("**", i) or text.startswith("__", i):
                mark = text[i:i + 2]
                close = text.find(mark, i + 2)
                if close > i + 2:
                    out.append(f"<strong>{self.inline(text[i + 2:close])}</strong>")
                    i = close + 2
                    continue
            if ch in "*_" and i + 1 < len(text) and not text[i + 1].isspace():
                close = text.find(ch, i + 1)
                boundary = ch == "*" or ((i == 0 or not text[i - 1].isalnum())
                                         and (close + 1 >= len(text) or not text[close + 1].isalnum()))
                if close > i + 1 and not text[close - 1].isspace() and boundary:
                    out.append(f"<em>{self.inline(text[i + 1:close])}</em>")
                    i = close + 1
                    continue
            if ch == "[":
                m = re.match(r"\[((?:[^\[\]]|\[[^\]]*\])*)\]\(([^()\s]*(?:\([^()]*\))?[^()\s]*)\)", text[i:])
                if m:
                    out.append(self.link(m.group(2), self.inline(m.group(1))))
                    i += m.end()
                    continue
            out.append(html.escape(ch))
            i += 1
        return "".join(out)

    # --- blocks -----------------------------------------------------------
    def render(self, markdown: str) -> str:
        return "".join(self._blocks(markdown.replace("\r\n", "\n").split("\n")))

    def _blocks(self, lines: list[str]) -> list[str]:
        out: list[str] = []
        i = 0
        para: list[str] = []

        def flush() -> None:
            if para:
                out.append(f"<p>{self.inline(' '.join(s.strip() for s in para))}</p>")
                para.clear()

        while i < len(lines):
            line = lines[i]
            fence = _FENCE_RE.match(line)
            if fence:
                flush()
                marker, lang = fence.group(2), fence.group(3)
                body: list[str] = []
                i += 1
                while i < len(lines) and not lines[i].strip().startswith(marker):
                    body.append(lines[i])
                    i += 1
                i += 1
                src = "\n".join(body)
                if lang == "mermaid":
                    out.append(self.diagram(src))
                else:
                    cls = f' class="language-{html.escape(lang, quote=True)}"' if lang else ""
                    out.append(f"<pre><code{cls}>{html.escape(src)}</code></pre>")
                continue
            if line.startswith(":::expand"):
                flush()
                title = line[len(":::expand"):].strip() or "Details"
                body, i = self._until(lines, i + 1, lambda s: s.strip() == ":::")
                out.append(f"<details><summary>{self.inline(title)}</summary>{''.join(self._blocks(body)) or '<p></p>'}</details>")
                continue
            if not line.strip():
                flush()
                i += 1
                continue
            heading = _HEADING_RE.match(line)
            if heading:
                flush()
                level = len(heading.group(1))
                out.append(f"<h{level}>{self.inline(heading.group(2))}</h{level}>")
                i += 1
                continue
            if _HR_RE.match(line) and not para:
                out.append("<hr>")
                i += 1
                continue
            if line.lstrip().startswith(">"):
                flush()
                body, i = self._until(lines, i, lambda s: not s.lstrip().startswith(">"))
                body = [re.sub(r"^\s*>\s?", "", b) for b in body]
                alert = re.match(r"^\[!(\w+)\]\s*(.*)$", body[0].strip()) if body else None
                if alert and alert.group(1).lower() in PANELS:
                    rest = ([alert.group(2)] if alert.group(2) else []) + body[1:]
                    inner = "".join(self._blocks(rest)) or "<p></p>"
                    out.append(f'<div data-type="panel-{PANELS[alert.group(1).lower()]}">{inner}</div>')
                else:
                    out.append(f"<blockquote>{''.join(self._blocks(body)) or '<p></p>'}</blockquote>")
                continue
            if "|" in line and i + 1 < len(lines) and _TABLE_SEP_RE.match(lines[i + 1]) and lines[i + 1].count("-"):
                flush()
                header = _cells(line)
                rows = []
                i += 2
                while i < len(lines) and "|" in lines[i] and lines[i].strip():
                    rows.append(_cells(lines[i]))
                    i += 1
                head = "".join(f"<th>{self._cell(c)}</th>" for c in header)
                body_rows = "".join("<tr>" + "".join(f"<td>{self._cell(r[n] if n < len(r) else '')}</td>"
                                                     for n in range(len(header))) + "</tr>" for r in rows)
                out.append(f"<table><thead><tr>{head}</tr></thead><tbody>{body_rows}</tbody></table>")
                continue
            if _LIST_RE.match(line) and (not para or _interrupts(line)):
                flush()
                html_list, i = self._list(lines, i)
                out.append(html_list)
                continue
            para.append(line)
            i += 1
        flush()
        return out

    def _cell(self, text: str) -> str:
        return f"<p>{self.inline(text)}</p>" if text.strip() else "<p></p>"

    @staticmethod
    def _until(lines: list[str], i: int, stop: Callable[[str], bool]) -> tuple[list[str], int]:
        body = []
        while i < len(lines) and not stop(lines[i]):
            body.append(lines[i])
            i += 1
        if i < len(lines) and lines[i].strip() == ":::":
            i += 1
        return body, i

    def _list(self, lines: list[str], i: int) -> tuple[str, int]:
        first = _LIST_RE.match(lines[i])
        assert first
        base = len(first.group(1))
        ordered = first.group(2)[0].isdigit()
        tag = "ol" if ordered else "ul"
        start = f' start="{int(first.group(2)[:-1])}"' if ordered else ""
        items: list[str] = []
        while i < len(lines):
            m = _LIST_RE.match(lines[i])
            if not m or len(m.group(1)) != base or m.group(2)[0].isdigit() != ordered:
                break
            content = [m.group(3)]
            i += 1
            while i < len(lines):  # the item's continuation and nested blocks: indented past the marker
                nxt = lines[i]
                if not nxt.strip():
                    if i + 1 < len(lines) and lines[i + 1].strip() and _indent(lines[i + 1]) > base:
                        content.append("")
                        i += 1
                        continue
                    break
                if _indent(nxt) <= base:
                    break
                content.append(nxt[base + 2:] if nxt[:base + 2].strip() == "" else nxt.strip())
                i += 1
            items.append(self._item(content))
        return f"<{tag}{start}>{''.join(items)}</{tag}>", i

    def _item(self, content: list[str]) -> str:
        text = content[0]
        rest = content[1:]
        lead: list[str] = [text]
        while rest and rest[0].strip() and not (_LIST_RE.match(rest[0]) or _FENCE_RE.match(rest[0])):
            lead.append(rest.pop(0))
        inner = f"<p>{self.inline(' '.join(s.strip() for s in lead))}</p>" + "".join(self._blocks(rest))
        return f"<li>{inner}</li>"


def _interrupts(line: str) -> bool:
    """Whether a list item ends the paragraph above it, as in GFM: a bullet, or a numbered item that starts at 1, with
    text after its marker and at most three spaces before it. So `**Rejected.**` on one line and `- one` on the next
    is a paragraph and a list, while a wrapped line that happens to start with `12. ` stays in its paragraph."""
    m = _LIST_RE.match(line)
    return bool(m and len(m.group(1)) <= 3 and m.group(3).strip()
                and (not m.group(2)[0].isdigit() or m.group(2)[:-1] == "1"))


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", s)]


def render(markdown: str, diagram: Diagram | None = None, link: Link | None = None) -> str:
    return Renderer(diagram, link).render(markdown)
