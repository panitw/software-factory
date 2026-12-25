"""factoryctl command line. Every command prints text, or JSON with --json.

Exit codes: 0 success, 1 refused or failed, 2 configuration error.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from . import config as cfgmod
from . import commits, e2e, escalations, gates, gitutil, intentbranch, jirasync, knowledge, paths, preflight, proof, prs, publish, review, sds, techrecord, upgrade, workspace
from .trail import COMPLEXITY_RULES, LOCKED_CHANGE, STATES, Trail, all_intents, epic_of, waiting_on
from .util import FactoryError, check_epic_key, check_id, read_json


def _cfg(setup: bool = False) -> cfgmod.Config:
    return cfgmod.load(cfgmod.find_workspace(Path.cwd()), setup)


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
        created, updated = workspace.init(root)
        said = ([f"created: {', '.join(created)}"] if created else []) + \
            ([f"updated: {', '.join(updated)}"] if updated else [])
        return {"message": "; ".join(said) or "already initialised; nothing created or changed",
                "created": created, "updated": updated}
    cfg = _cfg(setup=a.action == "add-app")
    if a.action == "checkout":
        result = workspace.checkout(cfg, _split(a.repos))
        lines = ([f"cloned {r}" for r in result["cloned"]] + [f"switched {s}" for s in result["switched"]]
                 + [f"updated {r} from origin" for r in result["updated"]]
                 + [f"left {k}: {v}" for k, v in result["skipped"].items()]
                 + ([f"up to date on its Base Branch: {', '.join(result['current'])}"] if result["current"] else []))
        return {"message": "\n".join(lines) or "every repo is cloned and up to date on its Base Branch", **result}
    if not a.name:
        raise FactoryError("add-app needs an App name")
    if a.list:
        prefix = a.prefix or next((x["prefix"] for x in cfg.apps if x["name"] == a.name), a.name.lower() + "-")
        configured = any(x["name"] == a.name for x in cfg.apps)
        found: list[dict[str, Any]] = []
        msg = []
        if cfg.get("workspace", "git_host") == "github" or not configured:
            found = workspace.discover(cfg, prefix)
            base = cfg.get("workspace", "base_branch")
            lines = [f"  {r['name']} ({r['branch']}" + ("" if r["on_base"] else f"; no {base} branch") + ")"
                     for r in found] or ["  (none)"]
            msg.append(f"repos with prefix '{prefix}':\n" + "\n".join(lines))
        specs = workspace.api_spec_candidates(cfg, a.name) if configured else {}
        msg += _spec_candidate_lines(cfg, specs)
        return {"message": "\n".join(msg) or f"App {a.name}: no OpenAPI files outside api_spec in its write repos",
                "candidates": found, "api_spec_candidates": specs}
    result = workspace.add_app(cfg, a.name, a.prefix, _split(a.repos), _split(a.write) or [], a.root or "",
                               a.space or "", a.api_spec or [], a.gate or [])
    msg = [f"added App {a.name}: {', '.join(result['repos'])}" if result["repos"]
           else f"updated App {a.name}"]
    if result["not_on_base_branch"]:
        msg.append(f"no {result['base_branch']} branch, so the Base Branch is: "
                   + ", ".join(f"{k} {v}" for k, v in result["not_on_base_branch"].items()))
    msg += [f"api_spec of {r}: {', '.join(files)}" for r, files in result["api_spec"].items()]
    msg += [f"gate of {r}: {g['kind']} {json.dumps(g['run'])}" for r, gs in result["gates"].items() for g in gs]
    msg += _spec_candidate_lines(cfg, result["api_spec_candidates"], result["api_spec"])
    result["message"] = "\n".join(msg + [f"next: {result['next']}"])
    return result


def _spec_candidate_lines(cfg: Any, found: dict[str, list[str]], now: dict[str, list[str]] | None = None) -> list[str]:
    """v2.21: the OpenAPI files of each write repo that aren't in its api_spec, for the DEV to choose from."""
    out = []
    for repo, files in found.items():
        has = (now or {}).get(repo) or cfgmod.api_specs(cfg.repos.get(repo, {}))
        what = "OpenAPI files not in its api_spec" if has else "OpenAPI files, and no api_spec"
        out.append(f"{repo}: {what}:\n" + "\n".join(f"  {f}" for f in files)
                   + f"\n  (the ones it serves: add-app {cfg.repos.get(repo, {}).get('app') or '<APP>'} "
                   f"--api-spec {repo}=<file>, once per file)")
    return out


def cmd_config(a: argparse.Namespace) -> Any:
    cfg = _cfg()
    rules = cfg.gate_rules(refresh=a.refresh)
    notes = []
    for entry in cfg.get("knowledge", "tech_gov"):
        if entry["kind"] == "skill":
            notes.append(f"Tech Gov KB skill '{entry['name']}' must be installed in the host agent; if it isn't, "
                         + knowledge.fix_hint(entry))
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
    return {"message": "\n".join(lines), "gate_rules": rules, "notes": notes, "language": language,
            "e2e": cfgmod.e2e_configured(cfg)}


def cmd_knowledge(a: argparse.Namespace) -> Any:
    cfg = _cfg()
    if a.action == "available":
        result = knowledge.available(cfg, a.source, a.refresh)
        lines = [f"skills in {result['source']}" + ("" if result["live"] else " (recommended only)") + ":"] \
            if result["source"] else []
        lines += [f"  [{'x' if s['recommended'] else ' '}] {s['name']}" + (" (in tech_gov)" if s["in_tech_gov"] else "")
                  + (f": {s['description'][:100]}" if s["description"] else "") for s in result["skills"]]
        if result["note"]:
            lines.append(f"! {result['note']}")
        return {"message": "\n".join(lines), **result}
    result = knowledge.install(cfg, a.names)
    lines = [f"installed: {', '.join(result['installed'])}"] if result["installed"] else []
    lines += [f"✗ {', '.join(f['skills'])} from {f['source']}: {f['error']}\n  run it yourself: {' '.join(f['command'])}"
              for f in result["failed"]]
    lines += [f"– {m['name']}: {m['fix']}" for m in result["manual"]]
    if result["installed"]:
        lines.append("commit .agents/skills/, .claude/skills/ and skills-lock.json, so the team gets them too")
    return {"message": "\n".join(lines), **result}


