"""Intent Trail: state.json (helper-owned), the lifecycle, Findings and plan.json validation."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any, Callable

from . import commits, dfd, erd, escalations, frontmatter, gitutil, housekeeping, intentbranch, mapping, paths
from .config import KINDS, Config, missing_gate_kinds
from .util import FactoryError, check_epic_key, check_id, now, path_matches, read_json, safe_relative, today, write_json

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
    "gate-passed": "Proof and Review Pack",
    "escalated": "DEV",
    "in-review": "DEV accept or reject",
    "accepted": "PR merge",
    "merged": "publish (DEV yes)",
    "published": "nothing (done)",
}

READINESS_STATUSES = {"OK", "ASSUMED", "GAP-CLARIFY", "GAP-BLOCKER", "N/A"}
NO_ASSUMPTION_ITEMS = ("acceptance criteria", "business rules", "tested story", "reproduce steps", "expected result")
# Items that always apply to a Bug, so never N/A: a Bug always comes from testing a Story (v2.8).
NO_NA_BUG_ITEMS = ("tested story",)
# The Definition of Ready items only a Bug is checked against (v2.8): the checklist's rows numbered B1, B2, …
BUG_ITEM_RE = re.compile(r"B\d+")
SEVERITIES = ("blocking", "advisory")
# Triage routes (spec §9 build): fix it now, offer it to the PO, or take it to the DEV.
ROUTES = ("patch", "defer", "intent-gap", "bad-plan")
ESCALATING_ROUTES = ("intent-gap", "bad-plan")
CODE_REF_RE = re.compile(r"[\w-]+\.[A-Za-z]\w*:\d+")  # v2.25: 'server.py:46', which text for the PO leaves out
EVIDENCE_RE = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)/(.+):(\d+)")
SOURCES = ("code-review", "gate", "output-review")
# The Complexity rules from the spec; any one of them makes an Intent Complicated.
COMPLEXITY_RULES = ("new-integration", "new-data-store", "multiple-outcomes", "too-large")
# Rules a parent's breakdown settles for its children: the new integration or store is the child's job.
PARENT_ONLY_RULES = ("new-integration", "new-data-store")
# A dependency is met once the Child Intent it names has merged.
DEPENDENCY_MET = ("merged", "published")
# Reopen (ADR-0007) takes an Intent whose code has merged back to design.
REOPENABLE = ("merged", "published")
# Trail markdown files without a change history: the Source Issue snapshot, and the append-only rounds of the
# Technical Review and of the escalations.
UNANNOTATED = ("source.md", "tech-review.md", escalations.FILE)
# What a Reopen clears, so the next cycle is reviewed, approved, built and judged afresh.
CYCLE_KEYS = ("plan_fingerprint", "content_fingerprint", "reviewed_digest", "review_depth", "reviewed_trees",
              "lens_reports", "drift_found", "drift_accepted", "escalation")


# What an entry of `finding triage --file` may say (v2.30): the same as the options of `finding triage`.
TRIAGE_KEYS = ("id", "verdict", "route", "group", "note", "title", "app", "why", "ac", "evidence")


class Trail:
    def __init__(self, cfg: Config, intent_id: str, anywhere: bool = False):
        """`anywhere`: this Trail is written from another Intent's branch, by design (a parent's breakdown creating
        its children, or a child's Publish or Reopen updating its parent)."""
        self.cfg = cfg
        self.anywhere = anywhere
        self.id = check_id(intent_id)
        self.home: Path | None = None  # where a new trail goes (v2.18): its Epic's folder, or beside its parent

    @property
    def dir(self) -> Path:
        """Looked up on each use (v2.7): the trail may be archived, or moved back by a Reopen, as the workspace
        switches branches, or moved into its Epic's folder by Housekeeping (v2.18)."""
        return paths.trail_dir(self.cfg, self.id, self.home)

    @property
    def state_path(self) -> Path:
        return self.dir / "state.json"

    # --- state.json ---------------------------------------------------
    def exists(self) -> bool:
        return self.state_path.exists()

    def load(self) -> dict[str, Any]:
        state = read_state(self.cfg, self.state_path)
        if state is None:
            raise FactoryError(f"Intent {self.id} not found (no state.json for it under .software-factory/intents/)")
        return state

    def save(self, state: dict[str, Any]) -> None:
        if not self.anywhere:
            intentbranch.require(self.cfg, state)
        state["updated_at"] = now()
        write_json(self.state_path, state)

    def file(self, name: str) -> Path:
        return self.dir / name

    # --- creation -------------------------------------------------------
    def create(self, kind: str, title: str, source: str, issue_type: str = "", backfill: bool = False,
               by: str = "ai", epic: str = "", epic_type: str = "", epic_title: str = "") -> dict[str, Any]:
        if self.exists():
            raise FactoryError(f"Intent {self.id} already exists; to work on it, run 'factoryctl intent checkout {self.id}'")
        if not title.strip():
            raise FactoryError("--title must not be empty")
        if "." in self.id:
            raise FactoryError(f"{self.id} looks like a Child Intent; those are created from the parent's "
                               "approved breakdown.md (intent advance <parent> broken-down --by dev)")
        if backfill:
            from . import backfill as bf
            if by != "dev":
                raise FactoryError("a Test Backfill is the DEV's decision, never the Source Issue's text: "
                                   "record it with --by dev")
            bf.check_can_start(self.cfg)
        source_type, source_ref = self._classify_source(source or self.id)
        kind = self._kind(kind, issue_type.strip(), source_type, source_ref)
        found = self._epic(epic.strip(), epic_type.strip(), epic_title.strip(), source_type, source_ref)
        state = self._new_state(kind, title.strip(), source_ref, source_type, None, [],
                                "created as a Test Backfill" if backfill else "created", issue_type.strip())
        state["epic"] = found
        self.home = paths.intents_dir(self.cfg) / found["key"] / self.id
        if backfill:
            state["backfill"] = True
            state["history"][-1]["by"] = "dev"
        if intentbranch.active(self.cfg):
            self._start_branch(state)
        self.save(state)
        commits.commit_trails(self.cfg, [self.id], f"{self.id}: created (gathered)")
        return state

    def _kind(self, kind: str, issue_type: str, source_type: str, source_ref: str) -> str:
        """The kind of Source Issue (v2.8): a Jira issue's comes from its issue type and [sources]
        jira_issue_types, which refuses any other type; a markdown issue's from its `issue_type` front matter."""
        if kind and kind not in KINDS:
            raise FactoryError(f"--kind must be one of {', '.join(KINDS)}")
        if issue_type:
            if source_type != "jira":
                raise FactoryError("--issue-type is for a Jira Source Issue; a markdown one says it in its front matter")
            found = self.cfg.issue_kind(issue_type)
            if not found:
                named = ", ".join(f"{n} ({k})" for n, k in self.cfg.get("sources", "jira_issue_types").items())
                raise FactoryError(f"a Jira {issue_type!r} isn't a Source Issue in this workspace, which takes {named}. "
                                   f"To take it, add it to [sources] jira_issue_types, such as {issue_type} = \"story\"")
            if kind and kind != found:
                raise FactoryError(f"--kind {kind} doesn't match a Jira {issue_type!r}, which is a {found} here")
            return found
        if source_type == "markdown":
            path = Path(source_ref) if Path(source_ref).is_absolute() else self.cfg.root / source_ref
            meta, _ = frontmatter.parse(path.read_text(encoding="utf-8"))
            declared = meta.get("issue_type", "").strip().lower() or "story"
            if declared not in ("story", "bug"):
                raise FactoryError(f"{source_ref}: issue_type {declared!r} must be story or bug")
            if kind and kind != declared:
                raise FactoryError(f"--kind {kind} doesn't match {source_ref}, whose issue_type is {declared}")
            return declared
        if not kind:
            raise FactoryError("give --issue-type: the Jira issue type, as Jira names it (or --kind)")
        return kind

    def _epic(self, key: str, epic_type: str, title: str, source_type: str, source_ref: str) -> dict[str, str]:
        """The Epic of a new Intent (v2.18, ADR-0021): every Source Issue has one. A Jira issue's is its parent, as
        the AI read it (--epic, --epic-type, --epic-title); a markdown issue's is its `epic` front matter."""
        if source_type == "markdown":
            if epic_type:
                raise FactoryError("--epic-type is for a Jira Source Issue; a markdown one names its Epic in its "
                                   "epic front matter")
            path = Path(source_ref) if Path(source_ref).is_absolute() else self.cfg.root / source_ref
            meta, _ = frontmatter.parse(path.read_text(encoding="utf-8"))
            declared = meta.get("epic", "").strip()
            if not declared:
                raise FactoryError(f"{source_ref} has no epic front matter: every Source Issue belongs to an Epic. "
                                   "Add epic: <KEY> to it, then run this again")
            if key and key != declared:
                raise FactoryError(f"--epic {key} doesn't match {source_ref}, whose epic is {declared}")
            return self._own_epic(declared, title or meta.get("epic_title", "").strip())
        if not key:
            raise FactoryError(f"give --epic, --epic-type and --epic-title: {self.id}'s parent in Jira, as Jira "
                               "shows it. Every Source Issue belongs to an Epic: if it has none, ask the DEV to set "
                               "its parent Epic in Jira, then run this again")
        if epic_type.casefold() != "epic":
            raise FactoryError(f"{self.id}'s parent {key} is {'a ' + repr(epic_type) if epic_type else 'of no type given'}"
                               ", not an Epic (--epic-type): every Source Issue belongs to an Epic. Ask the DEV to "
                               "set its parent Epic in Jira, then run this again")
        return self._own_epic(key, title)

    def _own_epic(self, key: str, title: str) -> dict[str, str]:
        check_epic_key(key)
        if key == self.id:
            raise FactoryError(f"{self.id} can't be its own Epic: give its parent Epic's key")
        return {"key": key, "title": title or key}

    def set_epic(self, key: str, epic_type: str, title: str = "", by: str = "ai") -> dict[str, Any]:
        """Record the Epic Jira shows at Publish (v2.18): a change is noted in `epic_changes`, and Housekeeping
        moves the group's folders once every member is published. A new title only refreshes it. Only a
        top-level Intent has one: a Child Intent takes its parent's."""
        state = self.load()
        if state.get("parent"):
            top = _top(self.cfg, state)["id"]
            raise FactoryError(f"{self.id} is a Child Intent and takes its parent's Epic: run this for {top}")
        old = state.get("epic")
        keeps = f"{self.id} keeps its Epic {old['key']}" if old else f"{self.id}'s Epic stays unrecorded"
        if not key.strip():
            raise FactoryError(f"Jira shows no parent for {self.id}: {keeps}. Tell the DEV, who sets its parent "
                               "Epic in Jira")
        if epic_type.strip().casefold() != "epic":
            raise FactoryError(f"Jira shows {self.id}'s parent {key} as {epic_type.strip() or 'of no type given'}, "
                               f"not an Epic: {keeps}. Tell the DEV, who sets its parent Epic in Jira")
        new = self._own_epic(key.strip(), title.strip())
        if old and old["key"] == new["key"]:
            if old.get("title") == new["title"]:
                return {**state, "changed": False}
            state["epic"] = new
            self.save(state)
            commits.commit_trails(self.cfg, [self.id], f"{self.id}: Epic title refreshed")
            return {**state, "changed": False}
        state["epic"] = new
        state.setdefault("epic_changes", []).append(
            {"from": old["key"] if old else None, "to": new["key"], "at": now(), "by": by})
        self.save(state)
        commits.commit_trails(self.cfg, [self.id], f"{self.id}: Epic {old['key'] if old else 'none'} → {new['key']}")
        return {**state, "changed": True}

    def _start_branch(self, state: dict[str, Any], start: str | None = None) -> None:
        """Create the Intent's branch in the workspace and switch to it (ADR-0012): never a second one for an
        Intent someone has already started."""
        name = intentbranch.name_for(self.cfg, state)
        taken = intentbranch.branches_for(self.cfg, self.id)
        if name in taken or (not state.get("reopens") and taken):
            raise FactoryError(f"{self.id} is already under way on its Intent Branch '{taken[0]}': to continue it, "
                               f"run 'factoryctl intent checkout {self.id}', never start it again")
        if start != "HEAD":  # from HEAD, nothing uncommitted moves between branches
            intentbranch.check_clean(self.cfg, f"start {self.id}'s Intent Branch")
        start = start or intentbranch.start_point(self.cfg)
        intentbranch.switch(self.cfg, name, start)
        state["workspace_branch"] = name

    def _new_state(self, kind: str, title: str, source: str, source_type: str, parent: str | None,
                   depends_on: list[str], note: str, issue_type: str = "") -> dict[str, Any]:
        return {
            "id": self.id, "kind": kind, "issue_type": issue_type, "title": title, "state": "gathered",
            "source": source, "source_type": source_type, "parent": parent, "children": [],
            "depends_on": depends_on, "complexity": None, "repos": {}, "review_rounds": 0, "last_review": None,
            "repair_rounds": 0, "gate_runs": 0, "rejections": 0, "verdict": None,
            "history": [{"from": None, "to": "gathered", "by": "ai", "at": now(), "note": note}],
            "created_at": now(),
        }

    def _create_children(self, state: dict[str, Any], rows: list[dict[str, Any]]) -> list[str]:
        """Child Intents from an approved breakdown.md, each in 'gathered' with the parent's snapshot."""
        existing = [row["id"] for row in rows if Trail(self.cfg, row["id"]).exists()]
        if existing:
            raise FactoryError(f"Child Intents already exist: {existing}; nothing was created")
        created = []
        for row in rows:
            child = Trail(self.cfg, row["id"], anywhere=True)  # on the parent's branch; its own comes at checkout
            child.home = self.dir.parent / row["id"]  # beside its parent (v2.18), whose Epic it takes
            child_state = child._new_state(state["kind"], row["title"], state["source"], state["source_type"],
                                           self.id, row["depends_on"], f"created from {self.id} breakdown.md",
                                           state.get("issue_type", ""))
            if state.get("backfill"):
                child_state["backfill"] = True  # v2.13: a backfill's children add tests only, too
            child.save(child_state)
            if self.file("source.md").exists():
                shutil.copyfile(self.file("source.md"), child.file("source.md"))
            created.append(row["id"])
        return created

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
    def advance(self, to: str, by: str = "ai", note: str = "", internal: bool = False,
                record: dict[str, Any] | None = None, message: str = "") -> dict[str, Any]:
        """Move the Intent to `to` if the lifecycle allows it. `record` is saved with the transition, and
        `message` replaces the trail commit's '<ID>: <from> → <to>'."""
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
        redesign = (frm, to) == ("solution-approved", "solution-proposed")
        settles = frm == "escalated" and state.get("escalation")  # the DEV's answer to a Triage escalation
        if settles and state["escalation"].get("decided") and to == "solution-proposed" and not note.strip():
            note = state["escalation"]["decided"]  # v2.25: the DEV answered it in the reject, word for word
        if (redesign or frm == "escalated") and not note.strip():
            raise FactoryError(f"{self.id}: record the DEV's decision with --note "
                               + ("(why the design is redone)" if redesign else "(the answer to the escalation)"))
        if frm == "escalated" or redesign:
            state["repair_rounds"] = 0
            state["review_rounds"] = 0
            state["last_review"] = None
        if redesign:
            for key in ("plan_fingerprint", "content_fingerprint"):
                state.pop(key, None)  # the approval is withdrawn: review and approve again (drift_found stays for design)
        legacy = self._legacy_round(state) if frm == "escalated" else None  # read before settling pops `escalation`
        if settles:
            self._settle_escalation(state, to, note.strip())
        state.update(record or {})
        if to == "solution-proposed":
            state["read_diagrams"] = self.read_diagrams()
        if to == "solution-approved":
            state["plan_fingerprint"] = self.plan_fingerprint()
            state["content_fingerprint"] = self.content_fingerprint()
            # v2.16: who approved, by name, for the approvers of the Service Request's RFC on the SDS
            state["solution_approved"] = {"by": gitutil.user_name(self.cfg.root), "at": now()}
        if to == "broken-down" and frm == "verified":
            if not note.strip():
                raise FactoryError(f"{self.id}: record the DEV's decision with --note (approved as proposed, or what changed)")
            rows = breakdown_rows(self)
            state["children"] = self._create_children(state, rows)
            state["breakdown"] = rows  # the approved split; breakdown.md is only its readable copy from here on
        if to == "needs-enrichment" and self.file("questions.md").exists():
            warning = escalations.crowded_warning("questions.md", self.file("questions.md").read_text(encoding="utf-8"))
            if warning:
                commits.WARNINGS.append(warning)
        if frm == "escalated":  # last, once nothing above can refuse: a retry must not answer twice
            self._answer_escalation(state, legacy, note.strip())
        state["state"] = to
        state["history"].append({"from": frm, "to": to, "by": by, "at": now(), "note": note})
        self.save(state)
        commits.commit_trails(self.cfg, [self.id, *(state["children"] if to == "broken-down" else [])],
                              message or f"{self.id}: {frm} → {to}")
        if to == "published" and state.get("parent"):
            Trail(self.cfg, state["parent"], anywhere=True).rollup()
        return state

    # --- reopen ----------------------------------------------------------
    def reopen(self, reported_by: str, reason: str, decision: str, reopened_by: str) -> dict[str, Any]:
        """Send a merged or published Intent back to design because a technical decision behind it proved wrong
        after delivery (ADR-0007). The earlier delivery is kept in `deliveries`, and the cycle starts afresh."""
        reported_by, reason, decision = reported_by.strip(), reason.strip(), decision.strip()
        missing = [flag for flag, value in (("--by", reported_by), ("--reason", reason), ("--decision", decision))
                   if not value]
        if missing:
            raise FactoryError(f"intent reopen needs {', '.join(missing)}: who found the problem, what is wrong, and "
                               "which decision of the Technical Solution it was")
        branch = self._reopen_branch() if intentbranch.active(self.cfg) else ""
        state = self.load()
        frm = state["state"]
        if state.get("children"):
            raise FactoryError(f"{self.id} is a Complicated parent with no code of its own: reopen the Child Intent "
                               f"whose decision proved wrong ({', '.join(state['children'])})")
        if frm not in REOPENABLE:
            raise FactoryError(f"{self.id}: only a merged or published Intent is reopened (state is '{frm}'); before "
                               "its PRs merge, a problem is fixed in the open loop")
        housekeeping.unarchive_group(self.cfg, self.id)  # an archived group comes back first, as one (v2.7)
        n = len(state.get("reopens", [])) + 1
        published_at = None
        for h in reversed(state["history"]):  # this cycle's publish, if it was published before this Reopen
            if h["to"] == "analysed" and h["from"] in REOPENABLE:
                break
            if h["to"] == "published":
                published_at = h["at"]
                break
        state.setdefault("deliveries", []).append({
            "cycle": n - 1, "state": frm, "repos": state["repos"], "verdict": state.get("verdict"),
            "rejections": state.get("rejections", 0), "last_gate_round": state.get("gate_runs", 0),
            "published_at": published_at})
        state.setdefault("reopens", []).append({
            "n": n, "reported_by": reported_by, "reopened_by": reopened_by, "at": now(), "reason": reason,
            "decision": decision, "from": frm, "files": self.markdown_digests(), "design": self.design_digests()})
        for key in CYCLE_KEYS:
            state.pop(key, None)
        state.update(repos={}, verdict=None, last_review=None, review_rounds=0, repair_rounds=0, rejections=0)
        if branch:
            state["workspace_branch"] = branch
        self.save(state)
        record = read_json(self.file("publish.json"))
        if record:  # the corrected delivery is published again, to the same targets
            for target in record["targets"]:
                record["targets"][target] = {"status": "pending"}
            write_json(self.file("publish.json"), record)
        state = self.advance("analysed", "dev", f"reopen {n}, reported by {reported_by}: {reason}", internal=True,
                             message=f"{self.id}: reopen {n} ({frm} → analysed)")
        parent = Trail(self.cfg, state["parent"], anywhere=True) if state.get("parent") else None
        if parent and parent.load()["state"] == "published":
            parent.advance("broken-down", "ai", f"Child Intent {self.id} reopened", internal=True)
        return state

    def _reopen_branch(self) -> str:
        """Switch to the new cycle's Intent Branch, -r<n> as in the App repos: from the Intent's own branch when the
        workspace is on it, else from the start point, so the Reopen builds on the Intent as it merged. Returns its
        name, or "" when the Reopen will be refused anyway."""
        mine = self.load() if self.exists() else None
        on_own = bool(mine) and mine.get("workspace_branch") == intentbranch.current(self.cfg)
        start = "HEAD" if on_own else intentbranch.start_point(self.cfg)
        state = mine if on_own else intentbranch.state_at(self.cfg, start, self.id)
        if state is None:
            raise FactoryError(f"{self.id} isn't on {start}: a Reopen starts from the Intent as it merged, so merge its "
                               "Intent Branch first")
        if state.get("children") or state["state"] not in REOPENABLE:
            return ""
        nxt = {**state, "reopens": [*state.get("reopens", []), {}]}
        self._start_branch(nxt, start)
        return nxt["workspace_branch"]

    def read_diagrams(self) -> dict[str, dict[str, str | None]]:
        """The digest of each planned App's current component and ER diagram in its SDS, as design
        proposes the solution: Publish compares them, to find another Intent's change made since (ADR-0009)."""
        from . import techrecord  # techrecord builds on this module
        plan = read_json(self.file("plan.json"), {})
        repos = [e.get("name") for e in plan.get("repos", []) if isinstance(e, dict)] if isinstance(plan, dict) else []
        apps = sorted({self.cfg.app_of(r) for r in repos if r in self.cfg.repos})
        return techrecord.read_digests(self.cfg, apps)

    def branch(self, state: dict[str, Any]) -> str:
        """The Intent branch of this cycle: a reopened cycle's gets -r<n>, as the merged branch may still exist."""
        n = cycle(state)
        return self.cfg.branch_name(state["id"], state["title"]) + (f"-r{n}" if n else "")

    def _digests(self, paths: list[Path]) -> dict[str, str]:
        return {p.relative_to(self.dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.is_file()}

    def markdown_digests(self) -> dict[str, str]:
        """A hash of each markdown file that keeps a change history: all of the trail's, except the Source Issue
        snapshot (data, never annotated), tech-review.md (append-only: its rounds record each Reopen) and the Review
        Lenses' reports (v2.29: kept as given, a new file each time)."""
        reports = self.file("review") / "reports"
        return self._digests([p for p in sorted(self.dir.rglob("*.md"))
                              if p.name not in UNANNOTATED and p.parent != reports])

    def design_digests(self) -> dict[str, str]:
        """A hash of each Design Artifact, so a reopened cycle republishes only what it changed."""
        design = self.file("design")
        return self._digests(sorted(design.rglob("*")) if design.is_dir() else [])

    def rollup(self) -> None:
        state = self.load()
        if state["state"] != "broken-down" or not state["children"]:
            return
        if all(Trail(self.cfg, c).load()["state"] == "published" for c in state["children"]):
            self.advance("published", "ai", "all Child Intents published", internal=True)

    def set_complexity(self, value: str, rules: list[str], note: str = "") -> dict[str, Any]:
        if value not in ("simple", "complicated"):
            raise FactoryError("--complexity must be 'simple' or 'complicated'")
        unknown = [r for r in rules if r not in COMPLEXITY_RULES]
        if unknown:
            raise FactoryError(f"unknown Complexity rule {unknown}; the rules are {', '.join(COMPLEXITY_RULES)}")
        if value == "complicated" and not rules:
            raise FactoryError(f"a Complicated Intent needs --rule naming what fired: {', '.join(COMPLEXITY_RULES)}")
        if value == "simple" and rules:
            raise FactoryError("a Simple Intent has no Complexity rule that fired; drop --rule")
        state = self.load()
        if state["state"] != "verified":
            raise FactoryError(f"complexity is set while 'verified' (state is '{state['state']}')")
        if value == "complicated" and state.get("kind") == "bug":
            raise FactoryError(f"{self.id} is a Bug, and a fix that fires {', '.join(rules)} is new work, not a Bug "
                               "fix (ADR-0015): it stays 'verified'. Tell the DEV to ask the PO for a Story")
        settled = [r for r in rules if r in PARENT_ONLY_RULES]
        if state.get("parent") and settled:
            raise FactoryError(f"{settled} was settled when {state['parent']} was broken down; a Child Intent is "
                               "Complicated only if it still has multiple-outcomes or is too-large")
        state["complexity"] = value
        state["complexity_rules"] = rules
        state["complexity_note"] = note
        self.save(state)
        self._set_intent_meta("complexity", value)
        commits.commit_trails(self.cfg, [self.id], f"{self.id}: complexity {value}")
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
        reviews = state.setdefault("reviews", [])
        path = self.file("tech-review.md")
        written = len(ROUND_RE.findall(path.read_text(encoding="utf-8"))) if path.exists() else 0
        if written <= len(reviews):
            raise FactoryError(f"{self.id}: append round {len(reviews) + 1} to tech-review.md ('## Round {len(reviews) + 1} · …') "
                               "before recording it")
        if result == "question":
            self._check_round("question")
        digest = self.solution_digest()
        if result != "question" and state.get("last_review") == "fail" and state.get("reviewed_digest") == digest:
            raise FactoryError(f"{self.id}: the last review failed and intent.md, solution.md, plan.json and design/ are unchanged; "
                               "revise the solution before reviewing again (or record a question for the DEV)")
        state["last_review"] = result
        state["reviewed_digest"] = digest
        # max_review_rounds counts failed rounds in a row; a pass starts the count again
        state["review_rounds"] = state["review_rounds"] + 1 if result == "fail" else 0
        reviews.append({"round": len(reviews) + 1, "result": result, "at": now(), "note": note})
        self.save(state)
        if result != "question":  # a question escalates, and that transition commits the round
            commits.commit_trails(self.cfg, [self.id], f"{self.id}: Technical Review round {len(reviews)} {result}")
        cap = self.cfg.get("loop", "max_review_rounds")
        if result == "question":
            return self.advance("escalated", "ai", f"Technical Review question: {note}", internal=True)
        if result == "fail" and state["review_rounds"] >= cap:
            self.cap_round("design", "review-cap",
                           f"The automatic design review asked for changes {cap} time{'s' if cap != 1 else ''} in a "
                           "row, so the factory stopped instead of trying again. A person needs to decide how the "
                           "design goes on.",
                           "Read what the review asks for, under Technical detail below, then decide and answer with "
                           "your decision:\n\n"
                           "- (a) the review is right: say what the design must change, and design revises it;\n"
                           "- (b) the review is wrong: say why the design stands, and it is reviewed again with your answer.",
                           f"Last review: {note.strip() or '(no note)'}\n\nMust change before it can pass:\n\n"
                           + (escalations.must_change(path) or "(not stated in tech-review.md)"))
            return self.advance("escalated", "ai", f"Technical Review failed {cap} rounds: {note}", internal=True)
        return state

    # --- findings --------------------------------------------------------
    def findings(self) -> list[dict[str, Any]]:
        return read_json(self.file("findings.json"), [])

    def add_finding(self, severity: str, source: str, text: str) -> dict[str, Any]:
        return self.add_findings([(severity, source, text)])[0]

    def add_findings(self, given: list[tuple[str, str, str]]) -> list[dict[str, Any]]:
        """Add Findings, each a severity, a source and a text: all of them or, when one is refused, none."""
        for severity, source, text in given:
            if severity not in SEVERITIES:
                raise FactoryError(f"--severity must be one of {SEVERITIES}")
            if source not in SOURCES:
                raise FactoryError(f"--source must be one of {SOURCES}")
            if not text.strip():
                raise FactoryError("a Finding needs text")
        state = self.load()
        items = self.findings()
        added = [{"id": f"F-{n:03d}", "severity": severity, "source": source, "text": text.strip(),
                  "round": state["repair_rounds"] + 1, "cycle": cycle(state), "status": "open", "at": now()}
                 for n, (severity, source, text) in enumerate(given, len(items) + 1)]
        if added:
            write_json(self.file("findings.json"), [*items, *added])
        return added

    def resolve_finding(self, fid: str, note: str = "") -> dict[str, Any]:
        return self.resolve_findings([fid], note)[0]

    def resolve_findings(self, fids: list[str], note: str = "") -> list[dict[str, Any]]:
        items = self.findings()
        missing = [fid for fid in fids if fid not in {f["id"] for f in items}]
        if missing:
            raise FactoryError(f"{self.id}: no Finding {', '.join(missing)}")
        done = [f for f in items if f["id"] in fids]
        for item in done:
            item.update(status="resolved", resolved_at=now(), **({"resolution": note} if note else {}))
        write_json(self.file("findings.json"), items)
        return done

    def triage_finding(self, fid: str, verdict: str, route: str = "", group: str = "", note: str = "",
                       story: dict[str, str] | None = None) -> dict[str, Any]:
        """Record Triage of one Finding: whether it is real when checked at the cited line, and for a real one
        its root-cause group and route. The route sets the severity; the lens's own severity is not kept."""
        self._triaging()
        items = self.findings()
        item = self._triage(items, fid, verdict, route, group, note, story)
        write_json(self.file("findings.json"), items)
        return item

    def triage_findings(self, entries: Any) -> list[dict[str, Any]]:
        """Triage several Findings together (v2.30): all of them or, when one is refused, none. What an earlier Triage
        said of them is dropped first, so a whole group can get a new route."""
        self._triaging()
        if not isinstance(entries, list) or not entries or not all(isinstance(e, dict) for e in entries):
            raise FactoryError("the triage file must hold a JSON list with an object per Finding: "
                               f"{', '.join(TRIAGE_KEYS)}")
        ids = [e.get("id") for e in entries]
        for entry in entries:
            unknown = sorted(set(entry) - set(TRIAGE_KEYS))
            if unknown:
                raise FactoryError(f"{entry.get('id')}: unknown {', '.join(unknown)}; expected {', '.join(TRIAGE_KEYS)}")
            if not all(isinstance(v, str) for v in entry.values()):
                raise FactoryError(f"{entry.get('id')}: every value in the triage file is a string")
        twice = sorted({str(i) for i in ids if ids.count(i) > 1})
        if twice:
            raise FactoryError(f"{', '.join(twice)} is in the triage file more than once")
        items = self.findings()
        for item in items:
            if item["id"] in ids:
                for key in ("verdict", "route", "group", "story", "triage_note"):
                    item.pop(key, None)
        done, refused = [], []
        for e in entries:
            try:
                done.append(self._triage(items, e.get("id", ""), e.get("verdict", ""), e.get("route", ""),
                                         e.get("group", ""), e.get("note", ""),
                                         {k: e.get(k, "") for k in ("title", "app", "why", "ac", "evidence")}))
            except FactoryError as exc:
                refused.append(f"{e.get('id', '(no id)')}: {exc}")
        if refused:
            raise FactoryError("nothing was recorded; put these right in the file and run it again:\n  - "
                               + "\n  - ".join(refused))
        write_json(self.file("findings.json"), items)
        return done

    def _triaging(self) -> None:
        state = self.load()
        if state["state"] != "building":
            raise FactoryError(f"Triage happens in 'building' (state is '{state['state']}')")

    def _triage(self, items: list[dict[str, Any]], fid: str, verdict: str, route: str, group: str, note: str,
                story: dict[str, str] | None) -> dict[str, Any]:
        item = next((f for f in items if f["id"] == fid), None)
        if item is None:
            raise FactoryError(f"{self.id}: no Finding {fid}")
        group = group.strip()
        for stale in ("story", "triage_note"):  # a new Triage replaces the last one
            item.pop(stale, None)
        if verdict == "false":
            if item["source"] == "output-review":
                raise FactoryError("a reject reason is the DEV's decision and is never false; if it looks met "
                                   "already, route it intent-gap and ask the DEV")
            if route:
                raise FactoryError("a false Finding has no route: it isn't fixed, deferred or escalated")
            if not note.strip():
                raise FactoryError("a false Finding needs --note: why it isn't real at the cited line")
            item.update(verdict="false", route=None, group=None, triage_note=note.strip())
        elif verdict == "real":
            if route not in ROUTES or not group:
                raise FactoryError(f"a real Finding needs --route ({', '.join(ROUTES)}) and --group (its root cause)")
            others = {f["route"] for f in items if f.get("group") == group and f["id"] != fid and f.get("verdict") == "real"}
            if others and others != {route}:
                raise FactoryError(f"group {group!r} is routed {', '.join(sorted(others))}; one root cause has one route")
            given = {k: (v or "").strip() for k, v in (story or {}).items() if (v or "").strip()}
            holder = next((f for f in items if f.get("group") == group and f.get("story") and f["id"] != fid), None)
            if route == "defer" and holder and given:
                raise FactoryError(f"group {group!r} already has its candidate Story ({holder['id']}); one root cause, "
                                   "one Story: record this Finding with just --route defer --group")
            if route == "defer" and not holder:
                story = given
                if not all(story.get(k) for k in ("title", "app", "why", "ac", "evidence")):
                    raise FactoryError("a deferred Finding needs --title, --app, --why, --ac and --evidence: the "
                                       "candidate Story for the PO, and where the review found it")
                if story["why"] == item["text"] or CODE_REF_RE.search(story["why"]):  # v2.25: it goes to Jira
                    raise FactoryError("--why is for the PO: say in plain terms what can go wrong and for whom, not the "
                                       "Finding's own text, and without a file and line, which --evidence gives")
                if story["app"] not in {a["name"] for a in self.cfg.data.get("apps", [])}:
                    raise FactoryError(f"{story['app']!r} is not an App in factory.toml")
                where = EVIDENCE_RE.fullmatch(story["evidence"])
                in_suite = where and where.group(1) == WORKSPACE and where.group(2).startswith("tests/")
                if not (where and (where.group(1) in self.cfg.repos or in_suite) and safe_relative(where.group(2))):
                    raise FactoryError(f"--evidence must be <repo>/<path>:<line> in a configured repo, or "
                                       f"workspace/tests/<path>:<line> in the End-to-End Suite, "
                                       f"not {story['evidence']!r}")
                item["story"] = story
            item.update(verdict="real", route=route, group=group,
                        severity="advisory" if route == "defer" else "blocking")
            if note.strip():
                item["triage_note"] = note.strip()
        else:
            raise FactoryError("--verdict must be 'real' or 'false'")
        item["triaged_at"] = now()
        return item

    def _settle_escalation(self, state: dict[str, Any], to: str, note: str) -> None:
        """The DEV answered a Triage escalation: its Findings are resolved by that answer, and the escalation
        moves to the history in `escalations`."""
        escalation = state.pop("escalation")
        items = self.findings()
        for f in items:
            if f["id"] in escalation["findings"] and f["status"] == "open":
                f.update(status="resolved", resolved_at=now(), resolution=f"DEV: {note} " + (
                    "(the reject at Output Review)" if escalation.get("decided") else f"(asked: {escalation['ask']})"))
        write_json(self.file("findings.json"), items)
        state.setdefault("escalations", []).append({**escalation, "resolution": note, "resumed_to": to, "resolved_at": now()})

    # --- attachments -----------------------------------------------------
    def attachments(self) -> list[dict[str, Any]]:
        """The files the Source Issue attached, as intake saved them: kept out of git (ADR-0011), so source.md
        records each one's name, size and SHA-256, which tell whether a later copy is the same file."""
        self.load()
        folder = self.file("attachments")
        files = sorted(p for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []
        return [{"name": p.relative_to(folder).as_posix(), "size": p.stat().st_size,
                 "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in files]

    # --- escalations.md --------------------------------------------------
    def _check_round(self, kind: str, decided: bool = False) -> None:
        path = self.file(escalations.FILE)
        problems = escalations.round_problems(path, kind, decided)
        if problems:
            raise FactoryError(f"{self.id}: cannot escalate:\n  - " + "\n  - ".join(problems))
        current = escalations.open_round(path)
        warning = escalations.crowded_warning(f"round {current.n} of {escalations.FILE}", current.body)
        if warning:
            commits.WARNINGS.append(warning)

    def cap_round(self, stage: str, kind: str, what: str, ask: str, detail: str) -> int:
        """The round a cap forces: the helper writes it, as no AI chose to stop."""
        return escalations.append_round(self.file(escalations.FILE), self.id, self.load()["title"], today(), stage,
                                        kind, what, ask, detail, draft=True)

    def _legacy_round(self, state: dict[str, Any]) -> dict[str, str] | None:
        """For an Intent escalated before v2.3 (no open round in escalations.md), the round to write from what
        state.json recorded; None when the round is there."""
        if escalations.open_round(self.file(escalations.FILE)) is not None:
            return None
        last = next((h for h in reversed(state.get("history", [])) if h["to"] == "escalated"), {})
        return {"stage": escalations.STAGES.get(last.get("from", ""), "build"),
                "kind": f"{escalation_kind(state) or 'question'} {escalations.LEGACY}",
                "what": "This Intent stopped before escalations.md existed, so this round was written when the DEV "
                        f"answered. The factory recorded: {last.get('note') or '(no note)'}",
                "ask": state["escalation"]["ask"] if state.get("escalation")
                else waiting_on(None, state).removeprefix("DEV: ")}

    def _answer_escalation(self, state: dict[str, Any], legacy: dict[str, str] | None, note: str) -> None:
        """Append the DEV's answer to the open round of escalations.md, writing the legacy round first."""
        path = self.file(escalations.FILE)
        if legacy:
            escalations.append_round(path, self.id, state["title"], today(), legacy["stage"], legacy["kind"],
                                     legacy["what"], legacy["ask"])
        escalations.append_answer(path, gitutil.user_name(self.cfg.root), today(), note)

    def escalate_groups(self, groups: list[str], ask: str, decided: bool = False) -> dict[str, Any]:
        """Take the root-cause groups Triage routed to the DEV (intent gaps or a flawed Technical Solution) to
        'escalated' together, without spending Repair Rounds on what no fix can solve. `decided` (v2.25, ADR-0027):
        the DEV's reject already says what to change, so resuming to design needs no new answer."""
        groups, ask = list(dict.fromkeys(g.strip() for g in groups if g.strip())), ask.strip()  # each group once
        if not groups:
            raise FactoryError("finding escalate needs --group (repeat it to escalate several groups together)")
        if not ask:
            raise FactoryError("finding escalate needs --ask: the question for the DEV, with options (an intent gap), "
                               "what the reject changes (--decided), or what in the Technical Solution doesn't work and what to redo (a bad plan)")
        if len(ask) > escalations.ASK_LIMIT or "\n" in ask:  # refused since v2.30: a warning came after the commit
            raise FactoryError(f"--ask is {len(ask)} characters: status shows it on one line, so keep it to one short "
                               f"line of at most {escalations.ASK_LIMIT}; the detail belongs in the round")
        state = self.load()
        if state["state"] != "building":
            raise FactoryError(f"{self.id}: Triage escalates from 'building'; the Intent is not in 'building' "
                               f"(it is '{state['state']}')")
        pending: list[dict[str, Any]] = []
        routes: list[str] = []
        for group in groups:
            members = [f for f in self.findings() if f.get("group") == group and f.get("verdict") == "real"]
            if not members:
                raise FactoryError(f"{self.id}: no group {group!r} of real Findings (finding triage … --group)")
            route = members[0]["route"]
            if route not in ESCALATING_ROUTES:
                raise FactoryError(f"{self.id}: group {group!r} is routed {route}; only {' and '.join(ESCALATING_ROUTES)} "
                                   "go to the DEV (a patch is fixed in a Repair Round, a defer goes to the Review Pack)")
            open_members = [f for f in members if f["status"] == "open"]
            if not open_members:
                raise FactoryError(f"{self.id}: group {group!r} has no open real Finding to escalate")
            pending += open_members
            routes.append(route)
        route = "bad-plan" if "bad-plan" in routes else "intent-gap"  # a flawed solution outweighs a question
        note = f"Triage {', '.join(f'{g} ({r})' for g, r in zip(groups, routes))}: {ask}; " + \
            "; ".join(f"{f['id']} {f['text'][:120]}" for f in pending)
        if decided:
            other = [f["id"] for f in pending if f["source"] != "output-review"]
            if other:
                raise FactoryError(f"{self.id}: --decided is for the DEV's reject reasons, and {', '.join(other)} "
                                   "came from elsewhere: escalate without it, and ask the DEV")
            left = sorted({f["group"] for f in self.findings() if f.get("verdict") == "real" and f["status"] == "open"
                           and f.get("route") in ESCALATING_ROUTES and f["group"] not in groups})
            if left:
                raise FactoryError(f"{self.id}: {', '.join(left)} also needs the DEV: escalate every group together, "
                                   "without --decided when one of them is still a question")
        self._check_round(route, decided)
        escalation = {"groups": groups, "route": route, "ask": ask,
                      "findings": [f["id"] for f in pending], "at": now()}
        if decided:
            escalation["decided"] = "; ".join(f["text"] for f in pending)
        return self.advance("escalated", "ai", note, internal=True, record={"escalation": escalation})

    def open_blocking(self) -> list[dict[str, Any]]:
        """Open Blocking Findings; one Triage found false at its cited line doesn't block."""
        return [f for f in self.findings()
                if f["severity"] == "blocking" and f["status"] == "open" and f.get("verdict") != "false"]

    # --- verdict ---------------------------------------------------------
    def verdict(self, result: str, reason: str, by_name: str) -> dict[str, Any]:
        state = self.load()
        if state["state"] != "in-review":
            raise FactoryError(f"a Verdict is given in 'in-review' (state is '{state['state']}')")
        if result == "accept":
            from . import proof
            failed = proof.report(self)["failed"] if self.file(proof.FILE).exists() else []
            if failed and not reason.strip():
                raise FactoryError(f"{self.id}: the Proof of {', '.join(failed)} failed: reject, or accept with --note "
                                   "saying why it is accepted all the same")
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

    def solution_digest(self, with_intent: bool = True) -> str:
        """Hash of what Technical Review looks at: intent.md (v2.14), solution.md, plan.json and every file in
        design/. `with_intent=False`: the digest before v2.14, which a review recorded before the upgrade holds."""
        h = hashlib.sha256()
        files = ([self.file("intent.md")] if with_intent else []) + [self.file("solution.md"), self.file("plan.json")]
        design = self.file("design")
        files += sorted(p for p in design.rglob("*") if p.is_file()) if design.is_dir() else []
        for path in files:
            if path.is_file():
                h.update(str(path.relative_to(self.dir)).encode() + b"\0" + path.read_bytes() + b"\0")
        return h.hexdigest()

    def reviewed_unchanged(self, state: dict[str, Any]) -> bool:
        """The last review's digest still matches, with intent.md (v2.14) or, for a review recorded before v2.14,
        without it."""
        return state.get("reviewed_digest") in (self.solution_digest(), self.solution_digest(with_intent=False))

    def changed_since_review(self, state: dict[str, Any]) -> bool:
        return bool(state.get("reviewed_digest")) and not self.reviewed_unchanged(state)

    def plan_fingerprint(self) -> str:
        """Hash of the approved plan, Development Tasks included, ignoring each task's progress."""
        plan = dict(self.plan())
        if isinstance(plan.get("tasks"), list):
            plan["tasks"] = [{k: v for k, v in t.items() if k != "status"} if isinstance(t, dict) else t
                             for t in plan["tasks"]]
        return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()

    def content_fingerprint(self) -> dict[str, str]:
        """A hash per part of the content the DEV approves with the Technical Solution, so build can't
        change what was approved: intent.md's Goal, acceptance criteria, Edge-Case Matrix and Out of scope,
        solution.md's Boundaries and Test levels, and every file in design/. Line endings and surrounding blank lines don't count."""
        def digest(data: str | bytes | None) -> str:
            raw = (data or "").encode() if not isinstance(data, bytes) else data
            return hashlib.sha256(raw.replace(b"\r\n", b"\n").strip(b"\n")).hexdigest()
        parts: dict[str, str] = {}
        for name, headings in LOCKED_SECTIONS.items():
            path = self.file(name)
            text = path.read_text(encoding="utf-8").replace("\r\n", "\n") if path.exists() else ""
            for heading in headings:
                parts[f"{name} {heading}"] = digest(_section(text, heading))
            for heading in LOCKED_WHEN_PRESENT.get(name, ()):
                body = _section(text, heading)
                if body is not None:  # an Intent approved before the section existed keeps its fingerprint
                    parts[f"{name} {heading}"] = digest(body)
        design = self.file("design")
        for path in sorted(p for p in design.rglob("*") if p.is_file()) if design.is_dir() else []:
            parts[path.relative_to(self.dir).as_posix()] = digest(path.read_bytes())  # byte for byte
        return parts

    def locked_changes(self, state: dict[str, Any]) -> list[str]:
        """The approved parts that changed since approval. None while no approved content is locked: before the
        first approval, for older Intents, and while the DEV has the design redone (back in solution-proposed)."""
        approved = state.get("content_fingerprint")
        if not approved or not self.content_locked(state):
            return []
        now_parts = self.content_fingerprint()
        return sorted(p for p in set(approved) | set(now_parts) if approved.get(p) != now_parts.get(p))

    @staticmethod
    def content_locked(state: dict[str, Any]) -> bool:
        if state["state"] == "escalated":
            came_from = next((h["from"] for h in reversed(state["history"]) if h["to"] == "escalated"), None)
            return came_from == "building"
        return state["state"] in LOCKED_STATES

    def unchecked_specs(self) -> list[str]:
        """Design API specs plan check can't parse (not JSON); the api-spec gate checks them in the repo."""
        api_dir = self.file("design") / "api"
        out = []
        for repo_dir in sorted(p for p in api_dir.iterdir() if p.is_dir()) if api_dir.is_dir() else []:
            for spec in self.cfg.api_specs(repo_dir.name):
                target = repo_dir / Path(spec).name
                if target.is_file() and target.suffix != ".json":
                    out.append(target.relative_to(self.dir).as_posix())
        return out

    def plan_problems(self) -> list[str]:
        try:
            plan = self.plan()
        except FactoryError as exc:
            return [str(exc)]
        problems: list[str] = []
        if not isinstance(plan, dict):
            return ["plan.json must be an object"]
        unknown = set(plan) - {"repos", "dependency_changes", "read_overrides", "tasks", "apps", WORKSPACE}
        problems += [f"unknown plan.json key '{k}'" for k in sorted(unknown)]
        from . import backfill as bf
        state = self.load()
        problems += bf.plan_problems(self, plan, state)
        repos = plan.get("repos", [] if bf.is_backfill(state) else None)
        if not isinstance(repos, list) or not (repos or bf.is_backfill(state)):
            return problems + ["plan.json 'repos' must list at least one repo"]
        names = []
        for entry in repos:
            name = entry.get("name") if isinstance(entry, dict) else None
            if name == WORKSPACE:
                problems.append("the workspace is not a plan repo: give its suite paths as plan.json "
                                "'workspace': {\"paths\": [...]}")
                continue
            if name not in self.cfg.repos:
                problems.append(f"plan repo {name!r} is not configured in factory.toml")
                continue
            names.append(name)
            paths = entry.get("paths")
            if not (isinstance(paths, list) and paths and all(isinstance(p, str) and safe_relative(p) for p in paths)):
                problems.append(f"plan repo '{name}' needs 'paths': relative globs inside the repo")
        overrides = {o.get("repo"): o for o in plan.get("read_overrides", []) if isinstance(o, dict)}
        for name in overrides:
            if name not in names or self.cfg.repo(name)["mode"] != "read":
                problems.append(f"read_overrides names {name!r}, which is not a read repo in the plan")
        rules = self.cfg.gate_rules()
        for name in names:
            if self.cfg.repo(name)["mode"] == "read":
                o = overrides.get(name)
                if not o or o.get("approved_by_dev") is not True or not o.get("reason"):
                    problems.append(f"'{name}' is a read repo: it needs a read_overrides entry with a reason and approved_by_dev = true")
                lacking = missing_gate_kinds(self.cfg.repo(name), rules)
                if lacking:
                    problems.append(f"{name} has no gate of kind {', '.join(lacking)}, so a change to it could never pass the Quality "
                                    "Gate: run /factory init, which offers to set up its gates")
        from . import e2e  # e2e reads the trail; imported here, not at the top, to keep the import order one-way
        problems += e2e.workspace_problems(self, plan)
        suite = [WORKSPACE] if WORKSPACE in plan else []
        manifests = set(self.cfg.gate_rules()["dependency_manifests"])
        for dep in plan.get("dependency_changes", []):
            if not (isinstance(dep, dict) and dep.get("repo") in names + suite and dep.get("file") and dep.get("reason")):
                problems.append(f"dependency_changes entry needs repo (in plan), file and reason: {dep!r}")
            elif Path(dep["file"]).name not in manifests:
                problems.append(f"dependency_changes file {dep['file']!r} is not a dependency manifest {sorted(manifests)}")
        paths_of = {e["name"]: e.get("paths", []) for e in repos if isinstance(e, dict) and e.get("name") in names}
        api_dir = self.file("design") / "api"
        for repo_dir in sorted(p for p in api_dir.iterdir() if p.is_dir() and any(f.is_file() for f in p.rglob("*"))) if api_dir.is_dir() else []:
            specs = self.cfg.api_specs(repo_dir.name)
            if repo_dir.name not in names or not specs:
                problems.append(f"design/api/{repo_dir.name}/ needs a plan repo with an api_spec in factory.toml")
                continue
            named = {Path(s).name for s in specs}
            for f in sorted(p for p in repo_dir.rglob("*") if p.is_file()):
                if f.relative_to(repo_dir).as_posix() not in named:
                    problems.append(f"design/api/{repo_dir.name}/{f.relative_to(repo_dir).as_posix()} must be named "
                                    + " or ".join(sorted(named)) + ", the file name of "
                                    + ("its api_spec " if len(specs) == 1 else "one of its api_spec files ")
                                    + ", ".join(repr(s) for s in specs))
            for spec in specs:
                if not path_matches(spec, paths_of.get(repo_dir.name, [])):
                    problems.append(f"plan paths for {repo_dir.name} must include its api_spec {spec!r}")
            for f in sorted(p for p in repo_dir.rglob("*.json") if p.is_file()):
                try:
                    json.loads(f.read_text(encoding="utf-8"))
                except UnicodeDecodeError:
                    problems.append(f"{f.relative_to(self.dir).as_posix()} is not valid JSON (not UTF-8 text)")
                except json.JSONDecodeError as exc:
                    problems.append(f"{f.relative_to(self.dir).as_posix()} is not valid JSON "
                                    f"(line {exc.lineno}, column {exc.colno}: {exc.msg})")
        if not plan.get("tasks"):
            problems.append("plan.json needs the Development Tasks: design writes them, and the DEV approves them "
                            "with the Technical Solution")
        acs = parent_acs(self)
        tested = bf.unit_only_acs(self) if state.get("backfill") else set()
        return problems + task_problems(plan.get("tasks", []), names + suite, acs, tested) + diagram_problems(self) \
               + mapping_problems(self) + e2e.level_problems(self, plan)


# The diagram kinds of a Technical Solution and their file prefixes. Scope says where a diagram lives in the Technical
# Record: "intent" diagrams only on the Intent's page (a sequence diagram tied to an API method also on that path's
# page); "subject" is the entity in state-<entity>.mmd, or the business flow in dataflow-<flow>.mmd (v2.6), the
# current one on 4.2 of the SDS; "app" is the whole
# App's diagram, named for the App, and the current one on 4.2 or 4.3 of the SDS.
# "data model" (data-<APP>.mmd) is the name the ER diagram had before v2.1, still read in older trails.
DIAGRAM_KINDS = {
    "sequence": {"prefix": "sequence-", "scope": "intent"},
    "activity": {"prefix": "activity-", "scope": "intent"},
    "state": {"prefix": "state-", "scope": "subject"},
    "data flow": {"prefix": "dataflow-", "scope": "subject"},
    "component": {"prefix": "component-", "scope": "app"},
    "er": {"prefix": "er-", "scope": "app"},
    "data model": {"prefix": "data-", "scope": "app", "same_as": "er"},
}
HTTP_METHODS = ("GET", "PUT", "POST", "DELETE", "OPTIONS", "HEAD", "PATCH", "TRACE")
API_CELL_RE = re.compile(r"^(\S+)\s+([A-Za-z]+)\s+(/\S*)$")
NO_API = {"", "-", "–", "—", "none", "n/a"}


def diagram_kind(name: str) -> tuple[str, str]:
    """(kind, subject) of a diagram file name, with 'data model' read as 'er'; ("", "") when no kind matches."""
    for kind, info in DIAGRAM_KINDS.items():
        if name.startswith(info["prefix"]) and name.endswith(".mmd"):
            return info.get("same_as", kind), name[len(info["prefix"]):-len(".mmd")]
    return "", ""


def _first_statement(text: str) -> str:
    """The first line of a Mermaid file that isn't blank, a %% comment or front matter."""
    lines = text.replace("\r\n", "\n").split("\n")
    i = 0
    if lines and lines[0].strip() == "---":
        i = next((n for n in range(1, len(lines)) if lines[n].strip() == "---"), len(lines)) + 1
    return next((ln.strip() for ln in lines[i:] if ln.strip() and not ln.strip().startswith("%%")), "")


def diagram_problems(t: Trail) -> list[str]:
    """The diagrams listed under '## Diagrams' in solution.md are exactly the .mmd files in design/, each named for
    its type. A whole-App diagram is named for an App and has a What changed list in design/changes.md; an ER diagram
    is a Mermaid erDiagram; a diagram tied to an API method is a sequence diagram of a method in that repo's spec.
    Whether a diagram was required is for Technical Review, not the helper."""
    design = t.file("design")
    files = {f"design/{p.name}" for p in design.glob("*.mmd")} if design.is_dir() else set()
    rows = section_table(t.file("solution.md"), "Diagrams", ("file",)) or []
    if rows and "type" not in rows[0]:
        return ["the Diagrams table in solution.md needs a Type column"]
    listed = {(r["_first"] if r["_first"].startswith("design/") else f"design/{r['_first']}"): r for r in rows}
    problems: list[str] = []
    changes = _changes_sections(design / "changes.md")
    apps = {a["name"] for a in t.cfg.apps}
    for name, row in listed.items():
        kind = row["type"].lower()
        if name not in files:
            problems.append(f"{name} is listed under Diagrams but missing from the trail")
        info = DIAGRAM_KINDS.get(kind)
        if info is None:
            problems.append(f"{name} has type {kind!r}; the types are {', '.join(k for k in DIAGRAM_KINDS if k != 'data model')}")
            continue
        file = Path(name).name
        if not file.startswith(info["prefix"]):
            problems.append(f"{name} is a {kind} diagram, so its file name starts with '{info['prefix']}'")
            continue
        subject = file[len(info["prefix"]):-len(".mmd")]
        if info["scope"] == "app":
            if subject not in apps:
                problems.append(f"{name} is the whole App's {kind} diagram, so it is named for an App in factory.toml "
                                f"({info['prefix']}<APP>.mmd), not {subject!r}")
            if not changes.get(file):
                problems.append(f"{name} needs its What changed list under '## {file}' in design/changes.md: what this "
                                "Intent added, changed or removed in the whole App's diagram")
        if info.get("same_as", kind) == "er" and name in files:
            entities = erd.parse((design / file).read_text(encoding="utf-8"))
            if entities is None:
                problems.append(f"{name} is an ER diagram, so it must be a Mermaid erDiagram")
            elif bare := sorted(e for e, attrs in entities.items() if not attrs):
                problems.append(f"{name}: the entit{'ies' if len(bare) > 1 else 'y'} {', '.join(bare)} "
                                f"ha{'ve' if len(bare) > 1 else 's'} no attributes: list every column, with its type, "
                                "key and meaning, as the App's table and field dictionary")
            else:  # v2.16: each table's type and description, for the SDS's Data Dictionary (4.4)
                problems += erd.table_problems(name, (design / file).read_text(encoding="utf-8"))
        if kind == "data flow" and name in files:
            problems += dfd.problems(name, (design / file).read_text(encoding="utf-8"))
        api = row.get("api", "").strip("` ")
        if api.lower() not in NO_API:
            problems += _api_cell_problems(t, name, kind, api)
    problems += [f"{name} is not listed under '## Diagrams' in solution.md" for name in sorted(files - set(listed))]
    for name in sorted(files):
        problems += semicolon_problems(name, (design / Path(name).name).read_text(encoding="utf-8"))
    return problems


def semicolon_problems(name: str, text: str) -> list[str]:
    """In a sequence or state diagram, a ';' in the text after ':' ends the Mermaid statement, so the rest of the
    line breaks the diagram (v2.5). A ';' inside quotes is text."""
    kind = _first_statement(text)
    if not (kind.startswith("sequenceDiagram") or kind.startswith("stateDiagram")):
        return []
    out = []
    for n, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        if line.strip().startswith("%%") or ":" not in line:
            continue
        after = re.sub(r'"[^"]*"', "", line.split(":", 1)[1])
        if re.search(r";\s*\S", after):
            out.append(f"{name} line {n}: ';' ends a Mermaid statement, so the text after it breaks the diagram: "
                       "write ',' or 'then' instead")
    return out


def _changes_sections(path: Path) -> dict[str, str]:
    text = without_history(path.read_text(encoding="utf-8")) if path.is_file() else ""
    return {m.group(1).strip("` "): m.group(2).strip()
            for m in re.finditer(r"^##\s+(.+?)\s*$(.*?)(?=^##\s|\Z)", text, re.M | re.S)}


def _api_cell_problems(t: Trail, name: str, kind: str, api: str) -> list[str]:
    if kind != "sequence":
        return [f"{name} is a {kind} diagram; only a sequence diagram is tied to an API method"]
    return _method_problems(t, name, api, needs_spec=True)


def _method_problems(t: Trail, name: str, api: str, needs_spec: bool) -> list[str]:
    """The API cell `api` names a method of a repo, and one in its spec when the repo has an api_spec (`needs_spec`:
    it must have one)."""
    from . import openapi  # only here: openapi is used for this one check
    m = API_CELL_RE.match(api)
    if not m:
        return [f"{name}: the API column is '<repo> <METHOD> <path>', such as 'pay-api POST /payments', not {api!r}"]
    repo, method, path = m.group(1), m.group(2).upper(), m.group(3)
    specs = t.cfg.api_specs(repo)
    if repo not in t.cfg.repos:
        return [f"{name}: {repo!r} is not a repo {'with an api_spec ' if needs_spec else ''}in factory.toml"]
    if needs_spec and not specs:
        return [f"{name}: {repo!r} is not a repo with an api_spec in factory.toml"]
    if method not in HTTP_METHODS:
        return [f"{name}: {method!r} is not an HTTP method"]
    if not specs:
        return []  # a repo without a spec: there is nothing to check the method against
    looked: list[str] = []
    for spec in specs:  # v2.21: the method may be in any of the repo's spec files
        copy = t.file("design") / "api" / repo / Path(spec).name
        source = copy if copy.is_file() else t.cfg.repo_path(repo) / spec
        if not source.is_file():
            continue
        paths = openapi.parse(source.read_text(encoding="utf-8"), spec).paths
        if paths is None:
            return []  # a spec the helper can't read: Technical Review checks the method
        if method.lower() in (paths.get(path).methods if path in paths else {}):
            return []
        looked.append(("this Intent's copy of " if copy.is_file() else "") + f"{repo}'s {spec}")
    if not looked:
        return [f"{name}: {repo} has no {' or '.join(specs)} to check {method} {path} against"]
    return [f"{name}: {method} {path} is not in {' or '.join(looked)}"]


def api_key(api: str) -> str:
    """'<repo> <METHOD> <path>' with the method upper case, or "" when the cell isn't one."""
    m = API_CELL_RE.match(api.strip("` "))
    return f"{m.group(1)} {m.group(2).upper()} {m.group(3)}" if m else ""


def field_mappings(t: Trail) -> dict[str, str]:
    """File name → '<repo> <METHOD> <path>' for each Field Mapping listed under '## Field Mappings' in solution.md."""
    rows = section_table(t.file("solution.md"), "Field Mappings", ("file",)) or []
    return {Path(r["_first"]).name: api_key(r.get("api", "")) for r in rows}


def app_er(t: Trail, app: str) -> dict[str, set[str]] | None:
    """The App's ER diagram as entity → attributes (lower case): this Intent's er-<APP>.mmd, else the current one in
    the App's SDS. None: it has none."""
    design = t.file("design")
    for name in (f"er-{app}.mmd", f"data-{app}.mmd"):
        if (design / name).is_file():
            entities = erd.parse((design / name).read_text(encoding="utf-8"))
            return erd.columns(entities) if entities is not None else None
    from . import techrecord  # techrecord builds on this module
    current = (techrecord.load_ledger(t.cfg, app, skip=t.id)["current"].get("er") or {}).get("text")
    entities = erd.parse(current) if current else None
    return erd.columns(entities) if entities is not None else None


def mapping_problems(t: Trail) -> list[str]:
    """The Field Mappings listed under '## Field Mappings' in solution.md are exactly the mapping-*.md files in
    design/. Each names one method, a method of its repo's spec when the repo has one, and maps each field to a column
    of the App's ER diagram, or says it is computed or external. Whether a mapping was required is for Technical
    Review."""
    design = t.file("design")
    files = {f"design/{p.name}" for p in design.glob("mapping-*.md")} if design.is_dir() else set()
    rows = section_table(t.file("solution.md"), "Field Mappings", ("file",)) or []
    if rows and "api" not in rows[0]:
        return ["the Field Mappings table in solution.md needs an API column"]
    listed = {(r["_first"] if r["_first"].startswith("design/") else f"design/{r['_first']}"): r for r in rows}
    problems: list[str] = []
    seen: dict[str, str] = {}
    acs = parent_acs(t)
    for name, row in listed.items():
        if not (Path(name).name.startswith("mapping-") and name.endswith(".md")):
            problems.append(f"{name} is a Field Mapping, so its file is named mapping-<name>.md")
            continue
        if name not in files:
            problems.append(f"{name} is listed under Field Mappings but missing from the trail")
        api = row.get("api", "").strip("` ")
        method = _method_problems(t, name, api, needs_spec=False)
        problems += method
        if method:
            continue
        key = api_key(api)
        if key in seen:
            problems.append(f"{seen[key]} and {name} map the same method ({key}): write one Field Mapping per method")
            continue
        seen[key] = name
        if name not in files:
            continue
        found = mapping.rows(without_history((design / Path(name).name).read_text(encoding="utf-8")))
        if found is None:
            problems.append(f"{name} needs a table whose first column is Field: | Field | Column | Rule | AC |")
            continue
        app = t.cfg.app_of(key.split()[0])
        problems += mapping.row_problems(name, found, app_er(t, app), app, acs)
    problems += [f"{name} is not listed under '## Field Mappings' in solution.md" for name in sorted(files - set(listed))]
    return problems


def coverage_problems(t: Trail, changes: dict[str, list[str]]) -> list[str]:
    """coverage.json maps every EC-n to at least one test: in a plan repo, in a file the repo tracks or the
    Intent adds, whose text contains the test's name. `changes` are the changed files per plan repo."""
    rows, problems = _parse_matrix(t)
    if problems:
        return problems
    cover = read_json(t.file("coverage.json"))
    if cover is None:
        return ["coverage.json is missing: build maps each Edge-Case Matrix row to the test that covers it"]
    if not isinstance(cover, dict):
        return ["coverage.json must map each EC-n to a list of {repo, file, test}"]
    plan = t.plan()
    plan_repos = {r["name"] for r in plan.get("repos", [])} | ({WORKSPACE} if WORKSPACE in plan else set())
    backfill = bool(t.load().get("backfill"))
    for ec in [r["ec"] for r in rows]:
        entries = cover.get(ec)
        if not entries:
            problems.append(f"{ec} has no test in coverage.json")
            continue
        for entry in entries if isinstance(entries, list) else [entries]:
            problem = _coverage_entry_problem(t, entry, plan_repos, changes, backfill)
            if problem:
                problems.append(f"{ec}: {problem}")
    return problems


def _coverage_entry_problem(t: Trail, entry: Any, plan_repos: set[str], changes: dict[str, list[str]],
                            backfill: bool = False) -> str:
    """What's wrong with one {repo, file, test} entry of coverage.json, or "" when it names a real test. A Test
    Backfill (v2.13) may name a unit test that already exists in an App repo outside its plan, on its Base Branch."""
    if not (isinstance(entry, dict) and all(entry.get(k) for k in ("repo", "file", "test"))):
        return f"each entry needs repo, file and test: {entry!r}"
    repo, rel, test = entry["repo"], entry["file"], entry["test"]
    if backfill and repo != WORKSPACE and repo not in plan_repos and safe_relative(rel):
        from . import backfill as bf
        return bf.existing_test_problem(t.cfg, repo, rel, test)
    if repo not in plan_repos:
        return f"{repo} is not a plan repo" + (" (plan.json has no 'workspace' entry)" if repo == WORKSPACE else "")
    root = repo_root(t.cfg, repo)
    if repo == WORKSPACE and not str(rel).startswith("tests/"):
        return f"workspace/{rel} is not under tests/, where the End-to-End Suite lives"
    path = root / rel
    in_repo = rel in changes.get(repo, []) or gitutil.ok(root, "ls-files", "--error-unmatch", "--", rel)
    if not (safe_relative(rel) and in_repo and path.is_file()):
        return f"{repo}/{rel} is not in the repo"
    if not re.search(r"(?<!\w)" + re.escape(test) + r"(?!\w)", path.read_text(encoding="utf-8", errors="replace")):
        return f"{test!r} is not in {repo}/{rel}"  # a whole name: test_run isn't test_run_twice
    return ""


def read_at(t: Trail) -> dict[str, str]:
    """repo -> the commit design read it at, from the '## Read at' table of impact.md."""
    rows = section_table(t.file("impact.md"), "Read at", ("repo",))
    if rows is None:
        raise FactoryError(f"{t.id}: impact.md has no '## Read at' table (| Repo | Commit |); "
                           "design records the commit it read each repo at")
    return {r["_first"]: r.get("commit", "") for r in rows}


def cites(text: str, repo: str, path: str) -> bool:
    """`path` of `repo` is cited in `text`, as `repo/path` or as the bare path (never inside a longer path)."""
    return re.search(r"(?<![\w./-])(?:" + re.escape(repo) + "/)?" + re.escape(path) + r"(?![\w/-])", text) is not None


# plan.json, coverage.json and Development Tasks name the Factory Workspace's own End-to-End Suite this way (v2.12).
WORKSPACE = "workspace"


def repo_root(cfg: Config, repo: str) -> Path:
    """Where a plan repo's files are: an App repo's clone, or the workspace itself for its End-to-End Suite."""
    return cfg.root if repo == WORKSPACE else cfg.repo_path(repo)


TASK_STATUSES = ("todo", "done")
TASK_ID_RE = re.compile(r"DT-\d+")


def task_problems(tasks: Any, repos: list[str], acs: list[str], tested: set[str] | None = None) -> list[str]:
    """Development Tasks: each names its repos, files and action, and serves acceptance criteria; together
    they serve every AC-n, except `tested`: a Test Backfill's AC-n whose rows existing unit tests already prove
    (v2.13.1). An empty list is allowed here; 'solution-proposed' requires tasks."""
    if not isinstance(tasks, list):
        return ["plan.json 'tasks' must be a list"]
    problems: list[str] = []
    ids: set[str] = set()
    served: set[str] = set()
    for task in tasks:
        if not (isinstance(task, dict) and task.get("id") and task.get("title")):
            problems.append(f"each Development Task needs id and title: {task!r}")
            continue
        tid = task["id"]
        if not TASK_ID_RE.fullmatch(str(tid)):
            problems.append(f"Development Task id {tid!r} must be DT-<n>")
        if tid in ids:
            problems.append(f"duplicate Development Task id {tid}")
        ids.add(tid)
        task_repos = task.get("repos")
        if not (isinstance(task_repos, list) and task_repos):
            problems.append(f"Development Task {tid} needs repos")
        else:
            bad = [r for r in task_repos if r not in repos]
            if bad:
                problems.append(f"Development Task {tid} names repos outside the plan: {bad}")
        files = task.get("files")
        if not (isinstance(files, list) and files and all(isinstance(f, str) and safe_relative(f) for f in files)):
            problems.append(f"Development Task {tid} needs files: the paths it changes, relative to its repo")
        if not str(task.get("action", "")).strip():
            problems.append(f"Development Task {tid} needs an action")
        if task.get("status", "todo") not in TASK_STATUSES:
            problems.append(f"Development Task {tid} status {task.get('status')!r} must be todo or done")
        serves = task.get("serves")
        if not (isinstance(serves, list) and serves):
            problems.append(f"Development Task {tid} needs serves: the AC-n it implements")
            continue
        problems += [f"Development Task {tid} serves {a}, which is not an acceptance criterion" for a in serves if a not in acs]
        served |= set(serves)
    if tasks:
        problems += [f"{a} is not served by any Development Task" for a in acs if a not in served | (tested or set())]
    return problems


# What the DEV approves with the Technical Solution, besides plan.json and design/ (see content_fingerprint).
LOCKED_SECTIONS = {"intent.md": ("Goal", "Acceptance criteria", "Edge-Case Matrix", "Out of scope"),
                   "solution.md": ("Boundaries",)}
LOCKED_WHEN_PRESENT = {"solution.md": ("Test levels",)}  # v2.12: approved with the solution, where it has one
LOCKED_STATES = ("solution-approved", "building", "gate-passed", "in-review", "accepted", "merged", "published")
LOCKED_CHANGE = "{part} changed after the DEV approved it"
CONFLICT_RE = re.compile(r"^(<{7}|={7}|>{7})( |$)", re.M)


def read_state(cfg: Config, path: Path) -> dict[str, Any] | None:
    """state.json, refused when a git merge left conflict markers in it (two clones advanced one Intent)."""
    if path.exists() and CONFLICT_RE.search(path.read_text(encoding="utf-8")):
        rel = path.relative_to(cfg.root).as_posix()
        raise FactoryError(f"{rel} has git conflict markers: two clones advanced this Intent. Resolve the "
                           "conflict in git (keep the history of the clone that should go on), then run again")
    return read_json(path)


# --- guards ---------------------------------------------------------------
Guard = Callable[[Trail, dict, str], list[str]]


def _needs(*files: str) -> Guard:
    def guard(t: Trail, state: dict, by: str) -> list[str]:
        return [f"{name} is missing" for name in files if not t.file(name).exists()]
    return guard


def checklist_items(text: str, bug: bool = False) -> dict[str, str]:
    """Item number -> name, from the checklist's table rows whose first cell is a number, and for a Bug also
    those numbered B1, B2, … (v2.8)."""
    items = {}
    for row in text.splitlines():
        cells = [c.strip() for c in row.strip().strip("|").split("|")] if row.strip().startswith("|") else []
        if len(cells) >= 2 and (cells[0].isdigit() or (bug and BUG_ITEM_RE.fullmatch(cells[0]))):
            items[cells[0]] = cells[1]
    return items


def readiness_problems(text: str, required: dict[str, str] | None = None, bug: bool = False) -> list[str]:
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
        if bug and status == "N/A" and any(k in item.lower() for k in NO_NA_BUG_ITEMS):
            problems.append(f"'{item}' may not be N/A for a Bug: name the Story whose testing found it, or ask QA")
    if not seen:
        problems.append("readiness.md has no Definition of Ready table with statuses")
    for number, name in (required or {}).items():
        if number not in rated:
            problems.append(f"Definition of Ready item '{number} {name}' has no status")
    return problems


def _readiness(t: "Trail", state: dict) -> list[str]:
    bug = state.get("kind") == "bug"
    required = checklist_items(t.cfg.checklist.read_text(encoding="utf-8"), bug) if t.cfg.checklist.is_file() else {}
    return readiness_problems(without_history(t.file("readiness.md").read_text(encoding="utf-8")), required, bug)


def _verified(t: Trail, state: dict, by: str) -> list[str]:
    missing = _needs("source.md", "intent.md", "readiness.md")(t, state, by)
    if missing:
        return missing
    return _readiness(t, state) + matrix_problems(t) + bug_matrix_problems(t, state) + service_request_problems(t)


SR_RE = re.compile(r"^SR-\d+$")


def service_request(t: "Trail") -> dict[str, str]:
    """The Intent's Service Request and squad from intent.md's front matter (v2.16, ADR-0019): sr, sr_title, sr_url
    and squad, each "" when absent. A Child Intent takes its parent's where its own has none."""
    meta, _ = frontmatter.parse(t.file("intent.md").read_text(encoding="utf-8")) if t.file("intent.md").is_file() \
        else ({}, "")
    out = {k: str(meta.get(k, "")).strip() for k in ("sr", "sr_title", "sr_url", "squad")}
    parent = t.load().get("parent") if t.file("state.json").is_file() else None
    if parent and not out["sr"]:
        inherited = service_request(Trail(t.cfg, parent))
        out = {k: out[k] or inherited[k] for k in out}
    return out


def service_request_problems(t: "Trail") -> list[str]:
    path = t.file("intent.md")
    meta, _ = frontmatter.parse(path.read_text(encoding="utf-8")) if path.is_file() else ({}, "")
    sr = str(meta.get("sr", "")).strip()
    if sr and not SR_RE.match(sr):
        return [f"intent.md: sr {sr!r} is a Service Request number, SR- and digits, such as SR-1042"]
    url = str(meta.get("sr_url", "")).strip()
    if url and not url.startswith(("https://", "http://")):
        return [f"intent.md: sr_url {url!r} must be a link"]
    return []


def _needs_enrichment(t: Trail, state: dict, by: str) -> list[str]:
    missing = _needs("source.md", "readiness.md", "questions.md")(t, state, by)
    if missing:
        return missing
    if not _readiness(t, state):
        return ["readiness.md has no gaps; move to 'verified' instead"]
    return []


def _analysed(t: Trail, state: dict, by: str) -> list[str]:
    problems = [] if state["complexity"] == "simple" else ["complexity must be 'simple' (run intent set --complexity)"]
    if t.file("breakdown.md").exists():
        problems.append("a Simple Intent has no breakdown.md; delete it (or set --complexity complicated)")
    return problems + _needs("impact.md")(t, state, by)


def _broken_down(t: Trail, state: dict, by: str) -> list[str]:
    problems = [] if state["complexity"] == "complicated" else ["complexity must be 'complicated'"]
    return problems + breakdown_problems(t)


ROUND_RE = re.compile(r"^##\s+Round\b", re.M)
AC_RE = re.compile(r"\bAC-(\d+)\b")
CRITERION_RE = re.compile(r"^\s*(?:[-*]|\d+\.)\s+(?:\*\*|`)?AC-(\d+)\b", re.M)
BREAKDOWN_COLUMNS = ("child", "title", "acceptance criteria", "tasks", "min size", "depends on")
# v2.17 (ADR-0020): a Child Intent must be worth its own loop. Below this many estimated Development Tasks it
# needs a reason in Min size; the pair of too-large's "about ten".
MIN_CHILD_TASKS = 3
# Min size: why a child is big enough. A reason follows "release:" and "DEV:"; integration and data-store
# need the parent to have fired that rule.
MIN_SIZE_REASONS = {"ok": None, "integration": "new-integration", "data-store": "new-data-store", "release": None, "dev": None}
RANGE_RE = re.compile(r"AC-\d+\s*(?:\.\.|–|—|-|to)\s*(?:AC-)?\d+")
NO_DEPENDENCY = {"", "-", "–", "—", "none", "n/a"}


def _plain(cell: str) -> str:
    """A table cell without markdown emphasis or code marks."""
    return cell.replace("**", "").replace("`", "").strip("*_ ").strip()


def _table(text: str) -> list[list[str]]:
    return [[c.strip() for c in row.strip().strip("|").split("|")]
            for row in text.splitlines() if row.strip().startswith("|")]


def parent_acs(t: Trail) -> list[str]:
    """AC ids in the '## Acceptance criteria' section of intent.md."""
    path = t.file("intent.md")
    if not path.exists():
        return []
    body = _section(path.read_text(encoding="utf-8"), "Acceptance criteria")
    # A criterion is a list item that starts with its id ("- **AC-2** …"); an AC-n later in the line, such as a
    # Child Intent's "(parent AC-6)", is a reference, not a criterion of this Intent.
    return sorted({f"AC-{n}" for n in CRITERION_RE.findall(body)} if body else set(), key=lambda a: int(a[3:]))


def _section(text: str, heading: str) -> str | None:
    """The body of a '## <heading>' section, or None when there is no such section."""
    m = re.search(r"^##\s+" + re.escape(heading) + r"\s*$(.*?)(?=^##\s|\Z)", text, re.M | re.S)
    return m.group(1) if m else None


MATRIX_COLUMNS = ("given", "when", "then", "refines", "origin")
MATRIX_ORIGINS = ("source", "answer", "assumed", "design", "code")  # code: a Test Backfill's (v2.13)
EC_RE = re.compile(r"EC-\d+")


def section_table(path: Path, heading: str, first: tuple[str, ...]) -> list[dict[str, str]] | None:
    """The rows of the first table under '## <heading>' whose first column is named one of `first`,
    as {column name (lower case): plain cell}, with the first cell also under "_first". None: no such table."""
    body = _section(path.read_text(encoding="utf-8"), heading) if path.exists() else None
    rows = _table(body or "")
    header = next((r for r in rows if r and _plain(r[0]).lower() in first), None)
    if header is None:
        return None
    names = [_plain(name).lower() for name in header]
    return [{name: (_plain(r[i]) if i < len(r) else "") for i, name in enumerate(names)} | {"_first": _plain(r[0])}
            for r in rows[rows.index(header) + 1:] if r and not all(set(c) <= set("-: ") for c in r)]


def _parse_matrix(t: Trail) -> tuple[list[dict[str, str]], list[str]]:
    """The Edge-Case Matrix rows of intent.md, and what makes the table unreadable."""
    rows = section_table(t.file("intent.md"), "Edge-Case Matrix", ("ec", "ec-n"))
    if rows is None:
        return [], ["intent.md has no '## Edge-Case Matrix' table whose first column is 'EC'"]
    missing = [c for c in MATRIX_COLUMNS if rows and c not in rows[0]]
    if missing:
        return [], [f"Edge-Case Matrix is missing columns: {missing}"]
    return [row | {"ec": row["_first"]} for row in rows], []


def matrix_problems(t: Trail) -> list[str]:
    """Every AC-n is refined by at least one well-formed Edge-Case Matrix row, and every row by an AC-n."""
    acs = parent_acs(t)
    if not acs:
        return ["intent.md has no AC-n under '## Acceptance criteria'"]
    rows, problems = _parse_matrix(t)
    if problems:
        return problems
    if not rows:
        return ["the Edge-Case Matrix has no rows"]
    seen: set[str] = set()
    refined: set[str] = set()
    for row in rows:
        ec = row["ec"]
        if not EC_RE.fullmatch(ec):
            problems.append(f"{ec!r} is not a row id (EC-1, EC-2, …)")
            continue
        if ec in seen:
            problems.append(f"duplicate row {ec}")
        seen.add(ec)
        problems += [f"{ec} has an empty {name.title()}" for name in ("given", "when", "then") if not row[name]]
        if row["origin"].split(" ")[0].lower() not in MATRIX_ORIGINS:
            problems.append(f"{ec} Origin {row['origin']!r} must be one of {', '.join(MATRIX_ORIGINS)}")
        if RANGE_RE.search(row["refines"]):
            problems.append(f"{ec}: list each acceptance criterion (AC-1, AC-2, …), not a range")
        names = sorted({f"AC-{n}" for n in AC_RE.findall(row["refines"])}, key=lambda a: int(a[3:]))
        if not names:
            problems.append(f"{ec} refines no acceptance criterion")
        problems += [f"{ec} refines {a}, which is not an acceptance criterion" for a in names if a not in acs]
        refined |= set(names)
    from . import backfill as bf, supersede
    problems += (bf.matrix_problems(t, t.load()) + supersede.matrix_problems(t, t.load())) if t.exists() else []
    return problems + [f"{a} is not refined by any Edge-Case Matrix row" for a in acs if a not in refined]


def _parse_breakdown(t: Trail) -> tuple[list[dict[str, Any]], list[str]]:
    path = t.file("breakdown.md")
    if not path.exists():
        return [], ["breakdown.md is missing (write it from templates/breakdown.md and get the DEV's approval)"]
    rows = _table(without_history(path.read_text(encoding="utf-8")))
    header = next((r for r in rows if r and _plain(r[0]).lower() == "child"), None)
    if header is None:
        return [], ["breakdown.md has no table whose first column is 'Child'"]
    cols = {_plain(name).lower(): i for i, name in enumerate(header)}
    missing = [c for c in BREAKDOWN_COLUMNS if c not in cols]
    if missing:
        size = " (v2.17: Tasks is each child's estimated Development Tasks, Min size why it is worth its own loop)" \
            if {"tasks", "min size"} & set(missing) else ""
        return [], [f"breakdown.md table is missing columns: {missing}{size}"]
    out, problems = [], []
    for r in rows[rows.index(header) + 1:]:
        if not r or all(set(c) <= set("-: ") for c in r):
            continue  # the |---| separator
        cell = lambda name: _plain(r[cols[name]]) if name in cols and cols[name] < len(r) else ""  # noqa: E731
        cid = cell("child")
        if not re.fullmatch(re.escape(t.id) + r"\.\d+", cid):
            problems.append(f"breakdown.md row {r[0]!r} is not a Child Intent of {t.id} (expected {t.id}.<n>)")
            continue
        acs_cell = cell("acceptance criteria")
        if RANGE_RE.search(acs_cell):
            problems.append(f"{cid}: list each acceptance criterion (AC-1, AC-2, …), not a range")
        deps = []
        for token in re.split(r"[,;\s]+", cell("depends on")):
            if token.lower() in NO_DEPENDENCY:
                continue
            if not re.fullmatch(re.escape(t.id) + r"\.\d+", token):
                problems.append(f"{cid} depends on {token!r}, which is not a Child Intent of {t.id}")
            else:
                deps.append(token)
        tasks = cell("tasks")
        if not tasks.isdigit():
            problems.append(f"{cid}: Tasks {tasks!r} is not a whole number (the child's estimated Development Tasks)")
        out.append({"id": cid, "title": cell("title"), "acs": sorted(set(f"AC-{n}" for n in AC_RE.findall(acs_cell)),
                    key=lambda a: int(a[3:])), "depends_on": deps, "tasks": int(tasks) if tasks.isdigit() else None,
                    "lines": cell("~lines") or "–", "min_size": cell("min size")})
    return out, problems


def min_size_problems(row: dict[str, Any], fired: list[str]) -> list[str]:
    """v2.17 (ADR-0020): the child's Min size is readable, and a child below MIN_CHILD_TASKS says why it is still
    worth its own loop: it does the parent's new integration or store, or releases apart (release: or DEV:)."""
    cid, size = row["id"], row["min_size"]
    kind, colon, reason = size.partition(":")
    kind = kind.strip().lower()
    if kind not in MIN_SIZE_REASONS or (colon and kind not in ("release", "dev")):
        return [f"{cid}: Min size {size!r} is not one of ok, integration, data-store, release: <reason>, DEV: <reason>"]
    if kind in ("release", "dev") and not reason.strip():
        return [f"{cid}: Min size {size!r} needs a reason after the colon"]
    rule = MIN_SIZE_REASONS[kind]
    if rule and rule not in fired:
        return [f"{cid}: Min size {size!r} needs {rule} to have fired for the parent (intent set --rule)"]
    if kind == "ok" and row["tasks"] is not None and row["tasks"] < MIN_CHILD_TASKS:
        return [f"{cid} has {row['tasks']} Development Tasks, below the minimum of {MIN_CHILD_TASKS} for its own loop: "
                "put its acceptance criteria into the child that touches the same repos, or give Min size "
                "integration, data-store, release: <reason> or DEV: <reason>"]
    return []


def breakdown_rows(t: Trail) -> list[dict[str, Any]]:
    rows, problems = _parse_breakdown(t)
    if problems:
        raise FactoryError("; ".join(problems))
    return rows


def breakdown_problems(t: Trail) -> list[str]:
    rows, problems = _parse_breakdown(t)
    if problems:
        return problems
    if len(rows) < 2:
        problems.append("breakdown.md needs at least two Child Intents (one child means the Intent is Simple)")
    fired = t.load().get("complexity_rules", []) if t.exists() else []
    seen: list[str] = []
    for n, row in enumerate(rows, start=1):
        if row["id"] != f"{t.id}.{n}":
            problems.append(f"Child Intents are numbered in order: expected {t.id}.{n}, found {row['id']}")
        if not row["title"]:
            problems.append(f"{row['id']} has no title")
        if not row["acs"]:
            problems.append(f"{row['id']} covers no acceptance criterion")
        later = [d for d in row["depends_on"] if d not in seen]
        if later:
            problems.append(f"{row['id']} may depend only on earlier Child Intents, not {later}")
        problems += min_size_problems(row, fired)
        seen.append(row["id"])
    acs = parent_acs(t)
    if not acs:
        problems.append("intent.md has no AC-n under '## Acceptance criteria' to split")
    covered = {a for row in rows for a in row["acs"]}
    problems += [f"{a} is not assigned to any Child Intent" for a in acs if a not in covered]
    problems += [f"{a} is not an acceptance criterion of {t.id}" for a in sorted(covered - set(acs))]
    return problems


def escalation_kind(state: dict[str, Any]) -> str | None:
    """What made an escalated Intent stop: a Triage route, a Technical Review question, or a cap."""
    if state.get("escalation"):
        return state["escalation"]["route"]
    note = next((h.get("note", "") for h in reversed(state.get("history", [])) if h["to"] == "escalated"), "")
    if note.startswith("Technical Review question"):
        return "question"
    if note.startswith("Technical Review failed"):
        return "review-cap"
    if note.endswith("failed Repair Rounds"):
        return "repair-cap"
    return None


WAITING_ESCALATED = {"question": "a Technical Review question", "review-cap": "the design review cap",
                     "repair-cap": "the repair cap"}


def waiting_on(cfg: Config | None, state: dict[str, Any]) -> str:
    s = state["state"]
    current = (escalations.open_round(Trail(cfg, state["id"]).file(escalations.FILE))
               if s == "escalated" and cfg is not None and state.get("id") else None)
    if current is not None and (state.get("escalation") or {}).get("decided"):  # v2.25
        return f"design, which the reject decided: {state['escalation']['ask']} ({escalations.FILE}, round {current.n})"
    if current is not None:
        kind = escalation_kind(state)
        what = state["escalation"]["ask"] if state.get("escalation") else WAITING_ESCALATED.get(kind or "", "a decision")
        return f"DEV: {what} ({escalations.FILE}, round {current.n})"
    if s == "escalated" and state.get("escalation"):
        return f"DEV: {state['escalation']['ask']}"
    if s == "escalated":
        came_from = next((h["from"] for h in reversed(state.get("history", [])) if h["to"] == "escalated"), None)
        if came_from == "solution-proposed":
            return "DEV: a Technical Review question or the round cap (see tech-review.md)"
        if came_from == "building":
            return "DEV: the repair cap (see the open Findings and gates/)"
    if s == "in-review" and (state.get("verdict") or {}).get("result") == "accept":
        return "pr open (accepted)"
    if s == "solution-approved" and state.get("drift_found"):
        return "DEV: continue past drift (branch create --accept-drift) or have the design redone"
    if s == "analysed" and state.get("reopens"):
        reopen = latest_reopen(state)
        text = f"design (reopen {reopen['n']}: {short_reason(reopen)})"
    elif s == "verified" and state.get("complexity") == "simple":
        text = "design"
    elif s == "verified" and state.get("complexity") == "complicated":
        return "DEV approval of breakdown.md"
    else:
        text = WAITING[s]
    trail = Trail(cfg, state["id"]) if cfg is not None and state.get("id") else None
    if trail and s == "published":
        text = _published_waiting(cfg, state) or text
    if trail and s == "solution-proposed":
        approval = state.get("last_review") == "pass" and not trail.changed_since_review(state)
        text = ("DEV approval of solution.md" if dev_must_approve(trail) else
                "design, which approves it (confirm_solution = false)") if approval else "Technical Review"
    if trail and s == "needs-enrichment":
        counts = questions_per_role(trail.file("questions.md"))
        if counts:
            text = "answers from " + ", ".join(f"{role} ({n})" for role, n in counts.items()) + ", see questions.md"
    if s in ("gathered", "needs-enrichment", "verified", "analysed", "solution-proposed", "solution-approved"):
        deps = unmet_dependencies(cfg, state)
        if deps and s == "solution-approved":
            return f"{', '.join(deps)} to merge"
        if deps:
            text += f" · builds after {', '.join(deps)} merge"
    return text


def _published_waiting(cfg: Config, state: dict[str, Any]) -> str:
    """A published Intent is done once its Intent Branch is in the workspace's Base Branch (v2.14): until then the
    workspace pull request is still to open or to merge. "" when it has merged, or there is no branch to tell by."""
    if not intentbranch.active(cfg):
        return ""
    ref = intentbranch.name_for(cfg, state)
    if not gitutil.branch_exists(cfg.root, ref):
        return ""
    try:
        start = intentbranch.start_point(cfg, fetch=False)
    except FactoryError:
        return ""
    if intentbranch.merged(cfg, ref, state["id"], start):
        return ""
    # pr workspace records nothing, and a Test Backfill's workspace_pr is its first pull request, already merged
    return f"the workspace pull request to merge ({ref} into {start.removeprefix('origin/')})"


def cycle(state: dict[str, Any]) -> int:
    """The Intent's Delivery Cycle: 0 for the first, n after Reopen n."""
    return len(state.get("reopens", []))


def latest_reopen(state: dict[str, Any]) -> dict[str, Any] | None:
    return (state.get("reopens") or [None])[-1]


def short_reason(reopen: dict[str, Any], limit: int = 120) -> str:
    """A Reopen's reason on one line, for status and the change log."""
    line = reopen["reason"].splitlines()[0].strip()
    return line if len(line) <= limit else line[:limit - 1].rstrip() + "…"


def questions_per_role(path: Path) -> dict[str, int]:
    """Numbered questions under each '## For <ROLE>' heading of questions.md."""
    counts: dict[str, int] = {}
    role = None
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        m = re.match(r"^##\s+For\s+(\S+)", line)
        if m or line.startswith("## "):
            role = m.group(1) if m else None
        elif role and re.match(r"^\d+\.\s", line):
            counts[role] = counts.get(role, 0) + 1
    return counts


def unmet_dependencies(cfg: Config, state: dict[str, Any]) -> list[str]:
    out = []
    for dep in state.get("depends_on", []):
        dep_full = Trail(cfg, dep).load()
        dep_state = dep_full["state"]
        if dep_state not in DEPENDENCY_MET:
            out.append(f"{dep} ({dep_state})")
            continue
        reopened = intentbranch.reopened_elsewhere(cfg, dep_full)  # its new cycle is on a branch not merged yet
        if reopened:
            out.append(f"{dep} (reopened on {reopened})")
    return out


HISTORY_COLUMNS = "| Reopen | Date | Reported by | Reason | What changed in this file |"


def change_history_problems(t: Trail, state: dict) -> list[str]:
    """After a Reopen, each trail markdown file changed since it has a '## Change history' row for that Reopen."""
    if not state.get("reopens"):
        return []
    reopen = latest_reopen(state)
    before, problems = reopen.get("files", {}), []
    for rel, digest in t.markdown_digests().items():
        if before.get(rel) == digest:
            continue
        if str(reopen["n"]) not in history_reopens(t.file(rel).read_text(encoding="utf-8")):
            problems.append(f"{rel} changed after Reopen {reopen['n']} but has no row for it under '## Change history' "
                            f"({HISTORY_COLUMNS})")
    return problems


HISTORY_RE = re.compile(r"^##\s+Change history\s*$(.*?)(?=^##\s|\Z)", re.M | re.S)


def without_history(text: str) -> str:
    """The text without its '## Change history' sections, for parsers that read every table in a file."""
    return HISTORY_RE.sub("", text.replace("\r\n", "\n"))


def history_reopens(text: str) -> set[str]:
    """The Reopen numbers with a row under a '## Change history' heading. Every such section counts, because a file
    that grows by appending, such as tech-review.md, can end up with more than one."""
    found = set()
    for body in HISTORY_RE.findall(text.replace("\r\n", "\n")):
        for cells in _table(body):
            m = re.fullmatch(r"(?:reopen\s*)?(\d+)", _plain(cells[0]), re.I) if cells else None
            if m:
                found.add(m.group(1))
    return found


def reopen_problems(t: Trail, state: dict) -> list[str]:
    """A reopened Intent's design records the Reopen in intent.md and plans the correction as new work."""
    reopen = latest_reopen(state)
    if not reopen:
        return []
    problems = []
    intent = t.file("intent.md")
    if not (intent.exists() and re.search(rf"^##\s+Reopen\s+{reopen['n']}\s*$", intent.read_text(encoding="utf-8"), re.M)):
        problems.append(f"intent.md has no '## Reopen {reopen['n']}' section: record what is wrong, the decision and who "
                        "found it (/factory reopen writes it)")
    tasks = read_json(t.file("plan.json"), {}).get("tasks", [])
    if not any(isinstance(task, dict) and task.get("status", "todo") == "todo" for task in tasks):
        problems.append("plan.json has no Development Task still 'todo': the correction needs new tasks (the earlier "
                        "ones stay 'done')")
    return problems


def _from_source(row: dict[str, str]) -> bool:
    return row["origin"].split(" ")[0].lower() == "source"


def bug_matrix_problems(t: Trail, state: dict) -> list[str]:
    """A Bug's first Edge-Case Matrix row is the one that reproduces it, as the Bug gives it (Origin `source`)."""
    if state.get("kind") != "bug":
        return []
    rows, problems = _parse_matrix(t)
    if problems or not rows or _from_source(rows[0]):
        return []
    return [f"a Bug's first Edge-Case Matrix row reproduces it, as the Bug gives it: {rows[0]['ec']} has Origin "
            f"{rows[0]['origin']!r}, not 'source'. Put the reproduce steps as Given and When, and the expected result "
            "as Then, in the first row"]


def root_cause_text(t: Trail) -> str:
    """The `## Root cause` of solution.md, or '' when there is none."""
    path = t.file("solution.md")
    return (_section(without_history(path.read_text(encoding="utf-8")), "Root cause") or "").strip() if path.exists() else ""


def bug_problems(t: Trail, state: dict) -> list[str]:
    """A Bug's design names the root cause in the code, and its first Development Task is the regression test that
    reproduces it: the first Edge-Case Matrix row (v2.8, ADR-0015)."""
    if state.get("kind") != "bug":
        return []
    if state.get("backfill"):
        from . import backfill as bf
        return bf.bug_problems(t)
    problems = []
    cause = root_cause_text(t)
    if not cause:
        problems.append("solution.md needs a '## Root cause' section: why the Bug happens, citing repo/path:line")
    elif not EVIDENCE_RE.search(cause):
        problems.append("solution.md '## Root cause' must cite the code at fault as repo/path:line")
    tasks = read_json(t.file("plan.json"), {}).get("tasks", [])
    first = tasks[0] if isinstance(tasks, list) and tasks and isinstance(tasks[0], dict) else None
    rows, _ = _parse_matrix(t)
    sources = {row["ec"] for row in rows if _from_source(row)}
    named = first.get("reproduces") if first else None
    if not (isinstance(named, list) and named and all(isinstance(ec, str) for ec in named)):
        problems.append("a Bug's first Development Task is the regression test that reproduces it: give it "
                        "reproduces, a list of the EC-n rows (Origin 'source') its test fails on before the fix, "
                        "starting with the first row")
        return problems
    problems += [f"Development Task {first.get('id')} reproduces {ec}, which is not an Edge-Case Matrix row with "
                 "Origin 'source'" for ec in named if ec not in sources]
    if rows and rows[0]["ec"] not in named:
        problems.append(f"Development Task {first.get('id')} must reproduce {rows[0]['ec']}, the first Edge-Case Matrix "
                        "row: the one that reproduces the Bug")
    return problems


def _solution_proposed(t: Trail, state: dict, by: str) -> list[str]:
    from . import supersede  # v2.14: design may add a Supersedes the DEV answered, and the plan now names the Apps
    return (_needs("solution.md")(t, state, by) + t.plan_problems() + bug_problems(t, state)
            + supersede.matrix_problems(t, state) + supersede.reopen_problems(t, state)
            + reopen_problems(t, state) + change_history_problems(t, state))


def dev_approval_reason(t: Trail) -> str:
    """Why the Technical Solution needs the DEV's approval, or "" when design may approve it itself."""
    if t.cfg.get("loop", "confirm_solution"):
        return "confirm_solution = true"
    if t.load().get("reopens"):
        return "the Intent was reopened, and a corrected decision is always the DEV's to approve"
    plan = read_json(t.file("plan.json"), {})
    if isinstance(plan, dict) and (plan.get("read_overrides") or plan.get("dependency_changes")):
        return "the plan changes a read repo or a dependency"
    return ""


def dev_must_approve(t: Trail) -> bool:
    return bool(dev_approval_reason(t))


def _solution_approved(t: Trail, state: dict, by: str) -> list[str]:
    problems = [] if state["last_review"] == "pass" else ["the last Technical Review must be 'pass'"]
    if state["last_review"] == "pass" and not t.reviewed_unchanged(state):
        problems.append("intent.md, solution.md, plan.json or design/ changed after the last Technical Review; review it again")
    reason = dev_approval_reason(t) if by != "dev" else ""
    if reason:
        problems.append(f"{reason}: the DEV must approve (--by dev)")
    return problems + t.plan_problems() + change_history_problems(t, state)


def _resume_build(t: Trail, state: dict, by: str) -> list[str]:
    came_from = next((h["from"] for h in reversed(state["history"]) if h["to"] == "escalated"), None)
    if came_from != "building":
        return [f"this escalation came from '{came_from}', not from building; resume with 'solution-proposed'"]
    return change_history_problems(t, state)


def _in_review(t: Trail, state: dict, by: str) -> list[str]:
    from . import drafts, proof  # v2.24 (ADR-0026), v2.30 (ADR-0034)
    return (_needs("review.md")(t, state, by) + proof.problems(t, state) + drafts.fill_problems(t, "review.md")
            + change_history_problems(t, state))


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
    ("solution-approved", "solution-proposed"): (_solution_proposed, "", True),  # the DEV has the design redone
    ("building", "gate-passed"): (None, "gate run", False),
    ("building", "escalated"): (None, "gate run or finding escalate", False),
    ("escalated", "building"): (_resume_build, "", True),
    ("escalated", "solution-proposed"): (_solution_proposed, "", True),
    ("gate-passed", "in-review"): (_in_review, "", False),
    ("in-review", "building"): (None, "verdict reject", False),
    ("in-review", "accepted"): (None, "pr open", False),
    ("accepted", "merged"): (None, "pr status", False),
    ("merged", "published"): (None, "publish mark", False),
    ("broken-down", "published"): (None, "Child Intent rollup", False),
    ("merged", "analysed"): (None, "intent reopen", True),
    ("published", "analysed"): (None, "intent reopen", True),
    ("published", "broken-down"): (None, "intent reopen of a Child Intent", False),
}


def all_intents(cfg: Config, archived: bool = True) -> list[dict[str, Any]]:
    """Every Intent in the workspace, as of this checkout, in every layout (v2.18). An archived one (v2.7) is marked
    "archived": True, and left out when `archived` is False. Each carries its Epic as `epic_of` gives it, in
    `epic` and `epic_recorded`: a Child Intent's is its parent's."""
    found = []
    for path in paths.all_trails(cfg):
        state = read_state(cfg, path / "state.json")
        if state:
            if paths.archive_dir(cfg) in path.parents:
                state["archived"] = True
            found.append(state)
    by_id = {s["id"]: s for s in found}
    for s in found:
        s["epic"], s["epic_recorded"] = epic_of(cfg, s, by_id)
    return [s for s in found if archived or not s.get("archived")]


def _top(cfg: Config, state: dict[str, Any], known: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """The top-level Intent of `state`'s group: itself, or the parent of its parent."""
    seen = {state["id"]}
    while state.get("parent") and state["parent"] not in seen:
        seen.add(state["parent"])
        parent = (known or {}).get(state["parent"])
        if parent is None:
            t = Trail(cfg, state["parent"], anywhere=True)
            if not t.exists():
                break
            parent = t.load()
        state = parent
    return state


def epic_of(cfg: Config, state: dict[str, Any],
            known: dict[str, dict[str, Any]] | None = None) -> tuple[dict[str, str] | None, bool]:
    """The Intent's Epic (v2.18, ADR-0021), from its top-level Intent's state.json: a Child Intent takes its
    parent's, and stores none of its own. The second value is False for a trail from before v2.18 whose Epic
    hasn't been recorded yet; None with True is one Housekeeping recorded with no Epic."""
    top = _top(cfg, state, known)
    return top.get("epic"), "epic" in top
