"""Intent Trail: state.json (helper-owned), the lifecycle, Findings and plan.json validation."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable

from . import frontmatter
from .config import Config
from .util import FactoryError, check_id, now, read_json, safe_relative, write_json

STATES = [
    "gathered", "needs-enrichment", "verified", "broken-down", "analysed", "solution-proposed",
    "solution-approved", "building", "gate-passed", "escalated", "in-review", "accepted",
    "merged", "published",
]

# What each state waits on, for `status`.
WAITING = {
    "gathered": "intake",
    "needs-enrichment": "answers from the roles in questions.md",
    "verified": "scope",
    "broken-down": "its Child Intents",
    "analysed": "design",
    "solution-proposed": "Technical Review / DEV approval",
    "solution-approved": "build",
    "building": "build",
    "gate-passed": "Review Pack",
    "escalated": "DEV",
    "in-review": "DEV accept or reject",
    "accepted": "PR merge",
    "merged": "publish (DEV yes)",
    "published": "nothing (done)",
}

READINESS_STATUSES = {"OK", "ASSUMED", "GAP-CLARIFY", "GAP-BLOCKER", "N/A"}
NO_ASSUMPTION_ITEMS = ("acceptance criteria", "business rules")
SEVERITIES = ("blocking", "advisory")
SOURCES = ("code-review", "gate", "output-review")


class Trail:
    def __init__(self, cfg: Config, intent_id: str):
        self.cfg = cfg
        self.id = check_id(intent_id)
        self.dir = cfg.factory_dir / "intents" / intent_id
        self.state_path = self.dir / "state.json"

    # --- state.json ---------------------------------------------------
    def exists(self) -> bool:
        return self.state_path.exists()

    def load(self) -> dict[str, Any]:
        state = read_json(self.state_path)
        if state is None:
            raise FactoryError(f"Intent {self.id} not found (no {self.state_path})")
        return state

    def save(self, state: dict[str, Any]) -> None:
        state["updated_at"] = now()
        write_json(self.state_path, state)

    def file(self, name: str) -> Path:
        return self.dir / name

    # --- creation -------------------------------------------------------
    def create(self, kind: str, title: str, source: str, parent: str | None) -> dict[str, Any]:
        if self.exists():
            raise FactoryError(f"Intent {self.id} already exists")
        if kind not in ("story", "jira-task"):
            raise FactoryError("--kind must be 'story' or 'jira-task'")
        if not title.strip():
            raise FactoryError("--title must not be empty")
        parent_trail = None
        if parent:
            parent_trail = Trail(self.cfg, parent)
            pstate = parent_trail.load()
            if not self.id.startswith(parent + ".") or not re.fullmatch(r"\d+", self.id[len(parent) + 1 :]):
                raise FactoryError(f"a Child Intent of {parent} must be named {parent}.<n>")
            if pstate["state"] != "verified":
                raise FactoryError(f"Child Intents can only be added while {parent} is 'verified' (it is '{pstate['state']}')")
        source_type, source_ref = self._classify_source(source or self.id)
        state = {
            "id": self.id, "kind": kind, "title": title.strip(), "state": "gathered",
            "source": source_ref, "source_type": source_type, "parent": parent, "children": [],
            "complexity": None, "repos": {}, "review_rounds": 0, "last_review": None,
            "repair_rounds": 0, "gate_runs": 0, "rejections": 0, "verdict": None,
            "history": [{"from": None, "to": "gathered", "by": "ai", "at": now(), "note": "created"}],
            "created_at": now(),
        }
        self.save(state)
        if parent_trail:
            pstate = parent_trail.load()
            pstate["children"].append(self.id)
            parent_trail.save(pstate)
        return state

    def _classify_source(self, source: str) -> tuple[str, str]:
        for base in (Path.cwd(), self.cfg.root):
            candidate = (base / source).resolve()
            if candidate.is_file():
                try:
                    return "markdown", str(candidate.relative_to(self.cfg.root))
                except ValueError:
                    return "markdown", str(candidate)
        if "/" in source or source.endswith(".md"):
            raise FactoryError(f"source file not found: {source}")
        return "jira", source

    # --- lifecycle -------------------------------------------------------
    def advance(self, to: str, by: str = "ai", note: str = "", internal: bool = False) -> dict[str, Any]:
        state = self.load()
        frm = state["state"]
        if to not in STATES:
            raise FactoryError(f"unknown state '{to}'")
        rule = TRANSITIONS.get((frm, to))
        if rule is None:
            raise FactoryError(f"{self.id}: '{frm}' → '{to}' is not an allowed transition")
        guard, only_internal, needs_dev = rule
        if only_internal and not internal:
            raise FactoryError(f"{self.id}: '{frm}' → '{to}' happens only through {only_internal}")
        if needs_dev and by != "dev":
            raise FactoryError(f"{self.id}: '{frm}' → '{to}' needs the DEV (--by dev)")
        problems = guard(self, state, by) if guard else []
        if problems:
            raise FactoryError(f"{self.id}: cannot move to '{to}':\n  - " + "\n  - ".join(problems))
        if frm == "escalated":
            state["repair_rounds"] = 0
            state["review_rounds"] = 0
            state["last_review"] = None
        if to == "solution-approved":
            state["plan_fingerprint"] = self.plan_fingerprint()
        state["state"] = to
        state["history"].append({"from": frm, "to": to, "by": by, "at": now(), "note": note})
        self.save(state)
        if to == "published" and state.get("parent"):
            Trail(self.cfg, state["parent"]).rollup()
        return state

    def rollup(self) -> None:
        state = self.load()
        if state["state"] != "broken-down" or not state["children"]:
            return
        if all(Trail(self.cfg, c).load()["state"] == "published" for c in state["children"]):
            self.advance("published", "ai", "all Child Intents published", internal=True)

    def set_complexity(self, value: str, rule: str) -> dict[str, Any]:
        if value not in ("simple", "complicated"):
            raise FactoryError("--complexity must be 'simple' or 'complicated'")
        state = self.load()
        if state["state"] != "verified":
            raise FactoryError(f"complexity is set while 'verified' (state is '{state['state']}')")
        state["complexity"] = value
        state["complexity_rule"] = rule
        self.save(state)
        self._set_intent_meta("complexity", value)
        return state

    def _set_intent_meta(self, key: str, value: str) -> None:
        path = self.file("intent.md")
        if not path.exists():
            return
        meta, body = frontmatter.parse(path.read_text(encoding="utf-8"))
        if meta:
            meta[key] = value
            path.write_text(frontmatter.render(meta, body), encoding="utf-8")

    # --- technical review ------------------------------------------------
    def tech_review(self, result: str, note: str) -> dict[str, Any]:
        if result not in ("pass", "fail", "question"):
            raise FactoryError("review result must be pass, fail or question")
        state = self.load()
        if state["state"] != "solution-proposed":
            raise FactoryError(f"Technical Review happens in 'solution-proposed' (state is '{state['state']}')")
        state["last_review"] = result
        if result == "fail":
            state["review_rounds"] += 1
        self.save(state)
        cap = self.cfg.get("loop", "max_review_rounds")
        if result == "question":
            return self.advance("escalated", "ai", f"Technical Review question: {note}", internal=True)
        if result == "fail" and state["review_rounds"] >= cap:
            return self.advance("escalated", "ai", f"Technical Review failed {cap} rounds: {note}", internal=True)
        return state

    # --- findings --------------------------------------------------------
    def findings(self) -> list[dict[str, Any]]:
        return read_json(self.file("findings.json"), [])

    def add_finding(self, severity: str, source: str, text: str) -> dict[str, Any]:
        if severity not in SEVERITIES:
            raise FactoryError(f"--severity must be one of {SEVERITIES}")
        if source not in SOURCES:
            raise FactoryError(f"--source must be one of {SOURCES}")
        if not text.strip():
            raise FactoryError("a Finding needs text")
        self.load()
        items = self.findings()
        state = self.load()
        finding = {
            "id": f"F-{len(items) + 1:03d}", "severity": severity, "source": source, "text": text.strip(),
            "round": state["repair_rounds"] + 1, "status": "open", "at": now(),
        }
        items.append(finding)
        write_json(self.file("findings.json"), items)
        return finding

    def resolve_finding(self, fid: str, note: str = "") -> dict[str, Any]:
        items = self.findings()
        for item in items:
            if item["id"] == fid:
                item["status"] = "resolved"
                item["resolved_at"] = now()
                if note:
                    item["resolution"] = note
                write_json(self.file("findings.json"), items)
                return item
        raise FactoryError(f"{self.id}: no Finding {fid}")

    def open_blocking(self) -> list[dict[str, Any]]:
        return [f for f in self.findings() if f["severity"] == "blocking" and f["status"] == "open"]

    # --- verdict ---------------------------------------------------------
    def verdict(self, result: str, reason: str, by_name: str) -> dict[str, Any]:
        state = self.load()
        if state["state"] != "in-review":
            raise FactoryError(f"a Verdict is given in 'in-review' (state is '{state['state']}')")
        if result == "accept":
            state["verdict"] = {"result": "accept", "by": by_name, "at": now(), "note": reason}
            self.save(state)
            return state
        if result != "reject":
            raise FactoryError("verdict must be 'accept' or 'reject'")
        if not reason.strip():
            raise FactoryError("a reject needs --reason")
        for line in [ln.strip("-• ").strip() for ln in reason.splitlines() if ln.strip()]:
            self.add_finding("blocking", "output-review", line)
        state = self.load()
        state["verdict"] = None
        state["rejections"] = state.get("rejections", 0) + 1
        state["repair_rounds"] = 0  # Output Review rejections do not count toward the repair cap
        self.save(state)
        return self.advance("building", "dev", f"rejected by {by_name}: {reason.strip()}", internal=True)

    # --- plan.json ---------------------------------------------------------
    def plan(self) -> dict[str, Any]:
        plan = read_json(self.file("plan.json"))
        if plan is None:
            raise FactoryError(f"{self.id}: plan.json is missing")
        return plan

    def plan_fingerprint(self) -> str:
        """Hash of the approved plan, ignoring Development Task progress."""
        plan = {k: v for k, v in self.plan().items() if k != "tasks"}
        return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()

    def plan_problems(self) -> list[str]:
        try:
            plan = self.plan()
        except FactoryError as exc:
            return [str(exc)]
        problems: list[str] = []
        if not isinstance(plan, dict):
            return ["plan.json must be an object"]
        unknown = set(plan) - {"repos", "dependency_changes", "read_overrides", "tasks"}
        problems += [f"unknown plan.json key '{k}'" for k in sorted(unknown)]
        repos = plan.get("repos")
        if not isinstance(repos, list) or not repos:
            return problems + ["plan.json 'repos' must list at least one repo"]
        names = []
        for entry in repos:
            name = entry.get("name") if isinstance(entry, dict) else None
            if name not in self.cfg.repos:
                problems.append(f"plan repo {name!r} is not configured in factory.toml")
                continue
            names.append(name)
            paths = entry.get("paths")
            if not (isinstance(paths, list) and paths and all(isinstance(p, str) and safe_relative(p) for p in paths)):
                problems.append(f"plan repo '{name}' needs 'paths': relative globs inside the repo")
        overrides = {o.get("repo"): o for o in plan.get("read_overrides", []) if isinstance(o, dict)}
        for name in names:
            if self.cfg.repo(name)["mode"] == "read":
                o = overrides.get(name)
                if not o or o.get("approved_by_dev") is not True or not o.get("reason"):
                    problems.append(f"'{name}' is a read repo: it needs a read_overrides entry with a reason and approved_by_dev = true")
        for dep in plan.get("dependency_changes", []):
            if not (isinstance(dep, dict) and dep.get("repo") in names and dep.get("file") and dep.get("reason")):
                problems.append(f"dependency_changes entry needs repo (in plan), file and reason: {dep!r}")
        ids = set()
        for task in plan.get("tasks", []):
            if not (isinstance(task, dict) and task.get("id") and task.get("title")):
                problems.append(f"each task needs id and title: {task!r}")
                continue
            if task["id"] in ids:
                problems.append(f"duplicate task id {task['id']}")
            ids.add(task["id"])
            bad = [r for r in task.get("repos", []) if r not in names]
            if bad:
                problems.append(f"task {task['id']} names repos outside the plan: {bad}")
        return problems


# --- guards ---------------------------------------------------------------
Guard = Callable[[Trail, dict, str], list[str]]


def _needs(*files: str) -> Guard:
    def guard(t: Trail, state: dict, by: str) -> list[str]:
        return [f"{name} is missing" for name in files if not t.file(name).exists()]
    return guard


def checklist_items(text: str) -> dict[str, str]:
    """Item number -> name, from the checklist's table rows whose first cell is a number."""
    items = {}
    for row in text.splitlines():
        cells = [c.strip() for c in row.strip().strip("|").split("|")] if row.strip().startswith("|") else []
        if len(cells) >= 2 and cells[0].isdigit():
            items[cells[0]] = cells[1]
    return items