def cmd_upgrade(a: argparse.Namespace) -> Any:
    result = upgrade.run(_cfg(), a.migrate)
    if result["needs_migration"]:
        m = result["needs_migration"]
        return {"message": f"the factory skills ({', '.join(m['skills'])}) were installed from {', '.join(m['from'])}, "
                           f"not {m['to']}: nothing changed. On the DEV's yes, run upgrade --migrate to remove them and "
                           f"install them from {m['to']}", **result}
    before = result["version_before"] or "a version before 2.11"
    after = result["version_after"] or "a version before 2.11"
    lines = [f"factory {before} → {after}" if before != after else f"factory {after}: no new version"]
    if result["changes"]:
        lines.append(f"what changed: {result['changes']}")
    mark = {"updated": "✓", "migrated": "✓", "moved": "✓", "failed": "✗", "manual": "–"}
    for s in result["steps"]:
        lines.append(f"{mark[s['status']]} {s['item']}" + (f": {s['detail']}" if s["detail"] and s["status"] != "updated"
                                                           else ""))
        if s["status"] == "failed" and s["command"]:
            lines.append(f"  run it yourself: {' '.join(s['command'])}")
    if result["to_commit"]:
        lines.append(f"commit {', '.join(result['to_commit'])}, so the team gets the upgrade too")
    if result.get("apps_without_space"):  # v2.16: one Confluence space per App
        lines.append(f"no confluence_space yet: {', '.join(result['apps_without_space'])}: ask for each App's space, "
                     "then 'factoryctl workspace add-app <APP> --space <KEY>'")
    if result.get("legacy_trails"):  # v2.18: Epic folders (ADR-0021)
        n = len(result["legacy_trails"])
        lines.append(f"{n} Intent Trail{'s are' if n > 1 else ' is'} in the layout from before v2.18: run /factory "
                     "housekeeping, which moves each published group into its Epic's folder")
    if result.get("children_held"):  # v2.19 (ADR-0022)
        lines.append("a Child Intent's Confluence pages are now written with its last sibling ([publish] children = "
                     "\"with-parent\", the default): set children = \"each\" in factory.toml to write them at each "
                     "child's Publish, as before")
    lines.append("restart your agent, then run /factory init to check the workspace against this version")
    return {"message": "\n".join(lines), **result}


def cmd_preflight(a: argparse.Namespace) -> Any:
    result = preflight.run(Path.cwd(), deep=a.deep)
    return {"message": preflight.render(result), "_exit": 0 if result["ready"] else 1, **result}


def _status_line(s: dict[str, Any], indent: str = "") -> str:
    reopened = f" (reopen {len(s['reopens'])})" if s.get("reopens") else ""
    archived = " (archived)" if s.get("archived") else ""
    backfill = " (Test Backfill)" if s.get("backfill") else ""
    n = len(s.get("sds_waiting") or [])  # v2.19: delivered Child Intents whose Confluence pages are held
    held = f" · SDS waiting: {n} Child Intent{'s' if n != 1 else ''} delivered" if n else ""
    started = (s.get("sds_publish") or {}).get("written")  # v2.19: a /factory <PARENT> publish under way
    if n and started:
        held += f" ({started} page{'s' if started != 1 else ''} written, not recorded: /factory {s['id']} publish)"
    if s.get("sds_held"):  # v2.19: a published Child Intent whose pages its last sibling writes
        held += f" · SDS pages held for {s['sds_held']}'s last Child Intent"
    return (f"{indent}{s['id']:<{max(14 - len(indent) + 2, len(s['id']) + 1)}} {s['state']:<18} waiting on: "
            f"{s['waiting_on']}{held}  — {s['title']}{backfill}{reopened}{archived}")


def _sds_status(cfg: cfgmod.Config, s: dict[str, Any]) -> None:
    """v2.19: what `status` shows of held Confluence pages, on the parent and on each published Child Intent."""
    s["sds_waiting"] = publish.waiting(cfg, s)
    s["sds_publish"] = sds.children_progress(cfg, s["id"]) if s["sds_waiting"] else {}
    s["sds_held"] = publish.held_for(cfg, s)


def _natural(text: str) -> list[Any]:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]


def _by_epic(items: list[dict[str, Any]]) -> str:
    """The Intents grouped by Epic (v2.18): Epic → Intent → Child Intent, Epics by key, then those with no Epic
    recorded."""
    epics: dict[str, list[dict[str, Any]]] = {}
    titles: dict[str, tuple[str, str]] = {}
    for s in items:
        key = s["epic"]["key"] if s.get("epic") else ""
        epics.setdefault(key, []).append(s)
        if key and not s.get("parent"):
            newest = titles.get(key, ("", key))
            if s.get("updated_at", "") >= newest[0]:
                titles[key] = (s.get("updated_at", ""), s["epic"].get("title") or key)
    lines = []
    for key in sorted(epics, key=lambda k: (k == "", _natural(k))):
        lines.append(f"{key}  {titles.get(key, ('', key))[1]}" if key else "No Epic")
        members = sorted(epics[key], key=lambda s: _natural(s["id"]))
        lines += [_status_line(s, "  " * (2 + s["id"].count(".") - 1)) for s in members]
    return "\n".join(lines)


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


def _brief(cfg: Any, items: list[dict[str, Any]], hidden: int, here: str, others: list[Any], ahead: int) -> dict[str, Any]:
    """`status --brief` (v2.30): what `/factory` needs to find its way, in a few lines however many Intents have been
    published. The full list stays as it was, since other programs read it."""
    # a published Intent stays listed while it waits on something, such as its workspace pull request
    left = [s for s in items if s["state"] != "published" or not s["waiting_on"].startswith("nothing")]
    done = len(items) - len(left)
    msg = "\n".join(_status_line(s) for s in left) or "no Intents under way"
    if done or hidden:
        msg += f"\n{done + hidden} published, with nothing left to do (status lists them)"
    notes = "".join(_draft_note(cfg, s) + _jira_note(cfg, s) for s in items)
    if others:
        notes += f"\n{len(others)} in progress on other Intent Branches: {', '.join(e['id'] for e in others)}"
    return {"message": msg + notes + commits.unpushed_note(ahead) + intentbranch.unpushed_note(cfg),
            "intents": [{k: s[k] for k in ("id", "state", "parent", "waiting_on") if s.get(k)} for s in left],
            "published": done + hidden, "branch": here,
            "in_progress": [{"id": e["id"], "branch": e["branch"]} for e in others], "trail_unpushed": ahead,
            "language": cfg.get("workspace", "language"), "factory_version": upgrade.version(cfg),
            "e2e": cfgmod.e2e_configured(cfg)}


def cmd_status(a: argparse.Namespace) -> Any:
    cfg = _cfg()
    if a.id and a.brief:
        raise FactoryError("--brief is for the list of all Intents: leave out the ID")
    if a.id:
        t = Trail(cfg, a.id)
        if not t.state_path.exists() and intentbranch.active(cfg):
            there = next((e for e in intentbranch.in_progress(cfg) if e["id"] == a.id), None)
            if there:
                raise FactoryError(f"{a.id} is in progress on its Intent Branch {there['branch']}, not on this "
                                   f"branch: `factoryctl intent checkout {a.id}` to go on with it here")
        state = t.load()
        if paths.is_archived(cfg, a.id):
            state["archived"] = True
        state["epic"], state["epic_recorded"] = epic_of(cfg, state)
        state["trail"] = t.dir.relative_to(cfg.root).as_posix()
        state["waiting_on"] = _waiting_on(cfg, state)
        _sds_status(cfg, state)
        state["changed_since_review"] = t.changed_since_review(state)
        state["locked_changes"] = t.locked_changes(state)
        srid, sr = techrecord.service_request_id(t)  # v2.16: the change record the Intent is filed under
        state["service_request"] = {"id": srid, "title": sr["sr_title"], "squad": sr["squad"], "found": bool(sr["sr"])}
        ahead = commits.unpushed(cfg)
        locked = "".join("\n! " + LOCKED_CHANGE.format(part=part) for part in state["locked_changes"])
        return {"message": _status_line(state) + locked + _draft_note(cfg, state) + _jira_note(cfg, state)
                + commits.unpushed_note(ahead) + intentbranch.unpushed_note(cfg),
                **state, "trail_unpushed": ahead, "language": cfg.get("workspace", "language"),
                "factory_version": upgrade.version(cfg), "e2e": cfgmod.e2e_configured(cfg)}
    items = all_intents(cfg, archived=a.all)
    for s in items:
        s["waiting_on"] = _waiting_on(cfg, s)
        _sds_status(cfg, s)
    ahead = commits.unpushed(cfg)
    msg = (_by_epic(items) or "no Intents yet") + "".join(_draft_note(cfg, s) for s in items)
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
    if a.brief:
        return _brief(cfg, items, hidden, here, others, ahead)
    return {"message": msg, "intents": items, "archived": hidden, "trail_unpushed": ahead, "branch": here,
            "in_progress": others, "language": cfg.get("workspace", "language"),
            "factory_version": upgrade.version(cfg), "e2e": cfgmod.e2e_configured(cfg)}


