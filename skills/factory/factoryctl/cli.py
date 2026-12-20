"""factoryctl command line. Every command prints text, or JSON with --json.

Exit codes: 0 success, 1 refused or failed, 2 configuration error.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import config as cfgmod
from . import commits, escalations, gates, gitutil, intentbranch, jirasync, paths, preflight, prs, publish, review, workspace
from .trail import COMPLEXITY_RULES, LOCKED_CHANGE, STATES, Trail, all_intents, waiting_on
from .util import FactoryError


def _cfg() -> cfgmod.Config:
    return cfgmod.load(cfgmod.find_workspace(Path.cwd()))


def _split(value: str | None) -> list[str] | None:
    if value is None:
        return None
    return [v.strip() for v in value.split(",") if v.strip()]


def cmd_workspace(a: argparse.Namespace) -> Any:
    if a.action == "init":
        try:
            root = cfgmod.find_workspace(Path.cwd())  # inside an existing workspace: complete that one
        except cfgmod.ConfigError:
            root = Path.cwd()
        created = workspace.init(root)
        return {"message": "created: " + ", ".join(created) if created else "already initialised; nothing created",
                "created": created}
    cfg = _cfg()
    if a.action == "checkout":
        result = workspace.checkout(cfg, _split(a.repos))
        lines = ([f"cloned {r}" for r in result["cloned"]] + [f"switched {s}" for s in result["switched"]]
                 + [f"updated {r} from origin" for r in result["updated"]]
                 + [f"left {k}: {v}" for k, v in result["skipped"].items()])
        return {"message": "\n".join(lines) or "every repo is cloned and up to date on its Base Branch", **result}
    if not a.name:
        raise FactoryError("add-app needs an App name")
    if a.list:
        prefix = a.prefix or next((x["prefix"] for x in cfg.apps if x["name"] == a.name), a.name.lower() + "-")
        found = workspace.discover(cfg, prefix)
        base = cfg.get("workspace", "base_branch")
        lines = [f"  {r['name']} ({r['branch']}" + ("" if r["on_base"] else f"; no {base} branch") + ")"
                 for r in found] or ["  (none)"]
        return {"message": f"repos with prefix '{prefix}':\n" + "\n".join(lines), "candidates": found}
    result = workspace.add_app(cfg, a.name, a.prefix, _split(a.repos), _split(a.write) or [], a.root or "")
    msg = [f"added App {a.name}: {', '.join(result['repos'])}"]
    if result["not_on_base_branch"]:
        msg.append(f"no {result['base_branch']} branch, so the Base Branch is: "
                   + ", ".join(f"{k} {v}" for k, v in result["not_on_base_branch"].items()))
    result["message"] = "\n".join(msg + [f"next: {result['next']}"])
    return result


def cmd_config(a: argparse.Namespace) -> Any:
    cfg = _cfg()
    rules = cfg.gate_rules(refresh=a.refresh)
    notes = []
    for entry in cfg.get("knowledge", "tech_gov"):
        if entry["kind"] == "skill":
            notes.append(f"Tech Gov KB skill '{entry['name']}' must be installed in the host agent"
                         + (f", from {entry['source']}" if entry.get("source") else ""))
        else:
            path = cfgmod.resolve_location(cfg, entry, a.refresh)
            if not path.exists():
                raise FactoryError(f"Tech Gov KB not found: {path}")
            notes.append(f"Tech Gov KB: {path}")
    if not cfg.checklist.is_file():
        raise cfgmod.ConfigError(f"Definition of Ready checklist not found: {cfg.checklist}")
    notes.append(f"Definition of Ready: {cfg.checklist}")
    missing = [r for r in cfg.repos if not gitutil.is_repo(cfg.repo_path(r))]
    if missing:
        notes.append(f"not cloned yet: {missing} (factoryctl workspace checkout)")
    language = cfg.get("workspace", "language")
    lines = [f"config OK: {cfg.root / cfgmod.FACTORY_DIR / cfgmod.CONFIG_NAME}",
             f"Language of what people read: {language}", "effective Gate Rules:"]
    lines += [f"  {k} = {v}" for k, v in rules.items()] + notes
    return {"message": "\n".join(lines), "gate_rules": rules, "notes": notes, "language": language}


def cmd_preflight(a: argparse.Namespace) -> Any:
    result = preflight.run(Path.cwd(), deep=a.deep)
    return {"message": preflight.render(result), "_exit": 0 if result["ready"] else 1, **result}


def _status_line(s: dict[str, Any]) -> str:
    reopened = f" (reopen {len(s['reopens'])})" if s.get("reopens") else ""
    archived = " (archived)" if s.get("archived") else ""
    return f"{s['id']:<14} {s['state']:<18} waiting on: {s['waiting_on']}  — {s['title']}{reopened}{archived}"


def _waiting_on(cfg: cfgmod.Config, s: dict[str, Any]) -> str:
    return waiting_on(cfg, s)


def _draft_note(cfg: cfgmod.Config, s: dict[str, Any]) -> str:
    """A warning while an escalated Intent's open round is still the helper's draft (v2.5)."""
    if s["state"] != "escalated":
        return ""
    draft = escalations.draft_round(Trail(cfg, s["id"]).file(escalations.FILE))
    return (f"\n! {s['id']}: round {draft.n} of escalations.md is still the helper's draft: the stage rewrites its "
            "What happened and For DEV for people before the DEV answers") if draft else ""


def _jira_note(cfg: cfgmod.Config, s: dict[str, Any]) -> str:
    """While Status Sync hasn't moved the Intent's Jira issue to its mapped status (v2.6)."""
    goal = jirasync.pending(cfg, s)
    if not goal:
        return ""
    last = (s.get("jira_sync") or {}).get("status")
    now_at = f", and was {last!r} at the last sync" if last else ""
    return f"\n! {s['id']}: Jira {s.get('source', s['id'])} should be {goal!r}{now_at}: /factory syncs it on its next run"


def cmd_status(a: argparse.Namespace) -> Any:
    cfg = _cfg()
    if a.id:
        t = Trail(cfg, a.id)
        state = t.load()
        if paths.is_archived(cfg, a.id):
            state["archived"] = True
        state["waiting_on"] = _waiting_on(cfg, state)
        state["changed_since_review"] = t.changed_since_review(state)
        state["locked_changes"] = t.locked_changes(state)
        ahead = commits.unpushed(cfg)
        locked = "".join("\n! " + LOCKED_CHANGE.format(part=part) for part in state["locked_changes"])
        return {"message": _status_line(state) + locked + _draft_note(cfg, state) + _jira_note(cfg, state)
                + commits.unpushed_note(ahead) + intentbranch.unpushed_note(cfg),
                **state, "trail_unpushed": ahead}
    items = all_intents(cfg, archived=a.all)
    for s in items:
        s["waiting_on"] = _waiting_on(cfg, s)
    ahead = commits.unpushed(cfg)
    msg = ("\n".join(_status_line(s) for s in items) or "no Intents yet") + "".join(_draft_note(cfg, s) for s in items)
    hidden = 0 if a.all else len(all_intents(cfg)) - len(items)
    if hidden:
        msg += f"\n{hidden} archived by Housekeeping (status --all lists them)"
    msg += "".join(_jira_note(cfg, s) for s in items)
    msg += commits.unpushed_note(ahead)
    msg += intentbranch.unpushed_note(cfg)
    others = intentbranch.in_progress(cfg)
    if others:
        msg += "\nIn progress on other Intent Branches (not merged, so not read here):\n" + "\n".join(
            f"  {e['id']:<14} {e['branch']} ({', '.join(e['where'])}"
            + (f"; worktree {e['worktree']}" if e.get("worktree") else "") + ")" for e in others)
    here = intentbranch.current(cfg) if intentbranch.active(cfg) else ""
    return {"message": msg, "intents": items, "archived": hidden, "trail_unpushed": ahead, "branch": here,
            "in_progress": others}


def cmd_housekeeping(a: argparse.Namespace) -> Any:
    from . import housekeeping
    cfg = _cfg()
    result = housekeeping.run(cfg, apply=a.apply)
    return {"message": housekeeping.describe(result, cfg), **result}


def cmd_intent(a: argparse.Namespace) -> Any:
    cfg = _cfg()
    t = Trail(cfg, a.id)
    if a.action == "new":
        state = t.create(a.kind or "", a.title, a.source or "", a.issue_type or "")
        return {"message": f"created {a.id} ({state['kind']}, {state['source_type']} source) at {t.dir}", **state}
    if a.action == "set":
        rules = _split(a.rule) or []
        state = t.set_complexity(a.complexity, rules, a.note or "")
        fired = f" ({', '.join(rules)})" if rules else ""
        return {"message": f"{a.id} complexity = {a.complexity}{fired}", **state}
    if a.action == "checkout":
        result = intentbranch.checkout(cfg, a.id, a.worktree)
        where = f" in the new worktree {result['root']}" if a.worktree else ""
        lines = [f"{a.id}: the workspace is on {'the new ' if result['created'] else ''}Intent Branch "
                 f"{result['branch']}{where}"]
        lines += [f"  {k}: {v}" for k, v in result.get("repos", {}).items()]
        found = result.get("migration") or {}
        if found.get("copies") or found.get("people_files"):
            lines.append(f"to tidy, if the DEV agrees (language {found['language']}):")
            lines += [f"  {c['copy']}: a copy of {c['of']} in {found['language']}" for c in found["copies"]]
            lines += [f"  {f}" for f in found["people_files"]]
        return {"message": "\n".join(lines), **result}
    if a.action == "migrate":
        changed = intentbranch.commit_migration(cfg, a.id)
        return {"message": f"{a.id}: committed the tidied trail: {', '.join(changed)}", "committed": changed}
    if a.action == "attachments":
        items = t.attachments()
        lines = [f"{x['name']}  {x['size']} bytes  sha256 {x['sha256']}" for x in items]
        return {"message": "\n".join(lines) or f"no attachments in {t.file('attachments')}", "attachments": items}
    if a.action == "reopen":
        state = t.reopen(a.by or "", a.reason or "", a.decision or "", gitutil.user_name(cfg.root))
        n = state["reopens"][-1]["n"]
        return {"message": f"{a.id} reopened ({n}) → analysed; next: design revises the Technical Solution at "
                           f"{state['reopens'][-1]['decision']}", **state}
    state = t.advance(a.state, a.by, a.note or "")
    msg = f"{a.id} → {state['state']}"
    if a.state == "broken-down":
        msg += "\ncreated Child Intents (gathered): " + ", ".join(state["children"])
    return {"message": msg, **state}


def cmd_plan(a: argparse.Namespace) -> Any:
    t = Trail(_cfg(), a.id)
    t.load()
    problems = t.plan_problems()
    if problems:
        raise FactoryError("plan.json is invalid:\n  - " + "\n  - ".join(problems))
    unchecked = t.unchecked_specs()
    note = "".join(f"\n{name}: not JSON, so it is checked at the Quality Gate by the api-spec gate" for name in unchecked)
    return {"message": f"{a.id} plan.json OK" + note, "plan": t.plan(), "specs_checked_at_gate": unchecked}


def cmd_diff(a: argparse.Namespace) -> Any:
    result = review.write_diff(Trail(_cfg(), a.id), a.since_review)
    def plural(n: int, word: str) -> str:
        return f"{n} {word}" + ("" if n == 1 else "s")
    lines = [f"{r['patch']}: {plural(r['code_files'], 'file')}, {r['changed_lines']} changed lines; "
             f"tests: {plural(r['test_files'], 'file')}, {r['test_lines']} lines" for r in result["repos"].values()]
    return {"message": "\n".join(lines), **result}


def cmd_review_depth(a: argparse.Namespace) -> Any:
    result = review.depth(Trail(_cfg(), a.id))
    return {"message": f"{a.id}: {result['depth']} review ({result['reason']})", **result}


def cmd_drift(a: argparse.Namespace) -> Any:
    found = gates.drift(Trail(_cfg(), a.id))
    message = "\n".join(gates.drift_lines(found)) or f"{a.id}: no drift; the cited files are as design read them"
    return {"message": message, "drift": found, "_exit": 1 if found else 0}


def cmd_review(a: argparse.Namespace) -> Any:
    t = Trail(_cfg(), a.id)
    state = t.tech_review(a.result, a.note or "")
    cap = t.cfg.get("loop", "max_review_rounds")
    n = len(state.get("reviews", []))
    return {"message": f"{a.id} Technical Review round {n}: {a.result} (failed in a row {state['review_rounds']}/{cap}) "
                       f"→ {state['state']}", **state}


def cmd_branch(a: argparse.Namespace) -> Any:
    result = gates.create_branches(Trail(_cfg(), a.id), a.accept_drift, a.by, a.note)
    return {"message": f"{a.id}: {result['branch']} in {', '.join(result['repos'])} → building", **result}


def cmd_gate(a: argparse.Namespace) -> Any:
    record = gates.run_gate(Trail(_cfg(), a.id))
    lines = [f"Quality Gate round {record['round']}: {'PASSED' if record['passed'] else 'FAILED'} "
             f"(Repair Rounds {record['repair_rounds']}/{record['max_repair_rounds']}) → {record['state']}"]
    for check, info in record["checks"].items():
        lines.append(f"  {'✓' if info['passed'] else '✗'} {check}")
        lines += [f"      {p}" for p in info["problems"]]
    return {"message": "\n".join(lines), "_exit": 0 if record["passed"] else 1, **record}


def cmd_finding(a: argparse.Namespace) -> Any:
    t = Trail(_cfg(), a.id)
    if a.action == "add":
        f = t.add_finding(a.severity, a.source, a.text)
        return {"message": f"{a.id} {f['id']} {f['severity']} ({f['source']})", **f}
    if a.action == "resolve":
        f = t.resolve_finding(a.fid, a.note or "")
        return {"message": f"{a.id} {f['id']} resolved", **f}
    if a.action == "escalate":
        state = t.escalate_groups(a.group, a.ask or "")
        return {"message": f"{a.id} → escalated ({state['escalation']['route']}, {', '.join(a.group)})", **state}
    if a.action == "triage":
        story = {"title": a.title, "app": a.app, "ac": a.ac, "evidence": a.evidence}
        f = t.triage_finding(a.fid, a.verdict, a.route or "", a.group or "", a.note or "", story)
        routed = f" → {f['route']} (group {f['group']})" if f.get("route") else ""
        return {"message": f"{a.id} {f['id']} {f['verdict']}{routed}", **f}
    items = t.findings()
    msg = "\n".join(f"{f['id']} {f['status']:<8} {f['severity']:<8} {f['source']:<13} "
                    f"{(f.get('verdict') or '') + ('/' + f['route'] if f.get('route') else ''):<16} {f['text']}" for f in items)
    return {"message": msg or "no Findings", "findings": items}


def cmd_verdict(a: argparse.Namespace) -> Any:
    cfg = _cfg()
    state = Trail(cfg, a.id).verdict(a.result, a.reason or "", gitutil.user_name(cfg.root))
    if a.result == "accept":
        msg = f"{a.id}: accept recorded (by {state['verdict']['by']}); next: factoryctl pr open {a.id}"
    else:
        msg = f"{a.id}: rejected → {state['state']} (reason recorded as Blocking Findings)"
    return {"message": msg, **state}


def cmd_pr(a: argparse.Namespace) -> Any:
    t = Trail(_cfg(), a.id)
    if a.action == "workspace":
        result = prs.open_workspace(t)
        return {"message": f"{a.id}: workspace pull request: {result['pr']}", **result}
    if a.action == "open":
        result = prs.open_prs(t)
        return {"message": "opened:\n" + "\n".join(f"  {k}: {v}" for k, v in result["prs"].items()), **result}
    result = prs.pr_status(t)
    lines = [f"{a.id}: {result['state']}"] + [f"  {k}: {v}" for k, v in result["prs"].items()]
    return {"message": "\n".join(lines), **result}


def cmd_publish(a: argparse.Namespace) -> Any:
    t = Trail(_cfg(), a.id)
    if a.action == "plan":
        record = publish.plan(t)
        lines = [f"  {k}: {v['status']}" + (f" ({v['pages']} page{'s' if v['pages'] != 1 else ''} to write)"
                                           if "pages" in v and v["status"] != "ok" else "")
                 for k, v in record["targets"].items()]
        return {"message": f"{a.id} Publish targets:\n" + "\n".join(lines), **record}
    if a.action == "local":
        result = publish.publish_local(t)
        lines = [f"  wrote {k} → {v}" for k, v in result["written"].items()] or ["  no local targets pending"]
        return {"message": "\n".join(lines) + f"\n{a.id}: {result['state']}", **result}
    if a.action == "next":
        result = publish.next_page(t, a.app)
        if result["done"]:
            return {"message": f"every {a.app} page is written: {result['next']}", **result}
        how = f"update page {result['page_id']}" if result["page_id"] else \
            f"find a child page titled exactly this under page {result['parent_id']} and update it, or create it there"
        return {"message": f"{result['key']}: {result['title']}\n{how}\n(run with --json for the body)", **result}
    if a.action == "body":
        media = {}
        for item in a.media or []:
            name, sep, rest = item.partition("=")
            mid, sep2, coll = rest.partition("@")
            if not (sep and sep2 and name and mid and coll):
                raise FactoryError(f"--media is <name>=<media id>@<collection>, not {item!r}")
            media[name] = (mid, coll)
        html = publish.body(t, a.app, a.key, media)
        return {"message": html, "html": html}
    if a.action == "page":
        result = publish.record_page(t, a.app, a.key, a.page_id)
        return {"message": f"{a.key} → page {a.page_id}; {result['remaining']} left. next: {result['next']}", **result}
    if a.action == "reconcile":
        result = publish.reconcile(t, a.app, a.kind, a.by)
        return {"message": f"{a.id}: {a.app}'s {a.kind} diagram is merged with {result['with']}'s change; "
                           f"run publish plan {a.id} again", **result}
    record = publish.mark(t, a.target, a.status, a.detail or "")
    return {"message": f"{a.id} {a.target} = {a.status} → {record['state']}", **record}


def cmd_jira(a: argparse.Namespace) -> Any:
    cfg = _cfg()
    if a.action == "plan":
        result = jirasync.plan(cfg, a.id, a.current)
        if result["action"] == "move":
            lines = [f"{a.id}: move {result['key']} one status at a time: {' → '.join([a.current, *result['steps']])}",
                     f"then comment: {result['comment']}",
                     f"then record: factoryctl jira synced {a.id} --status \"{result['steps'][-1]}\""]
        else:
            lines = [f"{a.id}: {result['action']}: {result['reason']}"]
            if "target" in result:
                lines.append(f"record: factoryctl jira synced {a.id} --status \"{a.current}\"")
        return {"message": "\n".join(lines), **result}
    state = jirasync.record(cfg, a.id, a.status)
    return {"message": f"{a.id}: Jira {state.get('source', a.id)} is {a.status!r} (target {state['jira_sync']['target']!r})",
            **state}


# Commands that record something for one Intent: they run only on its Intent Branch (ADR-0012), checked before
# they do anything, so nothing half-done is left on another Intent's branch.
GUARDED = {("intent", "set"), ("intent", "advance"), ("intent", "migrate"), ("diff", None), ("review", None), ("tech-review", None),
           ("branch", None), ("gate", None), ("finding", "add"), ("finding", "resolve"), ("finding", "escalate"),
           ("finding", "triage"), ("verdict", None), ("pr", "open"), ("publish", "plan"),
           ("publish", "local"), ("publish", "next"), ("publish", "page"), ("publish", "reconcile"), ("publish", "mark"),
           ("jira", "synced")}


def _guard(a: argparse.Namespace) -> None:
    action = getattr(a, "action", None)
    if (a.command, action) not in GUARDED and (a.command, None) not in GUARDED:
        return
    cfg = _cfg()
    t = Trail(cfg, a.id)
    if t.exists():
        intentbranch.require(cfg, t.load())


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="factoryctl", description="Software Factory helper (deterministic, no AI).")
    p.add_argument("--json", action="store_true", help="print JSON")
    sub = p.add_subparsers(dest="command", required=True)

    w = sub.add_parser("workspace", help="init, add-app, checkout")
    w.add_argument("action", choices=["init", "add-app", "checkout"])
    w.add_argument("name", nargs="?")
    w.add_argument("--list", action="store_true")
    w.add_argument("--prefix")
    w.add_argument("--repos", help="add-app: repo names (GitHub) or URLs/paths (no GitHub); checkout: repo names")
    w.add_argument("--write")
    w.add_argument("--root", "--page-id", dest="root",
                   help="add-app: the root page of the App's Technical Record in Confluence, as a link or an ID")
    w.set_defaults(func=cmd_workspace)

    pf = sub.add_parser("preflight", help="check this machine and workspace can run the factory")
    pf.add_argument("--deep", action="store_true", help="also run each write repo's gates once on its base branch")
    pf.set_defaults(func=cmd_preflight)

    c = sub.add_parser("config", help="validate configuration")
    c.add_argument("action", choices=["check"])
    c.add_argument("--refresh", action="store_true", help="pull cached KB clones")
    c.set_defaults(func=cmd_config)

    s = sub.add_parser("status", help="Intents and what they wait on")
    s.add_argument("id", nargs="?")
    s.add_argument("--all", action="store_true", help="also list the Intents Housekeeping has archived")
    s.set_defaults(func=cmd_status)

    hk = sub.add_parser("housekeeping", help="archive older published Intents and delete merged Intent Branches "
                        "(a dry run without --apply)")
    hk.add_argument("--apply", action="store_true", help="do what the dry run listed")
    hk.set_defaults(func=cmd_housekeeping)

    i = sub.add_parser("intent", help="new, checkout, migrate, set, advance, reopen, attachments")
    isub = i.add_subparsers(dest="action", required=True)
    n = isub.add_parser("new")
    n.add_argument("id")
    n.add_argument("--issue-type", help="a Jira Source Issue's issue type, as Jira names it (Story, Task, Bug, …): "
                   "[sources] jira_issue_types says which kind it is, and refuses a type it doesn't name")
    n.add_argument("--kind", choices=list(cfgmod.KINDS), help="the kind, when there is no --issue-type; a markdown "
                   "Source Issue's comes from its issue_type front matter")
    n.add_argument("--title", required=True)
    n.add_argument("--source")
    st = isub.add_parser("set")
    st.add_argument("id")
    st.add_argument("--complexity", required=True, choices=["simple", "complicated"])
    st.add_argument("--rule", help="comma-separated rules that fired: " + ", ".join(COMPLEXITY_RULES))
    st.add_argument("--note", help="why, in one line")
    ad = isub.add_parser("advance")
    ad.add_argument("id")
    ad.add_argument("state", choices=STATES)
    ad.add_argument("--by", default="ai", choices=["ai", "dev"])
    ad.add_argument("--note")
    co = isub.add_parser("checkout", help="continue an Intent on its Intent Branch: a Handover, or an Intent started "
                                          "before v2.4 (ADR-0012)")
    co.add_argument("id")
    co.add_argument("--worktree", help="check it out in a new worktree of the workspace at this path")
    mg = isub.add_parser("migrate", help="commit the tidying of an Intent's trail at migration, at once (v2.5)")
    mg.add_argument("id")
    at = isub.add_parser("attachments", help="name, size and SHA-256 of each file the Source Issue attached (ADR-0011)")
    at.add_argument("id")
    ro = isub.add_parser("reopen", help="send a merged or published Intent back to design (ADR-0007)")
    ro.add_argument("id")
    ro.add_argument("--by", help="required: who found the problem, such as 'UAT, Somchai'")
    ro.add_argument("--reason", help="required: what is wrong, as reported")
    ro.add_argument("--decision", help="required: the decision that proved wrong: a pointer into solution.md, design/ or a Boundary")
    i.set_defaults(func=cmd_intent)

    pl = sub.add_parser("plan", help="validate plan.json")
    pl.add_argument("action", choices=["check"])
    pl.add_argument("id")
    pl.set_defaults(func=cmd_plan)

    df = sub.add_parser("diff", help="write the Intent diff of each plan repo as a patch file, and its size")
    df.add_argument("id")
    df.add_argument("--since-review", action="store_true",
                    help="write review/fix-<repo>.patch: only what changed since the last review (a fix)")
    df.set_defaults(func=cmd_diff)

    rv = sub.add_parser("review", help="the Code Review depth for the Intent's diff")
    rv.add_argument("action", choices=["depth"])
    rv.add_argument("id")
    rv.set_defaults(func=cmd_review_depth)

    dr = sub.add_parser("drift", help="cited files that changed between design and the build's base commit")
    dr.add_argument("id")
    dr.set_defaults(func=cmd_drift)

    r = sub.add_parser("tech-review", help="record a Technical Review round")
    r.add_argument("id")
    r.add_argument("result", choices=["pass", "fail", "question"])
    r.add_argument("--note")
    r.set_defaults(func=cmd_review)

    b = sub.add_parser("branch", help="create the Intent branch in every plan repo")
    b.add_argument("action", choices=["create"])
    b.add_argument("id")
    b.add_argument("--accept-drift", action="store_true",
                   help="the DEV continues although cited files changed since design (needs --by dev and --note)")
    b.add_argument("--by", choices=["ai", "dev"], default="ai")
    b.add_argument("--note", default="")
    b.set_defaults(func=cmd_branch)

    g = sub.add_parser("gate", help="run the Quality Gate")
    g.add_argument("action", choices=["run"])
    g.add_argument("id")
    g.set_defaults(func=cmd_gate)

    f = sub.add_parser("finding", help="add, resolve, list")
    fsub = f.add_subparsers(dest="action", required=True)
    fa = fsub.add_parser("add")
    fa.add_argument("id")
    fa.add_argument("--severity", required=True, choices=["blocking", "advisory"])
    fa.add_argument("--source", required=True, choices=["code-review", "gate", "output-review"])
    fa.add_argument("--text", required=True)
    fr = fsub.add_parser("resolve")
    fr.add_argument("id")
    fr.add_argument("fid")
    fr.add_argument("--note")
    fl = fsub.add_parser("list")
    fl.add_argument("id")
    fe = fsub.add_parser("escalate", help="take an intent-gap or bad-plan group to the DEV at once")
    fe.add_argument("id")
    fe.add_argument("--group", action="append", required=True, help="a group to escalate; repeat for several")
    fe.add_argument("--ask", help="the question for the DEV (intent-gap, with options) or what to redo (bad-plan)")
    ft = fsub.add_parser("triage", help="record whether a Finding is real, and its root-cause group and route")
    ft.add_argument("id")
    ft.add_argument("fid")
    ft.add_argument("--verdict", required=True, choices=["real", "false"])
    ft.add_argument("--route", choices=["patch", "defer", "intent-gap", "bad-plan"])
    ft.add_argument("--group")
    ft.add_argument("--note")
    ft.add_argument("--title", help="defer: the candidate Story's title")
    ft.add_argument("--app", help="defer: the App it belongs to")
    ft.add_argument("--ac", help="defer: a suggested acceptance criterion")
    ft.add_argument("--evidence", help="defer: where the review found it, as <repo>/<path>:<line>")
    f.set_defaults(func=cmd_finding)

    v = sub.add_parser("verdict", help="the DEV's accept or reject at Output Review")
    v.add_argument("id")
    v.add_argument("result", choices=["accept", "reject"])
    v.add_argument("--reason")
    v.set_defaults(func=cmd_verdict)

    pr = sub.add_parser("pr", help="open the App PRs, check whether they merged, or open the workspace PR")
    pr.add_argument("action", choices=["open", "status", "workspace"])
    pr.add_argument("id")
    pr.set_defaults(func=cmd_pr)

    pb = sub.add_parser("publish", help="plan, local, next, body, page, reconcile, mark")
    pbsub = pb.add_subparsers(dest="action", required=True)
    pp = pbsub.add_parser("plan")
    pp.add_argument("id")
    plc = pbsub.add_parser("local")
    plc.add_argument("id")
    pn = pbsub.add_parser("next", help="the next Technical Record page to write to Confluence, with its body")
    pn.add_argument("id")
    pn.add_argument("app")
    pbd = pbsub.add_parser("body", help="a page's body again, with its attached diagram images")
    pbd.add_argument("id")
    pbd.add_argument("app")
    pbd.add_argument("key")
    pbd.add_argument("--media", action="append", help="<name>=<media id>@<collection>, once per diagram image")
    ppg = pbsub.add_parser("page", help="record the Confluence page a Technical Record page was written to")
    ppg.add_argument("id")
    ppg.add_argument("app")
    ppg.add_argument("key")
    ppg.add_argument("--page-id", required=True)
    prc = pbsub.add_parser("reconcile", help="the DEV approved a merged whole-App diagram or Field Mapping")
    prc.add_argument("id")
    prc.add_argument("app")
    prc.add_argument("kind", help="component, er, or a Field Mapping's mapping-<name>")
    prc.add_argument("--by", default="ai")
    pm = pbsub.add_parser("mark")
    pm.add_argument("id")
    pm.add_argument("target")
    pm.add_argument("status", choices=["ok", "failed"])
    pm.add_argument("--detail")
    pb.set_defaults(func=cmd_publish)

    j = sub.add_parser("jira", help="Status Sync: plan the move of the Intent's Jira issue, record where it is (v2.6)")
    jsub = j.add_subparsers(dest="action", required=True)
    jp = jsub.add_parser("plan", help="the statuses to step through from the issue's current status")
    jp.add_argument("id")
    jp.add_argument("--current", required=True, help="the issue's status now, as the Atlassian MCP reads it")
    js = jsub.add_parser("synced", help="record the issue's status after a sync")
    js.add_argument("id")
    js.add_argument("--status", required=True)
    j.set_defaults(func=cmd_jira)
    return p


def _replace_unencodable() -> None:
    """A console that can't encode a character (such as '→' on a Thai Windows console, cp874) prints '?' for it,
    instead of failing after the command has done its work."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass  # not a text stream we can reconfigure