def readiness_problems(text: str, required: dict[str, str] | None = None) -> list[str]:
    problems = []
    seen = False
    rated: set[str] = set()
    for row in text.splitlines():
        if not row.strip().startswith("|"):
            continue
        cells = [c.strip() for c in row.strip().strip("|").split("|")]
        status = next((c.upper() for c in cells if c.upper() in READINESS_STATUSES), None)
        if not status:
            continue
        seen = True
        rated.add(cells[0])
        item = " ".join(cells[:2])
        if status.startswith("GAP"):
            problems.append(f"Definition of Ready item '{item}' is {status}")
        if status == "ASSUMED" and any(k in item.lower() for k in NO_ASSUMPTION_ITEMS):
            problems.append(f"'{item}' may not be ASSUMED")
    if not seen:
        problems.append("readiness.md has no Definition of Ready table with statuses")
    for number, name in (required or {}).items():
        if number not in rated:
            problems.append(f"Definition of Ready item '{number} {name}' has no status")
    return problems


def _readiness(t: "Trail") -> list[str]:
    required = checklist_items(t.cfg.checklist.read_text(encoding="utf-8")) if t.cfg.checklist.is_file() else {}
    return readiness_problems(t.file("readiness.md").read_text(encoding="utf-8"), required)


def _verified(t: Trail, state: dict, by: str) -> list[str]:
    missing = _needs("source.md", "intent.md", "readiness.md")(t, state, by)
    if missing:
        return missing
    return _readiness(t)