def cmd_housekeeping(a: argparse.Namespace) -> Any:
    from . import housekeeping
    cfg = _cfg()
    epics: dict[str, Any] = {}
    for iid, key, kind, title in a.epic:
        check_id(iid)
        if kind.strip().casefold() != "epic":
            raise FactoryError(f"--epic {iid}: Jira shows its parent {key} as {kind!r}, not an Epic. Every Source "
                               "Issue belongs to an Epic: ask the DEV to set it in Jira, or give --no-epic")
        epics[iid] = {"key": check_epic_key(key), "title": title.strip() or key}
    for iid in a.no_epic:
        if iid in epics:
            raise FactoryError(f"{iid} has both --epic and --no-epic")
        epics[check_id(iid)] = None
    result = housekeeping.run(cfg, apply=a.apply, epics=epics)
    return {"message": housekeeping.describe(result, cfg), **result}


def cmd_intent(a: argparse.Namespace) -> Any:
    cfg = _cfg()
    t = Trail(cfg, a.id)
    if a.action == "new":
        state = t.create(a.kind or "", a.title, a.source or "", a.issue_type or "", backfill=a.backfill, by=a.by,
                         epic=a.epic, epic_type=a.epic_type, epic_title=a.epic_title)
        what = f"{state['kind']}, {state['source_type']} source" + (", a Test Backfill" if a.backfill else "")
        branch = state.get("workspace_branch")
        on = f"; the workspace is on its Intent Branch {branch}" if branch else ""
        trail = t.dir.relative_to(cfg.root).as_posix()
        return {"message": f"created {a.id} ({what}) in Epic {state['epic']['key']}, trail {trail}{on}", **state,
                "trail": trail}
    if a.action == "epic":
        t = Trail(cfg, a.id, anywhere=True)  # at Publish, maybe from a Child Intent's branch, like its rollup
        state = t.set_epic(a.epic, a.epic_type, a.epic_title)
        old = (state.get("epic_changes") or [{}])[-1].get("from")
        msg = (f"{a.id}: Epic {old or 'none'} → {state['epic']['key']}. Housekeeping moves its group into "
               f"intents/{state['epic']['key']}/ once every member is published and merged into the Base Branch; "
               "status lists it under its new Epic already" if state["changed"]
               else f"{a.id}: Epic {state['epic']['key']}, as recorded")
        return {"message": msg, **state}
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
    from . import inputs
    t = Trail(_cfg(), a.id)
    result = review.write_diff(t, a.since_review)
    if "report_files" in result:
        result["input_files"] = {lens: inputs.write(t, lens, fix=True)["file"] for lens in result["report_files"]}
    def plural(n: int, word: str) -> str:
        return f"{n} {word}" + ("" if n == 1 else "s")
    lines = [f"{r['patch']}: {plural(r['code_files'], 'file')}, {r['changed_lines']} changed lines; "
             f"tests: {plural(r['test_files'], 'file')}, {r['test_lines']} lines" for r in result["repos"].values()]
    return {"message": "\n".join(lines), **result}


def cmd_coverage(a: argparse.Namespace) -> Any:
    cfg = _cfg()
    if a.all or not a.id:
        from . import techrecord  # v2.13: every App's delivered Intents and their tests, from the ledgers
        pages = {app["name"]: techrecord.tests_page(cfg, app["name"], techrecord.load_ledger(cfg, app["name"])["current"],
                                                    linked=False)
                 for app in cfg.apps if techrecord.ledger_file(cfg, app["name"]).is_file()}
        body = "\n".join(f"## {app}\n\n{text}" for app, text in pages.items()) or "no Intent is published to an App's SDS yet"
        return {"message": body, "apps": pages}
    t = Trail(cfg, a.id)
    t.load()
    result = e2e.report(t)
    note = (f"\n\n! no test covers {', '.join(result['uncovered'])} yet" if result["uncovered"] else "")
    from . import supersede  # v2.14: the earlier Intents' tests this Intent changed or removed, for the Review Pack
    earlier = supersede.earlier_tests(t, supersede.changes_of(t))
    if earlier:
        note += "\n\nEarlier Intents' tests this Intent changes:\n" + "\n".join(
            f"- {e['repo']}/{e['file']} {e['test']} ({e['status']}): "
            + ", ".join(r["row"] + (" superseded" if r["superseded"] else "") for r in e["rows"]) for e in earlier)
    return {"message": result["markdown"] + note, **result, "earlier_tests": earlier}


def cmd_e2e(a: argparse.Namespace) -> Any:
    """[e2e] setup (v2.12): install the End-to-End Suite's dependencies on this machine. /factory init runs it.
    run (v2.14): the suite as the gate runs it, against the Apps as they are on this Intent's branches, recording
    nothing: build runs a workspace task's tests with it before the Quality Gate."""
    cfg = _cfg()
    if a.action == "run":
        if not a.id:
            raise FactoryError("e2e run needs the Intent: factoryctl e2e run <ID>")
        Trail(cfg, a.id).load()
        if not e2e.suite_steps(cfg):
            raise FactoryError("factory.toml has no [e2e] to run: set the suite up with /factory init")
        rules = cfg.gate_rules()
        ran = gates.run_suite(cfg, rules, [re.compile(p) for p in rules["secret_patterns"]], repeat=e2e.repeats(cfg))
        lines = [f"  {'✓' if r['passed'] else '✗'} {r['kind'].removeprefix('e2e-')}"
                 + (" (second run, changed tests)" if r.get("second_run") else "")
                 + f": {' '.join(r['run'])} ({r['reason']})" for r in ran]
        failed = [r for r in ran if not r["passed"]]
        tails = ["", *("\n".join(r["output"].strip().splitlines()[-30:]) for r in failed)] if failed else []
        head = (f"{a.id}: End-to-End Suite failed" if failed else f"{a.id}: End-to-End Suite passed") + \
            " (not a Quality Gate round: nothing recorded)"
        if any(r.get("second_run") for r in failed):
            tails.insert(0, f"! {gates.SECOND_RUN}")
        return {"message": "\n".join([head, *lines, *tails]), "ran": ran, "passed": not failed,
                **({"_exit": 1} if failed else {})}
    if not cfg.data["e2e"]["setup"]:
        return {"message": "no [e2e] setup in factory.toml: nothing to install", "ran": [], "state": "none"}
    patterns = [re.compile(p) for p in cfg.gate_rules()["secret_patterns"]]
    ran = gates.run_setup(cfg, patterns)
    failed = next((r for r in ran if not r["passed"]), None)
    lines = [f"  {'✓' if r['passed'] else '✗'} {' '.join(r['run'])} ({r['reason']})" for r in ran]
    if failed:
        tail = "\n".join(failed["output"].strip().splitlines()[-15:])
        head = "End-to-End Suite setup failed: the suite can't run on this machine until it passes"
        return {"message": "\n".join([head, *lines, tail]), "ran": ran, "state": e2e.setup_state(cfg), "_exit": 1}
    return {"message": "\n".join(["End-to-End Suite set up", *lines]), "ran": ran, "state": "ok"}