def _jira_hint(a: argparse.Namespace) -> str:
    """The `jira:` line after a command for one Intent, run on its Intent Branch, whose Jira issue should move
    (v2.6): the stage syncs it at once."""
    iid = getattr(a, "id", None)
    if not iid or a.command in ("jira", "status"):
        return ""
    try:
        cfg = _cfg()
        if not jirasync.enabled(cfg):
            return ""
        t = Trail(cfg, iid, anywhere=True)
        if not t.exists():
            return ""
        intentbranch.require(cfg, t.load())
        return jirasync.hint(cfg, iid)
    except (FactoryError, cfgmod.ConfigError):
        return ""


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    _replace_unencodable()
    as_json = "--json" in argv
    argv = [x for x in argv if x != "--json"]
    args = build_parser().parse_args(argv)
    args.json = as_json
    commits.WARNINGS.clear()
    try:
        _guard(args)
        result = args.func(args)
    except FactoryError as exc:
        error = str(exc) + "".join(f"\n! {w}" for w in commits.WARNINGS)
        if args.json:
            print(json.dumps({"ok": False, "error": error}, ensure_ascii=False))
        else:
            print(f"factoryctl: {error}", file=sys.stderr)
        return exc.exit_code
    code = result.pop("_exit", 0)
    jira = _jira_hint(args)
    if jira:
        result["jira"] = jira
        result["message"] = result.get("message", "ok") + "\n" + jira
    if commits.WARNINGS:
        result["warnings"] = list(commits.WARNINGS)
        result["message"] = result.get("message", "ok") + "".join(f"\n! {w}" for w in commits.WARNINGS)
    if args.json:
        print(json.dumps({"ok": code == 0, **result}, indent=2, ensure_ascii=False))
    else:
        print(result.get("message", "ok"))
    return code