def _needs_enrichment(t: Trail, state: dict, by: str) -> list[str]:
    missing = _needs("source.md", "readiness.md", "questions.md")(t, state, by)
    if missing:
        return missing
    if not _readiness(t):
        return ["readiness.md has no gaps; move to 'verified' instead"]
    return []


def _analysed(t: Trail, state: dict, by: str) -> list[str]:
    problems = [] if state["complexity"] == "simple" else ["complexity must be 'simple' (run intent set --complexity)"]
    return problems + _needs("impact.md")(t, state, by)


def _broken_down(t: Trail, state: dict, by: str) -> list[str]:
    problems = [] if state["complexity"] == "complicated" else ["complexity must be 'complicated'"]
    if not state["children"]:
        problems.append("create the Child Intents first (intent new KEY.n --parent KEY)")
    return problems


def _solution_proposed(t: Trail, state: dict, by: str) -> list[str]:
    return _needs("solution.md")(t, state, by) + t.plan_problems()


def _solution_approved(t: Trail, state: dict, by: str) -> list[str]:
    problems = [] if state["last_review"] == "pass" else ["the last Technical Review must be 'pass'"]
    if t.cfg.get("loop", "confirm_solution") and by != "dev":
        problems.append("confirm_solution = true: the DEV must approve (--by dev)")
    return problems + t.plan_problems()