def cmd_proof(a: argparse.Namespace) -> Any:
    """Proof (v2.24, ADR-0026): what shows people that each acceptance criterion holds."""
    t = Trail(_cfg(), a.id)
    if a.action in ("up", "down"):
        result = proof.stack(t, a.action == "up")
        lines = [f"  {'✓' if r['passed'] else '✗'} {r['kind'].removeprefix('e2e-')}: {' '.join(r['run'])} ({r['reason']})"
                 for r in result["ran"]]
        if result["failed"]:
            tail = "\n".join(result["failed"]["output"].strip().splitlines()[-30:])
            return {"message": "\n".join([f"{a.id}: proof {a.action} failed", *lines, tail]), **result, "_exit": 1}
        said = "the Apps are up" if a.action == "up" else "the Apps are down"
        if not result["ran"]:
            said = f"[e2e] has no {'start' if a.action == 'up' else 'stop'}: the Apps are expected to be running already"
        where = [f"  {k} = {v}" for k, v in result["urls"].items()] if a.action == "up" else []
        return {"message": "\n".join([f"{a.id}: {said}", *lines, *where]), **result}
    if a.action == "attach":
        result = proof.attach_plan(t)
        if not result["issue"]:
            lines = [f"{a.id}: nothing to attach to Jira: {result['reason']}"]
        else:
            lines = [f"{a.id}: Proof round {result['round']}, {len(result['files'])} file(s) for {result['issue']}"
                     + (f" (start the comment with \"Child Intent {result['child']}\")" if result["child"] else "")]
        lines += [f"  {f['path']} ({', '.join(f['acs'])}, {proof.RESULT_LABELS[f['result']]})" for f in result["files"]]
        lines += [f"  left out: {f['file']}: {f['why']}" for f in result["left_out"]]
        return {"message": "\n".join(lines), **result}
    if a.action == "run":
        result = proof.run(t)
    elif a.action == "add":
        result = proof.add(t, _split(a.ec) or [], a.file or [], a.note, a.failed)
    elif a.action == "none":
        result = proof.none(t, a.ac, a.reason)
    elif a.action == "drop":
        result = proof.drop(t, a.proof)
    elif a.action == "attached":
        result = proof.attached(t, a.file or [])
    else:
        result = proof.report(t)
    lines = [result["markdown"]]
    if result["broken"]:
        lines.append(f"! the suite couldn't run ({result['broken']}), which says nothing about the code: fix that and "
                     f"run factoryctl proof run {a.id} again")
    if result["failed"]:
        lines.append(f"! failed: {', '.join(result['failed'])}. Say so at the top of the Review Pack")
    if result["flaky"]:
        lines.append(f"! failed on the first run, so the suite ran twice: {', '.join(result['flaky'])}")
    for m in result["missing"]:
        lines.append(f"missing {m['ac']}:" + "".join(f"\n  {r['ec']}: {r['case']}" for r in m["rows"]))
    if result["folder"]:
        lines.append(f"files: {result['folder']}")
    return {"message": "\n".join(lines), **result}


def cmd_review_depth(a: argparse.Namespace) -> Any:
    t = Trail(_cfg(), a.id)
    if a.action != "checked" and (a.lens or a.report or a.fix or a.via):
        raise FactoryError("--lens, --report, --fix and --via are for review checked")
    if a.action == "reports":
        state = t.load()
        return {"message": review.reports_table(state), "reports": state.get("lens_reports") or []}
    if a.action == "checked":
        if not a.lens:
            raise FactoryError("review checked needs --lens")
        source = a.report or str(review.report_file(t, a.lens, a.fix))  # v2.30: the file review depth named
        try:
            text = (sys.stdin.buffer.read() if source == "-" else Path(source).read_bytes()).decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise FactoryError(f"cannot read the report {source}: {exc}") from exc
        result = review.checked(t, a.lens, text, a.fix, a.via or "lens")
        head = f"{a.id}: {a.lens}" + (" (fix)" if a.fix else "")
        lines = [f"{head} left out {len(result['missing'])} changed file(s): review these too, then record that report the same way"
                 if result["missing"] else f"{head} accounted for every changed file"]
        lines += [f"  {f}" + (" (skipped without a reason)" if f in result["unexplained"] else "") for f in result["missing"]]
        lines += [f"  skipped: {f}: {why}" for f, why in result["skipped"].items()]
        lines.append(f"kept as {result['file']} ({result['findings']} finding(s))")
        lines += [f"  recorded as {f['id']} {f['severity']}" for f in result["added"]]
        return {"message": "\n".join(lines), **result, "_exit": 1 if result["missing"] else 0}
    from . import inputs
    result = review.depth(t)
    result["input_files"] = {lens: inputs.write(t, lens)["file"] for lens in result["lenses"]}
    run = f"\nlenses: {', '.join(result['lenses'])}; each records its own report with review checked" if result["lenses"] else ""
    return {"message": f"{a.id}: {result['depth']} review ({result['reason']})" + run, **result}


def cmd_inputs(a: argparse.Namespace) -> Any:
    from . import inputs
    result = inputs.write(Trail(_cfg(), a.id), a.role, a.fix)
    lines = [f"{result['file']} ({result['bytes'] // 1024 + 1} KB)"] + [f"  not copied: {p}" for p in result["not_copied"]]
    return {"message": "\n".join(lines), **result}


def cmd_draft(a: argparse.Namespace) -> Any:
    from . import drafts
    result = drafts.write(Trail(_cfg(), a.id), a.kind, a.again)
    left = "\n".join(f"  - {what}" for what in result["fill"])
    return {"message": f"drafted {result['file']}\n" + (
        f"replace each `<!-- fill: … -->` in it with what it asks for:\n{left}" if left else "nothing is left to fill in"), **result}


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
    where = (f"in {', '.join(result['repos'])}" if result["repos"]
             else "in the workspace only (a Test Backfill changes no App repo)")
    return {"message": f"{a.id}: {result['branch']} {where} → building", **result}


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
        f = t.add_finding(a.severity, a.source, a.text)  # what a lens reports is added by review checked (v2.30)
        return {"message": f"{a.id} {f['id']} {f['severity']} ({f['source']})", **f}
    if a.action == "resolve":
        done = t.resolve_findings(a.fid, a.note or "")
        return {"message": f"{a.id} {', '.join(f['id'] for f in done)} resolved", **done[0], "resolved": done}
    if a.action == "escalate":
        state = t.escalate_groups(a.group, a.ask or "", a.decided)
        return {"message": f"{a.id} → escalated ({state['escalation']['route']}, {', '.join(a.group)})"
                + (f"; the reject decided it: factoryctl intent advance {a.id} solution-proposed --by dev" if a.decided else ""),
                **state}
    if a.action == "triage" and a.file:
        if a.fid or any(getattr(a, k) for k in ("verdict", "route", "group", "note", "title", "app", "why", "ac", "evidence")):
            raise FactoryError("finding triage takes a Finding with its options, or --file, not both")
        if not Path(a.file).is_file():
            raise FactoryError(f"no file {a.file}")
        done = t.triage_findings(read_json(Path(a.file)))
        return {"message": "\n".join(f"{a.id} {f['id']} {f['verdict']}"
                                     + (f" → {f['route']} (group {f['group']})" if f.get("route") else "") for f in done),
                "triaged": done}
    if a.action == "triage":
        if not a.fid or not a.verdict:
            raise FactoryError("finding triage needs a Finding and --verdict, or --file for several Findings")
        story = {"title": a.title, "app": a.app, "why": a.why, "ac": a.ac, "evidence": a.evidence}
        f = t.triage_finding(a.fid, a.verdict, a.route or "", a.group or "", a.note or "", story)
        routed = f" → {f['route']} (group {f['group']})" if f.get("route") else ""
        return {"message": f"{a.id} {f['id']} {f['verdict']}{routed}", **f}
    items = t.findings()
    msg = "\n".join(f"{f['id']} {f['status']:<8} {f['severity']:<8} {f['source']:<13} "
                    f"{(f.get('verdict') or '') + ('/' + f['route'] if f.get('route') else ''):<16} {f['text']}" for f in items)
    return {"message": msg or "no Findings", "findings": items}


