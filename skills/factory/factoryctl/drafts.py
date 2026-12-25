"""The Review Pack and the Delivery Record, drafted from the trail (v2.30, ADR-0034): the helper writes everything the
trail already says, and marks what needs someone's judgement with `<!-- fill: … -->`. Neither file is accepted while a
marker is left. The layout is that of templates/review.md and templates/delivery.md."""
from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Any

from . import e2e, gitutil, proof, publish, review, supersede, techrecord
from .backfill import earlier_fix_text, is_backfill
from .trail import (CRITERION_RE, ESCALATING_ROUTES, HISTORY_COLUMNS, HISTORY_RE, WORKSPACE, Trail, _parse_matrix,
                    _section, cycle, history_reopens, latest_reopen, section_table, without_history)
from .util import FactoryError, local_date, path_matches, read_json, today, write_text

FILES = {"review": "review.md", "delivery": "delivery.md"}
FILL_RE = re.compile(r"<!-- fill: (.*?) -->", re.S)
NEW_TEST = {  # how a new test's first line looks, by file type; any other type is left for the agent to look through
    (".py",): r"^\s*(?:async\s+)?def\s+(test\w*)",
    (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"): r"^\s*(?:it|test)(?:\.(?:only|skip|each\(.*?\)))?\(\s*(['\"`])(.+?)\1",
    (".go",): r"^func\s+(Test\w+)\(",
    (".java", ".kt", ".cs"): r"^\s*(?:(?:public|internal|private|protected|async|static|final)\s+)*(?:void|Task|fun)\s+(\w+|`[^`]+`)\s*\(",
}
# What a test folder holds beside its tests: fixtures, snapshots and settings
NOT_TESTS = (".json", ".jsonl", ".yaml", ".yml", ".toml", ".xml", ".csv", ".txt", ".md", ".html", ".sql", ".snap", ".lock",
             ".ini", ".cfg", ".env", ".properties", ".gitignore", ".gitkeep", ".png", ".jpg", ".pdf")

TEXT = {"en": {
    "audience": "Each section below is for one audience. Send each role its section; the whole pack is also the PR description.",
    "first": "None: this is the first review.",
    "none": "None",
    "failed": "**A Proof failed.** Reject, or accept and say why.",
    "failed_row": "{ac}: expected \"{then}\". What the App did instead: {note}",
    "files": "The DEV has the files{jira}. They were made with test data on the DEV's machine, from the code Quality Gate round {n} passed.",
    "jira": ", and can attach them to {issue}",
    "agent": "One marked \"captured by the agent, not a test\" shows the App once; no test repeats it.",
    "no_files": "There are no pictures or recordings to look at. What shows each criterion holds is its tests, which Quality Gate round {n} passed: see For QA.",
    "flaky": "{rows} failed on the first recording and passed on the second.",
    "behaviour": "What earlier delivered Stories promised that this one replaces, as you asked for it:",
    "was": "{old}: Given {given}, when {when}: was \"{was}\", now {ec} \"{now}\"",
    "deferred": "Work the review found worth doing outside this Intent, as candidate Stories for you to decide on. The factory creates no tickets.",
    "tests": "Unit tests are in the App repos. API and UI tests are in the workspace's End-to-End Suite (`tests/api/`, `tests/ui/`).",
    "links": "Each link opens the test on its Base Branch, where it lands once the PRs merge.",
    "no_links": "Each test is named by its repo and file, to open on the branch.",
    "round": "The passing gate round `gates/round-{n:02d}.json` ran every repo's test command and the suite: it records commands and exit codes, not individual tests.",
    "covers": "Each row under Covers is an earlier Story's row that this backfill now also tests.",
    "origin": "Origin of each row (source, answer, assumed, design, or code in a Test Backfill): see intent.md's Edge-Case Matrix; the assumed ones are below.",
    "confirm_old": "Confirm that each earlier outcome no longer holds, or reject with the one you expect.",
    "confirm": "confirm, or reject with the outcome you expect",
    "no_diagrams": "None: no diagram trigger fires.",
    "coverage": "Which tests cover each Edge-Case Matrix row: unit tests in the App repos, and API and UI tests in the workspace's End-to-End Suite.",
    "proof": "What showed each acceptance criterion at Output Review. Files marked \"attached\" are on this Jira issue; the DEV has the others.",
    "e2e_run": "`factoryctl e2e run {id}` runs the End-to-End Suite against the Apps as the branches have them, with the settings in factory.toml [e2e].",
    "history": "Written again for this delivery",
}, "th": {
    "audience": "แต่ละส่วนด้านล่างเขียนให้ผู้อ่านคนละกลุ่ม ส่งส่วนของแต่ละ role ให้คนนั้นได้เลย ทั้งไฟล์นี้ใช้เป็นคำอธิบายของ PR ด้วย",
    "first": "ไม่มี: เป็นการ review ครั้งแรก",
    "none": "ไม่มี",
    "failed": "**มี Proof ที่ไม่ผ่าน** ให้ reject หรือ accept พร้อมบอกเหตุผล",
    "failed_row": "{ac}: ควรได้ \"{then}\" แต่ App ทำแบบนี้แทน: {note}",
    "files": "ไฟล์อยู่ที่ DEV{jira} ทำด้วยข้อมูลทดสอบบนเครื่องของ DEV จากโค้ดที่ผ่าน Quality Gate รอบที่ {n}",
    "jira": " และแนบเข้า {issue} ได้",
    "agent": "แถวที่เขียนว่า \"captured by the agent, not a test\" แสดงการทำงานของ App ครั้งเดียว ไม่มี test ที่ทำซ้ำ",
    "no_files": "ไม่มีรูปหรือวิดีโอให้ดู สิ่งที่แสดงว่าแต่ละข้อเป็นจริงคือ test ซึ่งผ่าน Quality Gate รอบที่ {n}: ดูที่ For QA",
    "flaky": "{rows} ไม่ผ่านในการบันทึกครั้งแรก และผ่านในครั้งที่สอง",
    "behaviour": "สิ่งที่ Story ก่อนหน้าเคยกำหนดไว้ และงานนี้เปลี่ยนตามที่ขอ:",
    "was": "{old}: Given {given}, when {when}: เดิม \"{was}\" ตอนนี้ {ec} \"{now}\"",
    "deferred": "งานที่ review พบว่าควรทำแต่อยู่นอก Intent นี้ เสนอเป็น Story ให้ PO ตัดสินใจ factory ไม่สร้าง ticket ให้",
    "tests": "Unit test อยู่ใน App repo ส่วน API และ UI test อยู่ใน End-to-End Suite ของ workspace (`tests/api/`, `tests/ui/`)",
    "links": "แต่ละลิงก์เปิด test บน Base Branch ซึ่งจะมีไฟล์นั้นเมื่อ PR merge แล้ว",
    "no_links": "แต่ละ test ระบุด้วยชื่อ repo และไฟล์ เปิดดูได้บน branch",
    "round": "รอบที่ผ่าน `gates/round-{n:02d}.json` รันคำสั่ง test ของทุก repo และ suite โดยบันทึกคำสั่งและ exit code ไม่ได้บันทึกแยกราย test",
    "covers": "แต่ละแถวใน Covers คือแถวของ Story ก่อนหน้าที่ backfill นี้ทดสอบเพิ่มให้ด้วย",
    "origin": "ที่มาของแต่ละแถว (source, answer, assumed, design หรือ code สำหรับ Test Backfill) ดูที่ Edge-Case Matrix ใน intent.md แถวที่ assumed อยู่ด้านล่าง",
    "confirm_old": "ยืนยันว่าผลลัพธ์เดิมแต่ละข้อไม่ใช้แล้ว หรือ reject พร้อมบอกผลลัพธ์ที่ต้องการ",
    "confirm": "ยืนยัน หรือ reject พร้อมบอกผลลัพธ์ที่ต้องการ",
    "no_diagrams": "ไม่มี: ไม่เข้าเงื่อนไขที่ต้องมี diagram",
    "coverage": "test ที่ครอบคลุมแต่ละแถวของ Edge-Case Matrix: unit test ใน App repo และ API กับ UI test ใน End-to-End Suite ของ workspace",
    "proof": "สิ่งที่แสดง acceptance criteria แต่ละข้อตอน Output Review ไฟล์ที่เขียนว่า \"attached\" อยู่ใน Jira issue นี้ ไฟล์อื่นอยู่ที่ DEV",
    "e2e_run": "`factoryctl e2e run {id}` รัน End-to-End Suite กับ App ตามโค้ดใน branch ด้วยค่าใน factory.toml [e2e]",
    "history": "เขียนใหม่สำหรับการส่งมอบรอบนี้",
}}


def fill(what: str) -> str:
    return f"<!-- fill: {what} -->"


def left_to_fill(path: Path) -> list[str]:
    return FILL_RE.findall(path.read_text(encoding="utf-8")) if path.is_file() else []


def fill_problems(t: Trail, name: str) -> list[str]:
    return [f"{name} still has a part to fill in: {what}" for what in left_to_fill(t.file(name))]


def write(t: Trail, kind: str, again: bool = False) -> dict[str, Any]:
    """Draft review.md (in 'gate-passed') or delivery.md (in 'merged'). A finished file of this same delivery is kept
    unless `again`; an older one is replaced, with its Change history."""
    state = t.load()
    needed = {"review": "gate-passed", "delivery": "merged"}[kind]
    if state["state"] != needed:
        raise FactoryError(f"{t.id}: {FILES[kind]} is drafted in '{needed}' (state is '{state['state']}')")
    path = t.file(FILES[kind])
    old = path.read_text(encoding="utf-8").replace("\r\n", "\n") if path.is_file() else ""
    mark = f"<!-- factoryctl draft: {kind}, delivery {cycle(state)}, gate round {state.get('gate_runs', 0)} -->"
    if mark in old and not again:
        raise FactoryError(f"{t.id}: {FILES[kind]} is already drafted for this gate round"
                           + (", with parts left to fill in" if FILL_RE.search(old) else "")
                           + "; go on with it, or give --again to replace it and lose what was written in it")
    text = (_Review if kind == "review" else _Delivery)(t, state).render()
    text = f"{text.rstrip()}\n\n{_history(state, old, _texts(t)['history'])}\n{mark}\n"
    write_text(path, re.sub(r"\n{3,}", "\n\n", text))
    return {"file": path.relative_to(t.cfg.root).as_posix(), "fill": left_to_fill(path)}


def _texts(t: Trail) -> dict[str, str]:
    return TEXT.get(t.cfg.get("workspace", "language").split("-")[0].lower(), TEXT["en"])


def _history(state: dict[str, Any], old: str, changed: str) -> str:
    """The file's Change history as it was, with a row for the latest Reopen."""
    rows = [line for body in HISTORY_RE.findall(old) for line in body.splitlines()
            if re.match(r"\|\s*(?:reopen\s*)?\d+\s*\|", line, re.I)]
    reopen = latest_reopen(state)
    if reopen and str(reopen["n"]) not in history_reopens(old):
        rows.append(f"| {reopen['n']} | {local_date(reopen['at'])} | {_cell(reopen['reported_by'])} | "
                    f"{_cell(reopen['reason'])} | {changed} |")
    names = [c.strip() for c in HISTORY_COLUMNS.strip("| ").split("|")]
    return "\n".join(["## Change history", "", "| " + " | ".join(names) + " |", "|" + "---|" * len(names), *rows])


def _cell(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("|", "\\|")).strip()


def criteria(t: Trail) -> dict[str, str]:
    """AC-n -> its text as intent.md has it, on one line."""
    out: dict[str, str] = {}
    current = ""
    for line in (_body(t, "intent.md", "Acceptance criteria")).splitlines():
        m = CRITERION_RE.match(line)
        if m:
            current = f"AC-{m.group(1)}"
            out[current] = re.sub(r"^\W*AC-\d+\W*?(?=[\s:.])[\s:.]*", "", line.replace("**", "", 2)).strip()
        elif current and line.strip() and line[:1].isspace():
            out[current] += " " + line.strip()
        elif line.strip():
            current = ""
    return out


def _body(t: Trail, name: str, heading: str) -> str:
    path = t.file(name)
    text = without_history(path.read_text(encoding="utf-8")) if path.is_file() else ""
    return re.sub(r"<!--.*?-->", "", _section(text, heading) or "", flags=re.S).strip()


class _Draft:
    def __init__(self, t: Trail, state: dict[str, Any]):
        self.t, self.state, self.cfg = t, state, t.cfg
        self.text = _texts(t)
        self.backfill = is_backfill(state)
        self.rows = _parse_matrix(t)[0]
        self.acs = criteria(t)
        self.findings = [f for f in t.findings() if f.get("cycle", 0) == cycle(state)]
        self.proof = proof.report(t) if t.file(proof.FILE).is_file() else None
        self.coverage = e2e.report(t)
        self.round = state.get("gate_runs", 0)
        self.suite = any(self.cfg.data["e2e"][level] for level in ("api", "ui"))

    def failed_rounds(self) -> int:
        before = max([d.get("last_gate_round", 0) for d in self.state.get("deliveries", [])], default=0)
        rounds = [p for p in self.t.file("gates").glob("round-*.json") if int(p.stem.split("-")[1]) > before]
        return sum(1 for p in rounds if not read_json(p, {}).get("passed"))

    def advisory(self) -> list[dict[str, Any]]:
        return [f for f in self.findings if f["severity"] == "advisory" and f.get("verdict") != "false"
                and f.get("route") != "defer" and f["source"] != "gate"]

    def reopen_line(self) -> str:
        links = [f"{d['cycle']}: " + ", ".join(i["pr"] for i in d["repos"].values() if i.get("pr"))
                 + (f" ({local_date(d['published_at'])})" if d.get("published_at") else "")
                 for d in self.state.get("deliveries", [])]
        return "; ".join(links) or "—"

    def tasks(self) -> list[dict[str, Any]]:
        return [x for x in self.t.plan().get("tasks", []) if isinstance(x, dict)]

    def commits(self, repo: str, task: str) -> list[str]:
        """The short ids of the commits build made for a Development Task: `<ID>: <title> [DT-n]`."""
        info = self.state["repos"].get(repo)
        if repo == WORKSPACE:
            root, ref, base = self.cfg.root, "HEAD", e2e.base_sha(self.cfg)
            if base == gitutil.head(root):  # already merged, as a Test Backfill's tests are
                base = ""
        elif info:
            root, base = self.cfg.repo_path(repo), info["base_sha"]
            ref = info["branch"] if gitutil.branch_exists(root, info["branch"]) else ""
            if not ref:  # deleted after the merge
                try:
                    ref = gitutil.resolve_commit(root, info["base_branch"])
                except FactoryError:
                    return []
        else:
            return []
        log = gitutil.git(root, "log", "--reverse", "--format=%h %s", f"{base}..{ref}" if base else ref, check=False)
        found = [line.split(" ", 1) for line in log.splitlines()]
        return [sha for sha, subject in found if subject.startswith(f"{self.t.id}:") and f"[{task}]" in subject]


class _Review(_Draft):
    def __init__(self, t: Trail, state: dict[str, Any]):
        super().__init__(t, state)
        problems = proof.problems(t, state)
        if problems:
            raise FactoryError(f"{t.id}: make the Proof before the Review Pack:\n  - " + "\n  - ".join(problems))
        if self.coverage["uncovered"]:
            raise FactoryError(f"{t.id}: no test covers {', '.join(self.coverage['uncovered'])}, so the gate can't have "
                               "passed on this coverage.json: tell the DEV")
        self.earlier = supersede.earlier_tests(t, supersede.changes_of(t))

    def render(self) -> str:
        s, text = self.state, self.text
        srid, sr = techrecord.service_request_id(self.t)
        request = f"{srid} {sr['sr_title']}".strip() if sr["sr"] else f"none found: {srid} stands in for one"
        branches = sorted({i["branch"] for i in s["repos"].values()} or {s.get("workspace_branch", "")})
        out = [f"# Review Pack: {s['id']} {s['title']}",
               f"Source Issue: {s['source']} · Service Request: {request} · Branch: "
               + ", ".join(f"`{b}`" for b in branches) + f" · Prepared: {today()}", text["audience"]]
        if self.proof["failed"]:
            out += [text["failed"], "\n".join(self._failed(ac) for ac in self.proof["failed"])]
        out += ["## Changes since the last review", self._since()]
        out += ["## For PO", "### Acceptance criteria", self._criteria(), "### Proof", self._proof()]
        replaced = self._replaced()
        if replaced:
            out += ["### Behaviour this changes", text["behaviour"], "\n".join("- " + text["was"].format(**r) for r in replaced)]
        out += ["### Deferred Work", *self._deferred()]
        out += ["## For QA", "### Edge-Case Matrix and its tests", self.coverage["markdown"], self._about_tests(), text["origin"]]
        if replaced:
            out += ["### Rows this replaces", "\n".join(
                ["| Earlier row | Its case | Its outcome | Replaced by | New outcome | Earlier tests |", "|---|---|---|---|---|---|"]
                + [f"| {r['old']} | {_cell('Given ' + r['given'] + ', when ' + r['when'])} | {_cell(r['was'])} | {r['ec']} | "
                   f"{_cell(r['now'])} | {self._tests_of(r['old'])} |" for r in replaced]), text["confirm_old"]]
        out += ["### Tests outside the matrix", self._outside(), "### Assumed rows to confirm", self._assumed(),
                "### Other assumptions", self._assumptions(), "## For DEV / BA"]
        if s.get("reopens"):
            out += ["### Reopen", self._reopen()]
        out += ["### Approved diagrams", *self._diagrams(), "### Boundaries",
                _body(self.t, "solution.md", "Boundaries") or text["none"], "### Review summary", self._summary(),
                review.reports_table(s)]
        settled = self._settled()
        if settled:
            out += ["### Settled by an answer", settled]
        out += ["### Advisory Findings", "\n".join(f"- {f['id']} {f['source']}: {_cell(f['text'])}" for f in self.advisory())
                or text["none"], "### Quality Gate", self._gate()]
        if self.earlier:
            out += ["### Earlier Intents' tests this changes", "\n".join(self._earlier(e) for e in self.earlier)]
        out += ["### What changed", self._changed(), "### Try it locally", *self._try()]
        return "\n\n".join(out)

    def _failed(self, ac: str) -> str:
        failed = [p for p in self.proof["round"]["proofs"] if p["result"] == "failed" and ac in p["acs"]]
        rows = {ec for p in failed for ec in p["ecs"]}
        then = "; ".join(r["then"] for r in self.rows if r["ec"] in rows and ac in _refines(r))
        note = "; ".join(p["note"] for p in failed if p.get("note")) or fill(f"{ac}: what the App did instead")
        return "- " + self.text["failed_row"].format(ac=ac, then=then, note=note)

    def _since(self) -> str:
        rejected = [f for f in self.findings if f["source"] == "output-review"]
        return "\n".join(f"- {f['id']} \"{_cell(f['text'])}\" → " + (f.get("resolution") or fill(
            f"{f['id']}: what changed because of this reject, and its commit")) for f in rejected) or self.text["first"]

    def _criteria(self) -> str:
        tests = {r["ec"]: any(r[k] for k in e2e.LEVELS) for r in self.coverage["rows"]}
        lines = ["| AC | Criterion | Status | Evidenced by |", "|---|---|---|---|"]
        for ac, criterion in self.acs.items():
            ecs = [r["ec"] for r in self.rows if ac in _refines(r)]
            met = bool(ecs) and all(tests.get(ec) for ec in ecs) and ac not in self.proof["failed"]
            lines.append(f"| {ac} | {_cell(criterion)} | {'met' if met else '**not met**'} | {', '.join(ecs)} (see For QA) |")
        return "\n".join(lines)

    def _proof(self) -> str:
        proofs = self.proof["round"]["proofs"]
        text, said = self.text, []
        if any(p["files"] for p in proofs):
            root = publish._root_trail(self.t).load()
            jira = text["jira"].format(issue=root["source"]) if root["source_type"] == "jira" else ""
            said.append(text["files"].format(jira=jira, n=self.round))
        else:
            said.append(text["no_files"].format(n=self.round))
        if any(p["result"] == "agent" for p in proofs):
            said.append(text["agent"])
        if self.proof["flaky"]:
            said.append(text["flaky"].format(rows=", ".join(self.proof["flaky"])))
        return self.proof["markdown"] + "\n\n" + " ".join(said)

    def _replaced(self) -> list[dict[str, str]]:
        out = []
        for ec, olds in supersede.named(self.t).items():
            new = next(r for r in self.rows if r["ec"] == ec)
            for iid, old_ec in olds:
                old = next((r for r in _parse_matrix(Trail(self.cfg, iid))[0] if r["ec"] == old_ec), None) or {}
                out.append({"old": f"{iid}/{old_ec}", "ec": ec, "now": new["then"],
                            **{k: old.get(v) or fill(f"{iid}/{old_ec}: its {v.title()}")
                               for k, v in (("given", "given"), ("when", "when"), ("was", "then"))}})
        return out

    def _tests_of(self, row: str) -> str:
        return "<br>".join(f"`{e['repo']}/{e['file']}` {_cell(e['test'])} ({e['status']})" for e in self.earlier
                           if any(r["row"] == row for r in e["rows"])) or "—"

    def _deferred(self) -> list[str]:
        stories = publish.deferred_stories(self.findings, "####")
        return [self.text["deferred"], "\n".join(stories)] if stories else [self.text["none"]]

    def _about_tests(self) -> str:
        text = self.text
        return " ".join([text["tests"], text["links" if self.cfg.get("workspace", "git_host") == "github" else "no_links"],
                         text["round"].format(n=self.round), *([text["covers"]] if self.backfill else [])])

    def _outside(self) -> str:
        """New tests no matrix row names, by the way their first line looks in the languages the helper knows."""
        named = {(r["repo"], r["file"], r["test"]) for row in self.coverage["rows"] for k in e2e.LEVELS for r in row[k]}
        found, unknown = [], []
        for repo, rel, line in self._added_test_lines():
            pattern = next((p for ends, p in NEW_TEST.items() if rel.endswith(ends)), None)
            if pattern is None:
                if (repo, rel) not in unknown and not rel.lower().endswith(NOT_TESTS):
                    unknown.append((repo, rel))
                continue
            m = re.match(pattern, line)
            name = m.groups()[-1].strip("`") if m else ""
            if name and (repo, rel, name) not in found and not any(
                    repo == r and rel == f and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", test) for r, f, test in named):
                found.append((repo, rel, name))
        lines = [f"- `{r}/{f}::{n}`: " + fill(f"what {n} checks") for r, f, n in found]
        lines += [fill(f"the tests {r}/{f} adds that no matrix row names, each with what it checks, or None") for r, f in unknown]
        return "\n".join(lines) or self.text["none"]

    def _added_test_lines(self) -> list[tuple[str, str, str]]:
        out = [(WORKSPACE, rel, line) for rel, line in e2e.added_lines(self.cfg)]
        for name, info in self.state["repos"].items():
            tests = self.cfg.repo(name)["tests"]
            out += [(name, rel, line) for rel, line in gitutil.added_lines(self.cfg.repo_path(name), info["base_sha"])
                    if path_matches(rel, tests)]
        return out

    def _to_confirm(self) -> list[dict[str, str]]:
        kinds = ("assumed", "code") if self.backfill else ("assumed",)
        return [r for r in self.rows if r["origin"].split(" ")[0].lower() in kinds]

    def _assumption_items(self) -> list[tuple[str, str]]:
        """intent.md's Assumptions, each with the EC-n it opens with, if any."""
        items: list[str] = []
        for line in _body(self.t, "intent.md", "Assumptions").splitlines():
            if re.match(r"[-*]\s", line) or not items or not line.strip():
                items.append(line)
            else:
                items[-1] += "\n" + line
        found = [(re.match(r"[-*]\s+[`*]*(EC-\d+)\b", i), i) for i in items if i.strip()]
        return [(m.group(1) if m else "", i) for m, i in found]

    def _assumed(self) -> str:
        lines = []
        said = dict(self._assumption_items())
        for r in self._to_confirm():
            where = r["origin"].partition(" ")[2].strip()
            lines.append(f"- {r['ec']}: Given {r['given']}, when {r['when']}, then {r['then']}"
                         + (f" ({where})" if where else "") + f" ({self.text['confirm']})")
            if r["ec"] in said:
                lines.append("  - " + _cell(re.sub(r"^[-*]\s+[`*]*EC-\d+[`*:]*\s*", "", said[r["ec"]])))
        return "\n".join(lines) or self.text["none"]

    def _assumptions(self) -> str:
        above = {r["ec"] for r in self._to_confirm()}
        return "\n".join(item for ec, item in self._assumption_items() if ec not in above) or self.text["none"]

    def _reopen(self) -> str:
        r = latest_reopen(self.state)
        return "\n".join([
            f"- **Reopen {r['n']}:** {_cell(r['reason'])} ({_cell(r['reported_by'])}, {local_date(r['at'])})",
            f"- **The decision that proved wrong:** {_cell(r['decision'])}; " + fill("what the decision is now"),
            "- **What changed:** " + fill("what changed in the solution (solution.md, Boundaries, design/ files) and in the code"),
            f"- **Earlier delivery:** {self.reopen_line()}"])

    def _diagrams(self) -> list[str]:
        out = []
        for row in section_table(self.t.file("solution.md"), "Diagrams", ("file",)) or []:
            path = self.t.file("design") / Path(row["_first"]).name
            if path.is_file():
                out += [f"#### `design/{path.name}` ({row.get('type', '')}; covers {row.get('covers') or '—'})",
                        f"```mermaid\n{path.read_text(encoding='utf-8').rstrip()}\n```"]
        return out or [self.text["no_diagrams"]]

    def _summary(self) -> str:
        depth = self.state.get("review_depth") or {}
        skipped = [f"`{f}` ({lens}: {_cell(why)})" for part in (depth, depth.get("fix") or {})
                   for lens, entry in (part.get("lenses") or {}).items() for f, why in (entry.get("skipped") or {}).items()]
        raised = [f for f in self.findings if f["source"] != "gate"]
        real = [f.get("route") for f in raised if f.get("verdict") == "real"]
        return (f"Depth: {depth.get('depth', '—')} ({depth.get('reason', '—')}) · Lenses run: "
                f"{', '.join(depth.get('lenses') or {}) or '—'} · Files a lens skipped: {', '.join(skipped) or 'none'} · "
                f"Findings raised: {len(raised)} · Triage: {sum(f.get('verdict') == 'false' for f in raised)} false, "
                f"{real.count('patch')} patched, {real.count('defer')} deferred, "
                f"{sum(r in ESCALATING_ROUTES for r in real)} escalated.")

    def _settled(self) -> str:
        reopen = latest_reopen(self.state)
        lines = []
        for e in self.state.get("escalations", []):
            if reopen and e["at"] < reopen["at"]:
                continue
            ids = ", ".join(e["findings"])
            lines.append(f"- {ids}: {_cell(e['ask'])} → \"{_cell(e['resolution'])}\" (DEV, "
                         f"{local_date(e['resolved_at'])}): " + fill(f"{ids}: what changed because of the answer, or that nothing had to"))
        return "\n".join(lines)

    def _gate(self) -> str:
        checks = read_json(self.t.file(f"gates/round-{self.round:02d}.json"), {}).get("checks", {})
        return (f"Gate round {self.round} passed · failed gate rounds: {self.failed_rounds()} · Output Review rejections so "
                f"far: {self.state.get('rejections', 0)}.\nChecks: {', '.join(checks)}.")

    def _earlier(self, e: dict[str, Any]) -> str:
        rows = [f"{r['row']}, " + ("superseded" if r["superseded"] else "still holds: " + fill(
            f"why {e['test']} still proves {r['row']} after the change")) for r in e["rows"]]
        return f"- `{e['repo']}/{e['file']}` {e['test']} ({e['status']}): proves " + "; ".join(rows)

    def _changed(self) -> str:
        lines = [f"| Repo | Files | {'Suite lines' if self.backfill else 'Lines (tests excluded)'} | Summary |", "|---|---|---|---|"]
        for name, c in review.counts(self.t).items():
            titles = "; ".join(_cell(x["title"]) for x in self.tasks() if name in x.get("repos", []))
            files = f"{c['files']}" + (f", tests: {c['test_files']} ({c['test_lines']} lines)" if c["test_files"] else "")
            lines.append(f"| `{name}` | {files} | {c['changed_lines']} | {titles or fill(f'{name}: what changed, in one line')} |")
        return "\n".join(lines)

    def _try(self) -> list[str]:
        lines = []
        for name, info in self.state["repos"].items():
            lines.append(f"git -C {name} switch {info['branch']}")
            lines += [f"(cd {name} && {shlex.join(g['run'])})" for g in self.cfg.repo(name)["gates"] if g["kind"] == "test"]
        if self.backfill:
            lines = [f"git switch {self.state.get('workspace_branch', '')}", f"factoryctl e2e run {self.t.id}"]
        out = ["```\n" + "\n".join(lines) + "\n```"]
        return out + ([self.text["e2e_run"].format(id=self.t.id)] if self.suite and not self.backfill else [])


def _refines(row: dict[str, str]) -> set[str]:
    return set(re.findall(r"AC-\d+", row.get("refines", "")))


class _Delivery(_Draft):
    def render(self) -> str:
        s, text = self.state, self.text
        verdict = s.get("verdict") or {}
        kind = {"story": "Story", "task": "Jira Task", "bug": "Bug"}.get(s.get("kind", ""), s.get("kind", ""))
        why = ", ".join(s.get("complexity_rules") or []) or s.get("complexity_note") or "—"
        prs = [(s.get("workspace_pr") or {}).get("pr", "")] if self.backfill else [i.get("pr") or "" for i in s["repos"].values()]
        table = [("Source Issue", f"{s['source']} ({kind})"),
                 ("Verdict", f"accepted by {verdict.get('by', '—')}, {local_date(verdict.get('at', ''))}"),
                 ("Complexity", f"{s.get('complexity', '—')} ({why})"), ("PRs", ", ".join(p for p in prs if p) or "—")]
        reopen = latest_reopen(s)
        if reopen:
            table.append(("Reopen", f"Reopen {reopen['n']} of {s['id']}: {reopen['reason']}, reported by {reopen['reported_by']}; "
                          f"earlier delivery: {self.reopen_line()}"))
        out = [f"# Delivery Record: {s['id']} {s['title']}",
               "| | |\n|---|---|\n" + "\n".join(f"| {k} | {_cell(v)} |" for k, v in table),
               "## Intent", _body(self.t, "intent.md", "Goal"), "\n".join(f"- {ac} {c}" for ac, c in self.acs.items()),
               f"Assumptions confirmed at Output Review: {verdict.get('note') or 'none recorded'}"]
        if s.get("kind") == "bug":
            out += [f"## {'Earlier fix' if self.backfill else 'Root cause'}", self._cause()]
        out += ["## Technical Solution (summary)", _body(self.t, "solution.md", "Approach")
                or fill("the Technical Solution in a few sentences, from solution.md"),
                "## Development Tasks", "\n".join(self._task(x) for x in self.tasks()),
                "## Test coverage", text["coverage"], self.coverage["markdown"]]
        if self.proof:
            out += ["## Proof", text["proof"], self.proof["markdown"]]
        out += ["## Quality Gate", f"Gate round {self.round} passed · failed gate rounds: {self.failed_rounds()} · Output "
                f"Review rejections: {s.get('rejections', 0)} · advisory Findings: {len(self.advisory())}.",
                "## Deferred Work", f"{publish.DEFERRED_BEGIN}\n{publish.DEFERRED_END}"]
        return "\n\n".join(out)

    def _cause(self) -> str:
        """In plain terms for PO and QA, so it is the agent's to write; solution.md's words are named, not copied."""
        if self.backfill:
            return fill("what fixed the Bug, from solution.md's Earlier fix, in plain terms without file paths") \
                if earlier_fix_text(self.t) else fill("what fixed the Bug, in plain terms")
        return fill("why the Bug happened and that a regression test now covers it, from solution.md's Root cause, in plain "
                    "terms for PO and QA, without file paths or line numbers")

    def _task(self, x: dict[str, Any]) -> str:
        done = [f"`{repo}@{sha}`" for repo in x.get("repos", []) for sha in self.commits(repo, x["id"])]
        return f"- {x['id']} {x['title']}" + (f" ({', '.join(done)})" if done else "")