def _in_review(t: Trail, state: dict, by: str) -> list[str]:
    return _needs("review.md")(t, state, by)


# (from, to): (guard, internal-only command name or "", needs DEV)
TRANSITIONS: dict[tuple[str, str], tuple[Guard | None, str, bool]] = {
    ("gathered", "needs-enrichment"): (_needs_enrichment, "", False),
    ("gathered", "verified"): (_verified, "", False),
    ("needs-enrichment", "needs-enrichment"): (_needs_enrichment, "", False),
    ("needs-enrichment", "verified"): (_verified, "", False),
    ("verified", "analysed"): (_analysed, "", False),
    ("verified", "broken-down"): (_broken_down, "", True),
    ("analysed", "solution-proposed"): (_solution_proposed, "", False),
    ("solution-proposed", "solution-proposed"): (_solution_proposed, "", False),
    ("solution-proposed", "solution-approved"): (_solution_approved, "", False),
    ("solution-proposed", "escalated"): (None, "tech-review", False),
    ("solution-approved", "building"): (None, "branch create", False),
    ("building", "gate-passed"): (None, "gate run", False),
    ("building", "escalated"): (None, "gate run", False),
    ("escalated", "building"): (None, "", True),
    ("escalated", "solution-proposed"): (_solution_proposed, "", True),
    ("gate-passed", "in-review"): (_in_review, "", False),
    ("in-review", "building"): (None, "verdict reject", False),
    ("in-review", "accepted"): (None, "pr open", False),
    ("accepted", "merged"): (None, "pr status", False),
    ("merged", "published"): (None, "publish mark", False),
    ("broken-down", "published"): (None, "Child Intent rollup", False),
}


def all_intents(cfg: Config) -> list[dict[str, Any]]:
    base = cfg.factory_dir / "intents"
    out = []
    for path in sorted(base.iterdir()) if base.is_dir() else []:
        state = read_json(path / "state.json")
        if state:
            out.append(state)
    return out