def cmd_verdict(a: argparse.Namespace) -> Any:
    cfg = _cfg()
    if a.note and a.result != "accept":
        raise FactoryError("--note is for an accept: what PO, BA and QA confirmed. A reject gives --reason")
    state = Trail(cfg, a.id).verdict(a.result, (a.note if a.result == "accept" else None) or a.reason or "",
                                     gitutil.user_name(cfg.root))
    if a.result == "accept":
        noted = " with what was confirmed" if state["verdict"].get("note") else ""
        msg = f"{a.id}: accept recorded (by {state['verdict']['by']}){noted}; next: factoryctl pr open {a.id}"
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
        local = all(v.startswith("local branch ") for v in result["prs"].values())  # no git host: nothing opened
        head = "to merge (no pull request opened: git_host is not github):" if local else "opened:"
        return {"message": head + "\n" + "\n".join(f"  {k}: {v}" for k, v in result["prs"].items()), **result}
    result = prs.pr_status(t)
    lines = [f"{a.id}: {result['state']}"] + [f"  {k}: {v}" for k, v in result["prs"].items()]
    return {"message": "\n".join(lines), **result}


def _how(result: dict[str, Any]) -> str:
    """How to write the page `publish next` gives, in the words of factory-accept's step 2."""
    under = f"under page {result['parent_id']}"
    if result.get("adopt") == "keep":
        return (f"a people's page of the template: if a child page titled exactly this is {under}, don't write it, "
                "only record its ID; else create it there")
    if result["page_id"]:
        return f"update page {result['page_id']}" + (f", and move it {under}" if result.get("move") else "")
    return (f"look {under} for a child page titled exactly this: update it if its body has the factory's banner, else "
            "ask the DEV first; if there is none, create it there")


def _recorded(a: argparse.Namespace, result: dict[str, Any], following: Any) -> dict[str, Any]:
    """What `publish page` answers. With --next (v2.30) it holds the page to write next as well, as `publish next`
    gives it, so a page costs the agent two steps instead of three."""
    message = f"{a.key} → page {a.page_id}; {result['remaining']} left. next: {result['next']}"
    if not a.next:
        return {"message": message, **result}
    try:
        page = following()
    except FactoryError as exc:  # the page is recorded all the same, so this command didn't fail
        return {"message": f"{message}\n! the next page can't be given: {exc}", **result}
    if not page["done"]:
        how = _how(page) if "parent_id" in page else f"update page {page['page_id']}"
        message += f"\n{page['key']}: {page['title']}\n{how}\n(run with --json for the body)"
    return {"message": message, **result, "next_page": page}


def _page_ids(items: list[str]) -> dict[str, str]:
    ids: dict[str, str] = {}
    for item in items:
        key, sep, page_id = item.rpartition("=")
        if not (sep and key and page_id):
            raise FactoryError(f"a page to record is '<key>=<page id>', not {item!r}")
        if key in ids:
            raise FactoryError(f"{key} is given twice")
        ids[key] = page_id
    return ids


def _pages(a: argparse.Namespace, record: Any, following: Any) -> dict[str, Any]:
    """`publish pages` (v2.31, ADR-0035): record the pages just written, then give every page that can be written now."""
    ids = _page_ids(a.written)
    result: dict[str, Any] = {}
    lines = []
    if ids:
        result = {"recorded": ids, **record(ids)}
        lines.append(f"recorded {len(ids)} page{'s' if len(ids) != 1 else ''}; {result['remaining']} left")
    try:
        given = following()
    except FactoryError as exc:
        if not ids:
            raise
        # the pages are recorded all the same, so this command didn't fail
        return {"message": f"{lines[0]}\n! the next pages can't be given: {exc}", **result}
    if given["done"]:
        lines.append(f"every {a.app} page of {a.id} is written: {given['next']}")
    else:
        lines += [f"{p['key']}: {p['title']}\n  {_how(p)}" for p in given["pages"]]
        lines += [f"next: {given['next']}", "(run with --json for the bodies)"]
    return {"message": "\n".join(lines), **result, **given}


