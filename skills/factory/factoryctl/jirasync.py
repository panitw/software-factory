"""Status Sync (v2.6, ADR-0013): moving a Jira Source Issue's workflow status forward to the status the team mapped
to its Intent's state, in `[sources.jira_status]`.

The helper decides; the AI acts. The helper can't reach Jira: the AI reads the issue's status and moves it through
the host agent's Atlassian MCP. `plan` says which statuses to step through, `record` keeps what was done in
`state.json` (`jira_sync`), and `hint` is the `jira:` line every command prints while the issue isn't where the
Intent's state says it should be. It never moves a status back: Reopen keeps its own move (ADR-0008)."""
from __future__ import annotations

from typing import Any

from . import commits
from .config import Config
from .trail import STATES, Trail
from .util import FactoryError, now

# The lifecycle in order, for mapping: `escalated` counts as the state it came from, and a parent that is
# `broken-down` follows its Child Intents, so neither can be mapped.
UNMAPPABLE = ("escalated", "broken-down")
ORDER = [s for s in STATES if s not in UNMAPPABLE]


def settings(cfg: Config) -> dict[str, Any]:
    return cfg.get("sources", "jira_status") or {}


def enabled(cfg: Config) -> bool:
    return bool(settings(cfg).get("map"))


def config_problems(value: Any) -> list[str]:
    """What is wrong with a `[sources.jira_status]` table: `order` is the workflow's statuses in order, and `map`
    names a status of `order` for some lifecycle states, never one before an earlier state's status."""
    where = "sources.jira_status"
    if not isinstance(value, dict):
        return [f"{where} must be a table with order and map"]
    problems = [f"unknown key {where}.{k}" for k in value if k not in ("order", "map")]
    order, mapping = value.get("order", []), value.get("map", {})
    if not (isinstance(order, list) and all(isinstance(s, str) and s.strip() for s in order)):
        return problems + [f"{where}.order must be a list of the workflow's status names, in order"]
    if len(set(order)) != len(order):
        problems.append(f"{where}.order names a status twice")
    if not isinstance(mapping, dict):
        return problems + [f"{where}.map must be a table of Intent state = Jira status"]
    if mapping and not order:
        problems.append(f"{where}.order is required with map: the workflow's statuses, in order")
    last: tuple[str, int] | None = None
    for state in ORDER:
        if state not in mapping:
            continue
        status = mapping[state]
        if not isinstance(status, str) or status not in order:
            problems.append(f"{where}.map.{state} = {status!r} is not a status in {where}.order")
            continue
        if last and order.index(status) < last[1]:
            problems.append(f"{where}.map.{state} = {status!r} comes before {last[0]}'s status in order: the status "
                            "never moves back as the Intent moves on")
        last = (state, order.index(status))
    for state in mapping:
        if state in UNMAPPABLE:
            problems.append(f"{where}.map.{state}: {state} can't be mapped ("
                            + ("it counts as the state it came from)" if state == "escalated"
                               else "a parent follows its Child Intents)"))
        elif state not in ORDER:
            problems.append(f"{where}.map.{state}: {state!r} is not an Intent state")
    return problems


def _effective(state: dict[str, Any]) -> str:
    """The state an Intent counts as: `escalated` counts as the state it came from."""
    s = state["state"]
    if s == "escalated":
        s = next((h["from"] for h in reversed(state.get("history", [])) if h["to"] == "escalated"), "") or "analysed"
    return s


def issue_intents(cfg: Config, state: dict[str, Any]) -> list[dict[str, Any]]:
    """Every Intent that shares this Intent's Source Issue: the top Intent and its Child Intents, as this branch
    shows them. A Child Intent in progress on another Intent Branch counts at the state this branch shows."""
    root_id = state.get("parent") or state["id"]
    root = state if root_id == state["id"] else Trail(cfg, root_id, anywhere=True).load()
    out = [root]
    for child in root.get("children", []):
        out.append(state if child == state["id"] else Trail(cfg, child, anywhere=True).load())
    return out


def issue_state(cfg: Config, state: dict[str, Any]) -> str:
    """The state the Source Issue is at: its Intent's, or for a parent with Child Intents, the least advanced
    child's (a `published` parent is published)."""
    intents = issue_intents(cfg, state)
    root, children = intents[0], intents[1:]
    if not children or root["state"] == "published":
        return _effective(root)
    return min((_effective(c) for c in children), key=lambda s: ORDER.index(s) if s in ORDER else 0)


def target(cfg: Config, state: dict[str, Any]) -> str:
    """The status mapped to the latest state the issue has reached, or '' when no state so far is mapped."""
    mapping = settings(cfg).get("map", {})
    reached = issue_state(cfg, state)
    if reached not in ORDER:
        return ""
    found = ""
    for s in ORDER[:ORDER.index(reached) + 1]:
        found = mapping.get(s, found)
    return found


