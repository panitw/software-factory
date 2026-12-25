"""escalations.md: one round per Escalation, written in plain terms for whoever reads it first, with the DEV's
answer appended when the Intent leaves 'escalated' (v2.3).

A round the AI chooses (a Technical Review question, a Triage escalation) is written by design or build before
the helper takes the Intent to 'escalated'; the helper checks it. A round a cap forces (review-cap, repair-cap) is
written by the helper itself."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

FILE = "escalations.md"
# The type in a round's heading: what made the factory stop.
KINDS = ("question", "review-cap", "intent-gap", "bad-plan", "repair-cap")
STAGES = {"solution-proposed": "design", "building": "build"}
LEGACY = "(escalated before v2.3)"
ROUND_RE = re.compile(r"^## Round\b(.*)$", re.M)
ANSWER_RE = re.compile(r"^\*\*Answer\*\*", re.M)


@dataclass
class Round:
    n: int
    heading: str  # the heading text after '## Round'
    body: str

    @property
    def kind(self) -> str:
        return self.heading.split("·")[-1].replace(LEGACY, "").strip()

    @property
    def answered(self) -> bool:
        return bool(ANSWER_RE.search(self.body))

    def section(self, title: str) -> str | None:
        """The text under '### <title>', or None when the round has no such section."""
        m = re.search(rf"^###\s+{re.escape(title)}\s*$(.*?)(?=^###?\s|\Z)", self.body, re.M | re.S)
        return m.group(1).strip() if m else None

    def roles(self) -> list[str]:
        return re.findall(r"^###\s+For\s+(\S.*?)\s*$", self.body, re.M)


def rounds(path: Path) -> list[Round]:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n") if path.exists() else ""
    marks = list(ROUND_RE.finditer(text))
    return [Round(i + 1, m.group(1).strip(), text[m.end():marks[i + 1].start() if i + 1 < len(marks) else len(text)])
            for i, m in enumerate(marks)]


def open_round(path: Path) -> Round | None:
    """The last round, if it has no answer yet."""
    found = rounds(path)
    return found[-1] if found and not found[-1].answered else None


OPTION_RE = re.compile(r"\(([a-h])\)\s")


def crowded_options(text: str) -> list[str]:
    """Lines that run two or more options together, such as '(a) … (b) …' in one paragraph (v2.4): each option,
    and the proposal, goes on its own list item, as writing-for-people.md says. A warning, not a refusal."""
    return [line.strip() for line in text.splitlines() if len(set(OPTION_RE.findall(line))) >= 2]


def crowded_warning(where: str, text: str) -> str:
    lines = crowded_options(text)
    if not lines:
        return ""
    first = lines[0] if len(lines[0]) <= 70 else lines[0][:70] + "…"
    return (f"{where}: {len(lines)} line{'s' if len(lines) != 1 else ''} run options together, such as \"{first}\": "
            "put each option, and the proposal, on its own list item (references/writing-for-people.md)")


def round_problems(path: Path, kind: str, decided: bool = False) -> list[str]:
    """What keeps an AI-chosen escalation of `kind` from going ahead: its round, unanswered and last, must say
    what happened in plain terms and what each role is asked. `decided` (v2.25): the DEV's reject already says what
    to change, so the round says what was decided and asks nobody."""
    current = open_round(path)
    if current is None:
        n = len(rounds(path)) + 1
        return [f"write round {n} of {FILE} first ('## Round {n} · <date> · <stage> · {kind}'): what happened in plain "
                f"terms under '### What happened', then " + ("'### What was decided'" if decided else
                                                         "a '### For <role>' section per role asked")]
    where = f"round {current.n} of {FILE}"
    problems = []
    if current.kind != kind:
        problems.append(f"{where} is headed for '{current.kind}', but this escalation is '{kind}'" if current.kind in KINDS
                        else f"{where}: end its heading with ' · {kind}'")
    if not current.section("What happened"):
        problems.append(f"{where} needs '### What happened': the situation in plain terms, for a reader who starts here")
    if decided:
        if not current.section("What was decided"):
            problems.append(f"{where} needs '### What was decided': the reject's words, what changes, and what stays")
        if current.roles():
            problems.append(f"{where} asks {', '.join(current.roles())} a question, so the reject doesn't decide it: "
                            "escalate without --decided")
    elif not current.roles():
        problems.append(f"{where} needs a '### For <role>' section: the question for each role, with options")
    return problems


DRAFT = ("<!-- The helper's draft (v2.5): rewrite '### What happened' and '### For DEV' for people, in the workspace's "
         "language, keep '### Technical detail (for DEV)', then delete this line. -->")
ASK_LIMIT = 120  # characters: --ask is the one-line summary status shows


def append_round(path: Path, iid: str, title: str, date: str, stage: str, kind: str, what: str, ask: str,
                 detail: str = "", draft: bool = False) -> int:
    """Write a round the helper owns (a cap, or one for an Intent escalated before v2.3); its number is returned. A
    cap's round is a draft, marked so, which the stage rewrites for people."""
    n = len(rounds(path)) + 1
    text = path.read_text(encoding="utf-8") if path.exists() else f"# Escalations: {iid} {title}\n"
    parts = [f"## Round {n} · {date} · {stage} · {kind}", *([DRAFT] if draft else []), "### What happened",
             what.strip(), "### For DEV", ask.strip()]
    if detail.strip():
        parts += ["### Technical detail (for DEV)", detail.strip()]
    path.write_text(text.rstrip("\n") + "\n\n" + "\n\n".join(parts) + "\n", encoding="utf-8")
    return n


def draft_round(path: Path) -> Round | None:
    """The open round, while it is still the helper's draft."""
    current = open_round(path)
    return current if current is not None and DRAFT in current.body else None


def append_answer(path: Path, who: str, date: str, note: str) -> None:
    text = path.read_text(encoding="utf-8")
    path.write_text(text.rstrip("\n") + f"\n\n**Answer** ({who}, {date}): {note.strip()}\n", encoding="utf-8")


def must_change(tech_review: Path) -> str:
    """The last Technical Review round's 'Must change before it can pass' list."""
    text = tech_review.read_text(encoding="utf-8").replace("\r\n", "\n") if tech_review.exists() else ""
    last = text.split("\n## Round")[-1]
    m = re.search(r"^\*\*Must change before it can pass:\*\*(.*?)(?=^\*\*|^#|\Z)", last, re.M | re.S)
    return m.group(1).strip() if m else ""