def cmd_publish(a: argparse.Namespace) -> Any:
    cfg = _cfg()
    if a.action in ("review", "release"):  # v2.16: a Service Request's review or release, on a branch of its own
        result = sds.review(cfg, a.id, a.by, a.date or "") if a.action == "review" else \
            sds.release(cfg, a.id, a.chn, a.date or "")
        lines = [f"{a.id} {result['recorded']} in the SDS of {', '.join(result['apps'])}, on {result['branch']}",
                 f"pull request: {result['pr']}"] + ([f"next: {result['next']}"] if result.get("next") else [])
        return {"message": "\n".join(lines), **result}
    run = sds.children_run(cfg, a.id) if a.action in ("next", "page", "pages", "mark", "body") else ""  # v2.19: <PARENT> publish
    if run:
        if a.action == "body":
            html = sds.body_children(cfg, run, a.app, a.key)
            return {"message": html, "html": html}
        if a.action == "next":
            result = sds.next_children(cfg, run, a.app)
            if result["done"]:
                return {"message": f"every {a.app} page of {a.id} is written: {result['next']}", **result}
            how = _how(result)
            return {"message": f"{result['key']}: {result['title']}\n{how}\n(run with --json for the body)", **result}
        if a.action == "pages":
            return _pages(a, lambda ids: sds.pages_children(cfg, run, a.app, ids),
                          lambda: sds.next_pages_children(cfg, run, a.app))
        if a.action == "page":
            return _recorded(a, sds.page_children(cfg, run, a.app, a.key, a.page_id),
                             lambda: sds.next_children(cfg, run, a.app))
        result = sds.mark_children(cfg, run, a.target, a.status, a.detail or "")
        return {"message": f"{a.id} {a.target} = {a.status}; next: {result['next']}", **result}
    if a.action in ("next", "page", "pages", "mark") and sds.is_service_request(cfg, a.id):
        if a.action == "next":
            result = sds.next_page(cfg, a.id, a.app)
            if result["done"]:
                return {"message": f"every {a.app} page of {a.id} is written: {result['next']}", **result}
            return {"message": f"{result['key']}: {result['title']}\nupdate page {result['page_id']}\n"
                               "(run with --json for the body)", **result}
        if a.action == "pages":
            return _pages(a, lambda ids: sds.record_pages(cfg, a.id, a.app, ids),
                          lambda: sds.next_pages(cfg, a.id, a.app))
        if a.action == "page":
            return _recorded(a, sds.record_page(cfg, a.id, a.app, a.key, a.page_id),
                             lambda: sds.next_page(cfg, a.id, a.app))
        result = sds.mark(cfg, a.id, a.target, a.status, a.detail or "")
        return {"message": f"{a.id} {a.target} = {a.status}; next: {result['next']}", **result}
    t = Trail(cfg, a.id)
    if a.action == "plan" and t.state_path.exists() and t.load()["state"] == "broken-down":  # v2.19
        result = sds.plan_children(cfg, a.id)
        lines = [f"{a.id}: the SDS pages of {', '.join(result['children'])}, held until now"] + \
                [f"  confluence:{app}: {n} page{'s' if n != 1 else ''} to write" for app, n in result["pages"].items()]
        lines += [f"! {p['app']} {p['title']}: {p['kb']} KB, over [publish] warn_page_kb "
                  f"({cfg.get('publish', 'warn_page_kb')})" for p in result.get("large_pages", [])]
        lines += [f"note: {n}" for n in result.get("notes", [])]
        return {"message": "\n".join(lines + [f"next: {result['next']}"]), **result}
    if a.action == "plan":
        record = publish.plan(t)
        lines = [f"  {k}: {v['status']}" + (f" ({v['pages']} page{'s' if v['pages'] != 1 else ''} to write)"
                                           if "pages" in v and v["status"] != "ok" else "")
                 + (f" ({v['note']})" if v.get("note") else "")
                 for k, v in record["targets"].items()]
        lines += [f"! {p['app']} {p['title']}: {p['kb']} KB, over [publish] warn_page_kb "
                  f"({cfg.get('publish', 'warn_page_kb')})" for p in record.get("large_pages", [])]
        return {"message": f"{a.id} Publish targets:\n" + "\n".join(lines), **record}
    if a.action == "comment":
        result = publish.comment(t, a.max)
        short = f"\n! left out, being too long: {', '.join(result['left_out'])}" if result["left_out"] else ""
        return {"message": f"{result['target']}: {result['chars']} characters{short}\n(run with --json for the body)",
                **result}
    if a.action == "local":
        result = publish.publish_local(t)
        lines = [f"  wrote {k} → {v}" for k, v in result["written"].items()] or ["  no local targets pending"]
        return {"message": "\n".join(lines) + f"\n{a.id}: {result['state']}", **result}
    if a.action == "next":
        result = publish.next_page(t, a.app)
        if result["done"]:
            return {"message": f"every {a.app} page is written: {result['next']}", **result}
        how = _how(result)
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
    if a.action == "pages":
        return _pages(a, lambda ids: publish.record_pages(t, a.app, ids), lambda: publish.next_pages(t, a.app))
    if a.action == "page":
        return _recorded(a, publish.record_page(t, a.app, a.key, a.page_id), lambda: publish.next_page(t, a.app))
    if a.action == "reconcile":
        result = publish.reconcile(t, a.app, a.kind, a.by)
        return {"message": f"{a.id}: {a.app}'s {a.kind} diagram is merged with {result['with']}'s change; "
                           f"run publish plan {a.id} again", **result}
    record = publish.mark(t, a.target, a.status, a.detail or "")
    return {"message": f"{a.id} {a.target} = {a.status} → {record['state']}", **record}


def cmd_sds(a: argparse.Namespace) -> Any:
    cfg = _cfg(setup=True)
    if a.action == "scaffold":
        result = sds.scaffold(cfg, a.app, _split(a.have) or [])
        lines = [f"  {p['key']}: {p['title']} (under {p['parent'] or 'the space or the page the DEV names'})"
                 for p in result["pages"]] or ["  none: every page of the template is there"]
        return {"message": f"{a.app}'s space lacks:\n" + "\n".join(lines) + f"\nnext: {result['next']}", **result}
    if a.action == "sequences":
        result = sds.sequences(cfg, a.app)
        lines = ([f"  {u['intent']} {u['file']} ({u['path']})" for u in result["untied"]] or ["  none"])
        gaps = [f"  {m}" for m in result["without"]] or ["  none"]
        left = (f"\n{len(result['declined'])} more left on their Intent's page by the DEV (v2.23)"
                if result["declined"] else "")
        return {"message": f"{a.app}: sequence diagrams no method shows:\n" + "\n".join(lines) + left
                + "\nmethods with no sequence diagram:\n" + "\n".join(gaps) + f"\nnext: {result['next']}", **result}
    if a.action in ("tie", "untie") and a.none:  # v2.23
        result = sds.no_method(cfg, a.app, a.id, a.file, undo=a.action == "untie")
        what = "left on its Intent's page only" if result["none"] else "asked about again"
        return {"message": f"{a.id} {result['file']}: {what}{'' if result['changed'] else ' (no change)'}; "
                           f"next: {result['next']}", **result}
    if a.action == "tie":
        result = sds.tie(cfg, a.app, a.id, a.file, a.api)
        return {"message": f"{result['method']} shows {', '.join(result['shown'])}"
                           f"{'' if result['changed'] else ' (no change)'}; next: {result['next']}", **result}
    if a.action == "pages":  # v2.22
        result = sds.pages(cfg, a.app)
        lines = [f"  {p['key']}: {p['title']}" for p in result["pages"]]
        head = (f"{a.app}: {len(lines)} page{'s' if len(lines) != 1 else ''} under 4.6 to write" if lines
                else f"{a.app}: no page under 4.6 to write")
        return {"message": "\n".join([head] + lines + [f"next: {result['next']}"]), **result}
    if a.action == "untie":
        result = sds.untie(cfg, a.app, a.id, a.file, a.api)
        return {"message": f"{result['method']} shows {', '.join(result['shown']) or 'no sequence diagram'}; "
                           f"next: {result['next']}", **result}
    result = sds.record(cfg, a.app, a.key, a.page_id)
    return {"message": f"{a.app} {a.key} → page {a.page_id}; next: {result['next']}", **result}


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
           ("publish", "local"), ("publish", "next"), ("publish", "page"), ("publish", "pages"), ("publish", "reconcile"), ("publish", "mark"),
           ("jira", "synced"), ("e2e", "run"), ("proof", None), ("draft", None)}