def _set_by_factory(cfg: Config, state: dict[str, Any]) -> set[str]:
    """Statuses the factory itself put the issue in: each recorded sync, and the Reopen status after a Reopen."""
    out = set()
    for s in issue_intents(cfg, state):
        if (s.get("jira_sync") or {}).get("status"):
            out.add(s["jira_sync"]["status"])
        if s.get("reopens") and cfg.get("sources", "jira_reopen_status"):
            out.add(cfg.get("sources", "jira_reopen_status"))
    return out


def _applies(cfg: Config, state: dict[str, Any]) -> bool:
    return enabled(cfg) and state.get("source_type") == "jira"


def plan(cfg: Config, iid: str, current: str) -> dict[str, Any]:
    """What to do about the issue, now at `current`: `move` through `steps` (each status in turn, never skipping
    one), `none` (it is where it should be, or the factory put it further on), `ahead` (someone moved it past the
    target) or `unknown` (its status isn't in order, such as Cancelled). Only `move` changes Jira."""
    state = Trail(cfg, iid).load()
    key = state.get("source", iid)
    if state.get("source_type") != "jira":
        return {"id": iid, "action": "none", "reason": "the Source Issue is markdown: there is no Jira status"}
    if not enabled(cfg):
        return {"id": iid, "action": "none", "reason": "Status Sync is off: [sources.jira_status] has no map"}
    order = settings(cfg)["order"]
    goal = target(cfg, state)
    out = {"id": iid, "key": key, "current": current, "target": goal, "state": issue_state(cfg, state)}
    if not goal:
        return {**out, "action": "none", "reason": f"no status is mapped to {out['state']} or a state before it"}
    if current not in order:
        return {**out, "action": "unknown",
                "reason": f"{key} is {current!r}, which isn't in [sources.jira_status] order: tell the DEV, and move "
                          "nothing"}
    have, want = order.index(current), order.index(goal)
    if have == want:
        return {**out, "action": "none", "reason": f"{key} is already {goal!r}"}
    if have > want:
        if current in _set_by_factory(cfg, state):
            return {**out, "action": "none", "reason": f"{key} is {current!r}, where the factory put it"}
        return {**out, "action": "ahead",
                "reason": f"{key} is {current!r}, past {goal!r}: someone moved it on, so tell the DEV, and move "
                          "nothing"}
    steps = order[have + 1:want + 1]
    comment = (f"Software Factory: {iid} is {out['state']}. Moved {' → '.join([current, *steps])}.")
    return {**out, "action": "move", "steps": steps, "comment": comment}


def record(cfg: Config, iid: str, status: str) -> dict[str, Any]:
    """Record the issue's status after a sync: the target it was synced for, and the status it is at."""
    t = Trail(cfg, iid)
    state = t.load()
    if not _applies(cfg, state):
        raise FactoryError(f"{iid}: Status Sync doesn't apply (it is off, or the Source Issue isn't in Jira)")
    if not status.strip():
        raise FactoryError("--status must name the status the issue is at now")
    state["jira_sync"] = {"target": target(cfg, state), "status": status.strip(), "at": now()}
    t.save(state)
    commits.commit_trails(cfg, [iid], f"{iid}: Jira status {status.strip()}")
    return state


def pending(cfg: Config, state: dict[str, Any]) -> str:
    """The status the issue should move to, when this Intent hasn't synced it yet: '' when it has, or when the
    last sync found it ahead or off the order (told once). A sync that stopped short stays pending."""
    if not _applies(cfg, state):
        return ""
    goal = target(cfg, state)
    if not goal:
        return ""
    done = state.get("jira_sync") or {}
    if done.get("target") != goal:
        return goal
    order = settings(cfg)["order"]
    status = done.get("status", "")
    behind = status in order and order.index(status) < order.index(goal)
    return goal if behind else ""


def hint(cfg: Config, iid: str) -> str:
    """The `jira:` line for an Intent whose issue should move, else ''."""
    t = Trail(cfg, iid, anywhere=True)
    if not t.exists():
        return ""
    state = t.load()
    goal = pending(cfg, state)
    if not goal:
        return ""
    last = (state.get("jira_sync") or {}).get("status")
    stuck = f" (it was {last!r} at the last sync)" if last and (state.get("jira_sync") or {}).get("target") == goal else ""
    return (f"jira: {state.get('source', iid)} should be {goal!r}{stuck}: read its status through the Atlassian MCP, "
            f"then run 'factoryctl jira plan {iid} --current \"<status>\"'")