def _guard(a: argparse.Namespace) -> None:
    action = getattr(a, "action", None)
    if (a.command, action) not in GUARDED and (a.command, None) not in GUARDED:
        return
    if not getattr(a, "id", None):
        return  # the command itself says it needs one
    cfg = _cfg()
    if a.command == "publish" and sds.is_service_request(cfg, a.id):
        return  # v2.16: the pages of a review or release, which change no trail
    t = Trail(cfg, a.id)
    if a.command == "publish" and (sds.children_run(cfg, a.id) or (
            action == "plan" and t.exists() and t.load()["state"] == "broken-down")):
        return  # v2.19: a parent's held Child Intents, recorded on a branch of their own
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
                   help="add-app: the root page of the App's SDS in Confluence, as a link or an ID")
    w.add_argument("--space", help="add-app: the App's own Confluence space key (v2.16)")
    w.add_argument("--api-spec", action="append", metavar="REPO=PATH",
                   help="add-app: an OpenAPI file the repo serves, its api_spec; give it once per file (v2.21)")
    w.add_argument("--gate", action="append", nargs=3, metavar=("REPO", "KIND", "ARGV"),
                   help="add-app: a gate of the repo, its kind (test, lint, api-spec, ...) and the DEV's command as "
                        "a JSON array of strings, such as '[\"make\", \"test\"]'; once per gate (v2.22)")
    w.set_defaults(func=cmd_workspace)

    up = sub.add_parser("upgrade", help="bring the factory skills, Tech Gov skills and git caches to their latest "
                        "versions (v2.11)")
    up.add_argument("--migrate", action="store_true", help="the DEV agreed to reinstall the factory skills from the "
                    "factory's repository")
    up.set_defaults(func=cmd_upgrade)

    kn = sub.add_parser("knowledge", help="available, install: the Tech Gov KB's skills from the Skill Marketplace "
                        "(v2.9)")
    kn.add_argument("action", choices=["available", "install"])
    kn.add_argument("names", nargs="*", help="install: the Tech Gov skills to install, each a skill entry in "
                    "[knowledge] tech_gov")
    kn.add_argument("--source", help="available: owner/repo or git URL of the marketplace")
    kn.add_argument("--refresh", action="store_true", help="available: fetch the marketplace again")
    kn.set_defaults(func=cmd_knowledge)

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
    s.add_argument("--brief", action="store_true", help="v2.30: only what is under way, for an agent finding its way")
    s.set_defaults(func=cmd_status)

    hk = sub.add_parser("housekeeping", help="archive older published Intents and delete merged Intent Branches "
                        "(a dry run without --apply)")
    hk.add_argument("--apply", action="store_true", help="do what the dry run listed")
    hk.add_argument("--epic", nargs=4, action="append", default=[], metavar=("ID", "KEY", "TYPE", "TITLE"),
                    help="v2.18: the Epic of a top-level Intent from before v2.18, as Jira shows its parent "
                         "(TYPE as Jira names it: it must be Epic)")
    hk.add_argument("--no-epic", action="append", default=[], metavar="ID",
                    help="v2.18: a top-level Intent from before v2.18 whose Source Issue has no Epic: its trail "
                         "goes in intents/_no-epic/")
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
    n.add_argument("--backfill", action="store_true", help="v2.13: a Test Backfill, which adds End-to-End Suite tests "
                   "for behaviour the Apps already have and changes no App repo; the DEV's decision (--by dev)")
    n.add_argument("--by", choices=["ai", "dev"], default="ai")
    n.add_argument("--epic", default="", help="v2.18: a Jira Source Issue's parent Epic, its key (a markdown one's is "
                   "its epic front matter). Every Source Issue belongs to an Epic, and its trail goes in "
                   "intents/<EPIC>/")
    n.add_argument("--epic-type", default="", help="the parent's issue type, as Jira names it: it must be Epic")
    n.add_argument("--epic-title", default="", help="the Epic's summary, as Jira shows it")
    ep = isub.add_parser("epic", help="v2.18: record the Epic Jira shows as a top-level Intent's parent, at Publish")
    ep.add_argument("id")
    ep.add_argument("epic", nargs="?", default="",
                    help="the parent's key; leave it out when Jira shows no parent (the helper then refuses)")
    ep.add_argument("--epic-type", default="", help="the parent's issue type, as Jira names it: it must be Epic")
    ep.add_argument("--epic-title", default="")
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

    rv = sub.add_parser("review", help="the Code Review depth for the Intent's diff, and what each Review Lens checked")
    rv.add_argument("action", choices=["depth", "checked", "reports"])
    rv.add_argument("id")
    rv.add_argument("--lens", choices=sorted({n for names in review.LENSES.values() for n in names}),
                    help="checked: the lens whose report this is")
    rv.add_argument("--report", metavar="FILE", help="checked: the lens's report as it gave it, by default the file review "
                                                    "depth or diff --since-review named for it; - reads standard input")
    rv.add_argument("--fix", action="store_true", help="checked: a review of the fix diff (diff --since-review)")
    rv.add_argument("--via", choices=list(review.VIA), help="checked: who hands the report over: lens (the default), "
                    "relayed (the main agent, with the lens's words) or inline (the main agent reviewed as the lens)")
    rv.set_defaults(func=cmd_review_depth)

    ip = sub.add_parser("inputs", help="v2.30: put what a role with no prior context reads into one file")
    ip.add_argument("id")
    ip.add_argument("role", help="implementer, fixer, technical-reviewer or a Review Lens")
    ip.add_argument("--fix", action="store_true", help="the quick lens, on the fix diff")
    ip.set_defaults(func=cmd_inputs)

    df = sub.add_parser("draft", help="v2.30: write the Review Pack or the Delivery Record from the trail, with what needs "
                                      "your judgement marked")
    df.add_argument("id")
    df.add_argument("kind", choices=["review", "delivery"])
    df.add_argument("--again", action="store_true", help="replace one already drafted, with what was written in it")
    df.set_defaults(func=cmd_draft)

    cv = sub.add_parser("coverage", help="which tests cover each Edge-Case Matrix row: Unit, API and UI, for QA (v2.12)")
    cv.add_argument("action", choices=["report"])
    cv.add_argument("id", nargs="?", help="the Intent; leave it out, or give --all, for every App's delivered Intents")
    cv.add_argument("--all", action="store_true", help="v2.13: every App's delivered Intents and their tests")
    cv.set_defaults(func=cmd_coverage)

    es = sub.add_parser("e2e", help="setup: install the End-to-End Suite's dependencies on this machine (v2.12); "
                                     "run: run the suite as the gate does, recording nothing (v2.14); tests the Intent "
                                     "changed run twice (v2.28)")
    es.add_argument("action", choices=["setup", "run"])
    es.add_argument("id", nargs="?", help="run: the Intent whose branches the Apps are on")
    es.set_defaults(func=cmd_e2e)

    pf = sub.add_parser("proof", help="what shows that each acceptance criterion holds, after the Quality Gate (v2.24)")
    ps = pf.add_subparsers(dest="action", required=True)
    for name, text in (("run", "record the Intent's API and UI tests, once more, with recording on"),
                       ("report", "the Proof of each AC-n, and what is missing"),
                       ("up", "start the Apps with [e2e] start, to capture what no test recorded"),
                       ("down", "stop them with [e2e] stop"),
                       ("attach", "the files to attach to the Jira Source Issue, once the DEV agrees")):
        ps.add_parser(name, help=text).add_argument("id")
    pa = ps.add_parser("add", help="add what the agent captured itself")
    pa.add_argument("id")
    pa.add_argument("--ec", required=True, help="the EC-n rows it shows, separated by commas")
    pa.add_argument("--file", action="append", help="a screenshot, video or text file; repeat for more")
    pa.add_argument("--note", default="", help="what the files show, for the PO")
    pa.add_argument("--failed", action="store_true", help="the App didn't do what the row's Then says")
    pn = ps.add_parser("none", help="an acceptance criterion nothing can show")
    pn.add_argument("id")
    pn.add_argument("ac", metavar="AC-n")
    pn.add_argument("--reason", default="")
    px = ps.add_parser("drop", help="take back a capture of the agent's own")
    px.add_argument("id")
    px.add_argument("proof", metavar="P-n")
    pd = ps.add_parser("attached", help="record the files that were attached to Jira")
    pd.add_argument("id")
    pd.add_argument("--file", action="append", help="a file's name, as proof attach lists it; repeat for more")
    pf.set_defaults(func=cmd_proof)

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
    fr.add_argument("fid", nargs="+", help="v2.30: one or more Findings the same change fixed")
    fr.add_argument("--note")
    fl = fsub.add_parser("list")
    fl.add_argument("id")
    fe = fsub.add_parser("escalate", help="take an intent-gap or bad-plan group to the DEV at once")
    fe.add_argument("id")
    fe.add_argument("--group", action="append", required=True, help="a group to escalate; repeat for several")
    fe.add_argument("--ask", help="the question for the DEV (intent-gap, with options), what to redo (bad-plan), or what "
                                    "the reject changes (--decided)")
    fe.add_argument("--decided", action="store_true",
                    help="v2.25: the DEV's reject already says what to change, so nobody is asked again")
    ft = fsub.add_parser("triage", help="record whether a Finding is real, and its root-cause group and route")
    ft.add_argument("id")
    ft.add_argument("fid", nargs="?")
    ft.add_argument("--file", help="v2.30: a JSON list with an object per Finding: id, verdict and the other options' "
                                   "names; all are recorded or none")
    ft.add_argument("--verdict", choices=["real", "false"])
    ft.add_argument("--route", choices=["patch", "defer", "intent-gap", "bad-plan"])
    ft.add_argument("--group")
    ft.add_argument("--note")
    ft.add_argument("--title", help="defer: the candidate Story's title")
    ft.add_argument("--app", help="defer: the App it belongs to")
    ft.add_argument("--why", help="defer: why it matters, in plain terms for the PO (v2.25)")
    ft.add_argument("--ac", help="defer: a suggested acceptance criterion")
    ft.add_argument("--evidence", help="defer: where the review found it, as <repo>/<path>:<line>")
    f.set_defaults(func=cmd_finding)

    v = sub.add_parser("verdict", help="the DEV's accept or reject at Output Review")
    v.add_argument("id")
    v.add_argument("result", choices=["accept", "reject"])
    v.add_argument("--reason")
    v.add_argument("--note", help="v2.15, accept: what PO, BA and QA confirmed at Output Review, in the DEV's words")
    v.set_defaults(func=cmd_verdict)

    pr = sub.add_parser("pr", help="open the App PRs, check whether they merged, or open the workspace PR")
    pr.add_argument("action", choices=["open", "status", "workspace"])
    pr.add_argument("id")
    pr.set_defaults(func=cmd_pr)

    pb = sub.add_parser("publish", help="plan, local, comment, next, body, page, pages, reconcile, mark, review, release")
    pbsub = pb.add_subparsers(dest="action", required=True)
    pp = pbsub.add_parser("plan")
    pp.add_argument("id")
    plc = pbsub.add_parser("local")
    plc.add_argument("id")
    pco = pbsub.add_parser("comment", help="v2.25: the Jira comment with the Delivery Record, short enough for Jira")
    pco.add_argument("id")
    pco.add_argument("--max", type=int, help="fewer characters than [publish] max_comment_chars, when Jira refuses it")
    pn = pbsub.add_parser("next", help="the next SDS page to write to Confluence, with its body")
    pn.add_argument("id")
    pn.add_argument("app")
    pbd = pbsub.add_parser("body", help="a page's body again, with its attached diagram images")
    pbd.add_argument("id")
    pbd.add_argument("app")
    pbd.add_argument("key")
    pbd.add_argument("--media", action="append", help="<name>=<media id>@<collection>, once per diagram image")
    ppg = pbsub.add_parser("page", help="record the Confluence page an SDS page was written to")
    ppg.add_argument("id")
    ppg.add_argument("app")
    ppg.add_argument("key")
    ppg.add_argument("--page-id", required=True)
    ppg.add_argument("--next", action="store_true", help="v2.30: also give the next page, as publish next does")
    pps = pbsub.add_parser("pages", help="v2.31: every SDS page that can be written now, with its body; first records "
                           "the pages written since")
    pps.add_argument("id")
    pps.add_argument("app")
    pps.add_argument("written", nargs="*", metavar="KEY=PAGE_ID", help="a page written, once per page; all or none")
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
    prv = pbsub.add_parser("review", help="v2.16: record the review of a Service Request's change record")
    prv.add_argument("id", help="the Service Request, such as SR-1042, or the Intent standing in for one")
    prv.add_argument("--by", required=True, help="who reviewed it, such as the tech lead")
    prv.add_argument("--date", help="YYYY-MM-DD; default today")
    prl = pbsub.add_parser("release", help="v2.16: record a release of a Service Request to production")
    prl.add_argument("id", help="the Service Request, such as SR-1042, or the Intent standing in for one")
    prl.add_argument("--change", dest="chn", metavar="NUMBER", required=True,
                     help="the Change Number, such as CHG-3001")
    prl.add_argument("--date", required=True, help="the date of the release to production, YYYY-MM-DD")
    pb.set_defaults(func=cmd_publish)

    sd = sub.add_parser("sds", help="v2.16: the people's pages of an App's SDS, from the template")
    sdsub = sd.add_subparsers(dest="action", required=True)
    sds_scaffold = sdsub.add_parser("scaffold", help="the template's pages the App's space lacks, parents first")
    sds_scaffold.add_argument("app")
    sds_scaffold.add_argument("--have", help="the keys of the pages a search of the space found, comma-separated")
    sds_page = sdsub.add_parser("page", help="record the ID of a template page; the root becomes confluence_root")
    sds_page.add_argument("app")
    sds_page.add_argument("key")
    sds_page.add_argument("--page-id", required=True)
    sds_seq = sdsub.add_parser("sequences", help="v2.21: delivered sequence diagrams no API method shows, and the "
                                                 "methods with none")
    sds_seq.add_argument("app")
    sds_tie = sdsub.add_parser("tie", help="v2.21: show a delivered Intent's sequence diagram on a method's page")
    sds_tie.add_argument("app")
    sds_tie.add_argument("id")
    sds_tie.add_argument("file", help="the diagram's file in the Intent's design/, such as sequence-create-task.mmd")
    tie_to = sds_tie.add_mutually_exclusive_group(required=True)
    tie_to.add_argument("--api", help="'<repo> <METHOD> <path>', such as 'pay-api POST /payments'")
    tie_to.add_argument("--none", action="store_true", help="v2.23: no method's page shows it; sds sequences stops "
                                                            "asking about it")
    sds_pages = sdsub.add_parser("pages", help="v2.22: write the App's pages under 4.6 a tie or untie changed, "
                                               "now, without an Intent's Publish")
    sds_pages.add_argument("app")
    sds_untie = sdsub.add_parser("untie", help="v2.21: take an Intent's sequence diagram off a method's page")
    sds_untie.add_argument("app")
    sds_untie.add_argument("id")
    sds_untie.add_argument("file")
    untie_from = sds_untie.add_mutually_exclusive_group(required=True)
    untie_from.add_argument("--api", help="'<repo> <METHOD> <path>'")
    untie_from.add_argument("--none", action="store_true", help="v2.23: undo tie --none, so sds sequences asks again")
    sd.set_defaults(func=cmd_sds)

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
