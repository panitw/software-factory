"""Branch creation and the deterministic Quality Gate (spec §8)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from . import commits, e2e, gitutil, intentbranch
from .trail import LOCKED_CHANGE, WORKSPACE, Trail, cites, coverage_problems, read_at, unmet_dependencies
from .config import missing_gate_kinds
from .util import FactoryError, now, path_matches, write_json
from .workspace import manifest_branch

OUTPUT_LIMIT = 4000
SECOND_RUN = ("passed, then failed when run again on the same Apps: a test is flaky or depends on data the first run "
              "left or changed, or the App answers differently the second time")


def create_branches(trail: Trail, accept_drift: bool = False, by: str = "ai", note: str = "") -> dict[str, Any]:
    state = trail.load()
    if state["state"] != "solution-approved":
        raise FactoryError(f"branches are created in 'solution-approved' (state is '{state['state']}')")
    if state.get("plan_fingerprint") and state["plan_fingerprint"] != trail.plan_fingerprint():
        raise FactoryError(f"{state['id']}: plan.json changed after the DEV approved it; it needs re-approval "
                           "(escalate and resume with 'solution-proposed')")
    waiting = unmet_dependencies(trail.cfg, state)
    if waiting:
        raise FactoryError(f"{state['id']} depends on Child Intents that have not merged yet: {', '.join(waiting)}")
    problems = trail.plan_problems()
    if problems:
        raise FactoryError("plan.json is invalid:\n  - " + "\n  - ".join(problems))
    cfg = trail.cfg
    root_id = state["id"]
    branch = trail.branch(state)
    plan_repos = [r["name"] for r in trail.plan().get("repos", [])]
    prepared: dict[str, dict[str, str]] = {}
    for name in plan_repos:
        repo = cfg.repo_path(name)
        if not gitutil.is_repo(repo):
            raise FactoryError(f"{name} is not cloned at {repo} (run /factory init)")
        if gitutil.has_tracked_changes(repo):
            raise FactoryError(f"{name} has uncommitted changes; commit or stash them first")
        base_branch = manifest_branch(cfg, name)
        existing = state["repos"].get(name)
        if existing:
            prepared[name] = existing
            continue
        latest = base_commit(repo, base_branch)
        if gitutil.branch_exists(repo, branch):
            base_sha = gitutil.git(repo, "merge-base", branch, latest).strip()
        else:
            base_sha = latest
        prepared[name] = {"branch": branch, "base_branch": base_branch, "base_sha": base_sha}
    if accept_drift and (by != "dev" or not note.strip()):
        raise FactoryError(f"{root_id}: only the DEV accepts drift: --accept-drift --by dev --note '<why it is fine>'")
    bases = {name: info["base_sha"] for name, info in prepared.items()} if not state.get("backfill") else None
    moved = drift(trail, bases)
    replaced = [f"{name}/{rel}" for name, files in moved.items() for rel in files
                if rel in trail.cfg.api_specs(name) and (trail.file("design") / "api" / name / Path(rel).name).is_file()]
    if accept_drift and replaced:
        raise FactoryError(f"{root_id}: {', '.join(replaced)} is the api_spec this design replaces whole, and it changed "
                           "on the Base Branch: copying the design's spec would drop what was merged there. Drift on it "
                           "can't be accepted; have the design redone on the merged spec (intent advance "
                           f"{root_id} solution-proposed --by dev --note …)")
    if moved and not accept_drift:
        found = trail.load()
        found["drift_found"] = {"files": moved, "at": now()}  # so status shows what the Intent waits on
        trail.save(found)
        commits.commit_trails(trail.cfg, [root_id], f"{root_id}: drift found at branch create")  # and teammates see it
        raise FactoryError(f"{root_id}: files the design cites changed on the Base Branch after design read them:\n  - "
                           + "\n  - ".join(drift_lines(moved)) + "\nNo branch was created. The DEV either continues "
                           "(branch create --accept-drift --by dev --note …) or has the design redone")
    for name, info in prepared.items():
        repo = cfg.repo_path(name)
        if gitutil.branch_exists(repo, info["branch"]):
            gitutil.git(repo, "switch", "--quiet", info["branch"])
        else:
            gitutil.git(repo, "switch", "--quiet", "-c", info["branch"], info["base_sha"])
    state = trail.load()
    state["repos"] = prepared
    state.pop("drift_found", None)
    if moved:
        state["drift_accepted"] = {"files": moved, "by": by, "note": note.strip(), "at": now()}
    trail.save(state)
    where = f"branch {branch} in {', '.join(prepared)}" if prepared else \
        f"Test Backfill: no App branch; its tests are on the workspace's {state.get('workspace_branch') or branch}"
    trail.advance("building", by if moved else "ai", where
                  + (f"; drift accepted: {note.strip()}" if moved else ""), internal=True)
    return {"branch": branch, "repos": prepared, **({"drift_accepted": state["drift_accepted"]} if moved else {})}


def run_gate(trail: Trail) -> dict[str, Any]:
    cfg = trail.cfg
    state = trail.load()
    if state["state"] != "building":
        raise FactoryError(f"the Quality Gate runs in 'building' (state is '{state['state']}')")
    rules = cfg.gate_rules()
    plan = trail.plan()
    plan_paths = {r["name"]: r["paths"] for r in plan.get("repos", [])}
    approved_deps = {(d["repo"], d["file"]) for d in plan.get("dependency_changes", [])}
    overrides = {o["repo"] for o in plan.get("read_overrides", []) if o.get("approved_by_dev") is True}

    # Earlier gate Findings are re-evaluated by this run.
    for finding in trail.findings():
        if finding["source"] == "gate" and finding["status"] == "open":
            trail.resolve_finding(finding["id"], "superseded by the next gate run")

    checks: dict[str, dict[str, Any]] = {c: {"passed": True, "problems": []} for c in rules["required_checks"]}
    gate_runs: list[dict[str, Any]] = []

    def fail(check: str, problem: str) -> None:
        if check in checks:
            checks[check]["passed"] = False
            checks[check]["problems"].append(problem)

    if state.get("plan_fingerprint") != trail.plan_fingerprint():
        fail("scope", "plan.json changed since the DEV approved it (repos, paths, dependencies or overrides); "
                      "re-approval is needed: DEV moves the Intent from escalated to solution-proposed")
    for part in trail.locked_changes(state):
        fail("scope", LOCKED_CHANGE.format(part=part) + "; approved content changes only through a new "
                      "Technical Review and approval: DEV moves the Intent from escalated to solution-proposed")

    if "up-to-date" in checks:
        for problem in _up_to_date(trail, state):
            fail("up-to-date", problem)

    changes: dict[str, list[str]] = {}
    for name, info in state["repos"].items():
        repo = cfg.repo_path(name)
        if gitutil.current_branch(repo) != info["branch"]:
            fail("scope", f"{name} is not on {info['branch']}")
            continue
        changes[name] = gitutil.changed_files(repo, info["base_sha"])
    suite_changes = e2e.changed_files(cfg)  # the End-to-End Suite under the workspace's tests/ (v2.12)
    if suite_changes or WORKSPACE in plan:
        changes[WORKSPACE] = suite_changes

    # scope: no changes outside the plan, in any configured repo
    branch = trail.branch(state)
    for name in cfg.repos:
        if name in plan_paths:
            continue
        repo = cfg.repo_path(name)
        if gitutil.is_repo(repo) and gitutil.branch_exists(repo, branch):
            fail("scope", f"{name} has branch {branch} but is not in plan.json")
    for rel in changes.get(WORKSPACE, []):
        if not e2e.in_scope(rel, plan):
            fail("scope", f"workspace/{rel} is outside the planned paths" + ("" if WORKSPACE in plan else
                          " (plan.json has no 'workspace' entry, so the Intent changes no End-to-End Suite files)"))
        full = cfg.root / rel
        if full.is_file() and full.stat().st_size > rules["max_file_bytes"]:
            fail("scope", f"workspace/{rel} is larger than {rules['max_file_bytes']} bytes")
    for name, files in changes.items():
        if name == WORKSPACE:
            continue
        mode = cfg.repo(name)["mode"]
        if mode == "read" and files and name not in overrides:
            fail("scope", f"{name} is a read repo and has no DEV-approved override")
        for rel in files:
            if not path_matches(rel, plan_paths.get(name, [])):
                fail("scope", f"{name}/{rel} is outside the planned paths")
            full = cfg.repo_path(name) / rel
            if full.is_file() and full.stat().st_size > rules["max_file_bytes"]:
                fail("scope", f"{name}/{rel} is larger than {rules['max_file_bytes']} bytes")

    # secrets: report where, never the matched text
    patterns = [re.compile(p) for p in rules["secret_patterns"]]
    for name, info in state["repos"].items():
        if name not in changes:
            continue
        for rel, line in gitutil.added_lines(cfg.repo_path(name), info["base_sha"]):
            for idx, pattern in enumerate(patterns):
                if pattern.search(line):
                    fail("secrets", f"{name}/{rel} matches secret pattern #{idx + 1}")
    if changes.get(WORKSPACE):
        for rel, line in e2e.added_lines(cfg):
            for idx, pattern in enumerate(patterns):
                if pattern.search(line):
                    fail("secrets", f"workspace/{rel} matches secret pattern #{idx + 1}")

    # dependencies
    manifests = set(rules["dependency_manifests"])
    for name, files in changes.items():
        for rel in files:
            if Path(rel).name in manifests and (name, rel) not in approved_deps:
                fail("dependencies", f"{name}/{rel} changed without an approved dependency_changes entry")

    # repo-gates
    for name, files in changes.items():
        if not files or name == WORKSPACE:
            continue
        repo_cfg = cfg.repo(name)
        for kind in missing_gate_kinds(repo_cfg, rules):
            fail("repo-gates", f"{name} has no gate of kind '{kind}'")
        for gate in repo_cfg["gates"]:
            timeout = min(gate.get("timeout_seconds", rules["gate_timeout_seconds"]), rules["gate_timeout_seconds"])
            result = _run_command(cfg.repo_path(name), gate["run"], timeout)
            result["output"] = scrub(result["output"], patterns)  # the record is committed with the trail
            result.update({"repo": name, "kind": gate["kind"]})
            gate_runs.append(result)
            if not result["passed"]:
                fail("repo-gates", f"{name} {gate['kind']} gate failed ({result['reason']})")

    # e2e: the End-to-End Suite runs against the Apps as built, once their own gates pass (v2.12, ADR-0016)
    if "e2e" in checks:
        if not e2e.suite_steps(cfg):
            fail("e2e", "the Gate Rules require the End-to-End Suite, but factory.toml has no [e2e] to run it: set it "
                        "up with /factory init")
        elif not checks.get("repo-gates", {"passed": True})["passed"]:
            checks["e2e"].update({"passed": False, "skipped": "repo gates failed: the suite runs once they pass"})
        else:
            for result in run_suite(cfg, rules, patterns, repeat=e2e.repeats(cfg)):
                gate_runs.append(result)
                if not result["passed"]:
                    fail("e2e", f"End-to-End Suite {result['kind'].removeprefix('e2e-')} "
                                + (SECOND_RUN if result.get("second_run") else "failed") + f" ({result['reason']})")
            setup = e2e.setup_state(cfg)
            if not checks["e2e"]["passed"] and setup in ("never", "stale"):
                fail("e2e", "the suite's dependencies aren't installed on this machine"
                            + (" since tests/ dependencies changed" if setup == "stale" else "")
                            + ": run factoryctl e2e setup (/factory init runs it), then the gate again")

    # coverage: every Edge-Case Matrix row names a test that exists (whether it ran is for the Verification Gap lens)
    if "coverage" in checks:
        from . import supersede  # v2.14: an earlier Intent's test goes only with the rows it proves
        for problem in (coverage_problems(trail, changes) + e2e.coverage_level_problems(trail)
                        + supersede.earlier_test_problems(trail, changes)):
            fail("coverage", problem)

    # review: every lens the depth asks for reported, and accounted for every changed file (v2.27, ADR-0028)
    if "review" in checks:
        from . import review
        for problem in review.problems(state):
            fail("review", problem)

    # findings
    for finding in trail.open_blocking():
        fail("findings", f"{finding['id']} ({finding['source']}) is open: {finding['text'][:120]}")

    passed = all(c["passed"] for c in checks.values())
    state = trail.load()
    state["gate_runs"] += 1
    number = state["gate_runs"]
    if not passed:
        state["repair_rounds"] += 1
    trail.save(state)
    record = {
        "round": number, "at": now(), "passed": passed, "repair_rounds": state["repair_rounds"],
        "max_repair_rounds": rules["max_repair_rounds"], "rules": rules["source"],
        "checks": checks, "commands": gate_runs, "changed": changes,
    }
    if passed:
        from . import proof  # v2.24: a Proof is held to the code this round passed
        record["tested"] = proof.tested(trail, state)
    write_json(trail.file(f"gates/round-{number:02d}.json"), record)
    for check, info in checks.items():
        for problem in info["problems"]:
            if check != "findings":
                trail.add_finding("blocking", "gate", f"[{check}] {problem}")
    if passed:
        trail.advance("gate-passed", "ai", f"Quality Gate round {number} passed", internal=True)
    elif state["repair_rounds"] >= rules["max_repair_rounds"]:
        trail.cap_round(
            "build", "repair-cap",
            f"The automatic checks still fail after {state['repair_rounds']} rounds of fixes, so the factory stopped "
            "instead of trying again. A person needs to decide how to go on.",
            "Read the problems below, then decide and answer with your decision:\n\n"
            "- (a) say how to fix them (or fix them yourself), and build resumes;\n"
            "- (b) the Technical Solution can't work as designed: say what is wrong, and design redoes it.",
            "Open Blocking Findings:\n\n" + "\n".join(f"- {f['id']} {f['text']}" for f in trail.open_blocking())
            + f"\n\nGate results: gates/round-{number:02d}.json")
        trail.advance("escalated", "ai", f"{state['repair_rounds']} failed Repair Rounds", internal=True)
    record["state"] = trail.load()["state"]
    return record


def run_suite(cfg: Any, rules: dict[str, Any], patterns: list[re.Pattern[str]], extra_env: dict[str, str] | None = None,
              only: set[str] | None = None, repeat: dict[str, list[str]] | None = None) -> list[dict[str, Any]]:
    """Run [e2e] at the top of the workspace: start, the API tests, the UI tests, then stop, which runs even when
    something before it failed. Nothing after a failed start runs but stop. Each command gets [e2e] env on top of the
    environment and the gate timeout; its output is scrubbed of secrets, as the record is committed with the trail.
    A Proof run (v2.24) adds env that turns recording on, and names the steps it needs in `only`.
    `repeat` (v2.28, ADR-0029): levels to run again, with the test files changed there, once everything passed and
    before stop. FACTORY_NO_RETRIES tells the suite not to retry, so a flaky test shows."""
    env = {**os.environ, **cfg.data["e2e"]["env"], "FACTORY_NO_RETRIES": "1", **(extra_env or {})}
    env.pop("FACTORY_SUITE_FILES", None)
    timeout = rules["gate_timeout_seconds"]
    results: list[dict[str, Any]] = []
    started = True
    steps = e2e.suite_steps(cfg)
    again = [(step, argv) for step, argv in steps if step in (repeat or {})]
    at = len(steps) - (1 if steps and steps[-1][0] == "stop" else 0)
    plan = [*((*s, False) for s in steps[:at]), *((*s, True) for s in again), *((*s, False) for s in steps[at:])]
    for step, argv, second in plan:
        if second and not all(r["passed"] for r in results):
            continue
        if (step != "stop" and not started) or (only is not None and step not in only):
            continue
        files = {"FACTORY_SUITE_FILES": json.dumps(repeat[step])} if second and repeat else {}
        result = _run_command(cfg.root, argv, timeout, {**env, **files})
        result["output"] = scrub(result["output"], patterns)
        result.update({"repo": WORKSPACE, "kind": f"e2e-{step}", **({"second_run": True} if second else {})})
        results.append(result)
        if step == "start" and not result["passed"]:
            started = False
    return results


def run_setup(cfg: Any, patterns: list[re.Pattern[str]]) -> list[dict[str, Any]]:
    """Run [e2e] setup at the top of the workspace, in order, stopping at the first failure: it installs the suite's
    dependencies on this machine. On success it records what it installed for, so preflight can tell when to run it
    again. Nothing is committed."""
    env = {**os.environ, **cfg.data["e2e"]["env"]}
    timeout = cfg.gate_rules()["gate_timeout_seconds"]
    results: list[dict[str, Any]] = []
    for argv in cfg.data["e2e"]["setup"]:
        result = _run_command(cfg.root, argv, timeout, env)
        result["output"] = scrub(result["output"], patterns)
        result.update({"repo": WORKSPACE, "kind": "e2e-setup"})
        results.append(result)
        if not result["passed"]:
            return results
    if results:
        write_json(cfg.root / e2e.SETUP_MARK, {"fingerprint": e2e.setup_fingerprint(cfg), "at": now()})
    return results


def _up_to_date(trail: Trail, state: dict[str, Any]) -> list[str]:
    """Each Intent branch contains its Base Branch as it is now, fetched (ADR-0012), so what merges is what the gates
    ran on. Once a branch is rebased (or the Base Branch merged in), its base_sha moves to the new Base Branch commit,
    so the scope and the diff count only the Intent's own changes."""
    problems = []
    moved: dict[str, str] = {}
    for name, info in state["repos"].items():
        repo = trail.cfg.repo_path(name)
        if gitutil.current_branch(repo) != info["branch"]:
            continue  # the scope check reports it
        try:
            latest = base_commit(repo, info["base_branch"])
        except FactoryError as exc:
            problems.append(str(exc))
            continue
        if not gitutil.ok(repo, "merge-base", "--is-ancestor", latest, "HEAD"):
            behind = gitutil.commits_ahead(repo, "HEAD", latest)
            where = f"origin/{info['base_branch']}" if gitutil.has_origin(repo) else info["base_branch"]
            problems.append(f"{name}: {info['branch']} is {behind} commit{'s' if behind != 1 else ''} behind {where}: "
                            f"rebase it onto {where}, fix what breaks, and run the gate again")
        elif latest != info["base_sha"]:
            moved[name] = latest
    if moved:
        fresh = trail.load()
        for name, sha in moved.items():
            fresh["repos"][name]["base_sha"] = state["repos"][name]["base_sha"] = sha
        trail.save(fresh)
    if state.get("backfill"):  # v2.13: its workspace pull request is what merges, so it must hold the Base Branch
        try:
            start = intentbranch.start_point(trail.cfg)
        except FactoryError as exc:
            return problems + [str(exc)]
        if not gitutil.ok(trail.cfg.root, "merge-base", "--is-ancestor", start, "HEAD"):
            behind = gitutil.commits_ahead(trail.cfg.root, "HEAD", start)
            problems.append(f"workspace: {gitutil.current_branch(trail.cfg.root)} is {behind} commit"
                            f"{'s' if behind != 1 else ''} behind {start}: merge {start} into it, fix what breaks, "
                            "and run the gate again")
    return problems


def drift(trail: Trail, bases: dict[str, str] | None = None) -> dict[str, list[str]]:
    """Per plan repo, the files cited in impact.md or solution.md that changed between the commit design
    read (impact.md '## Read at') and the build's base commit (`bases`, else the recorded base_sha)."""
    state = trail.load()
    if bases is None and state.get("backfill"):  # v2.13: no App branch; the App repos design read, as they are now
        bases = {name: base_commit(trail.cfg.repo_path(name), manifest_branch(trail.cfg, name))
                 for name in read_at(trail) if name in trail.cfg.repos}
    if bases is None:
        if not state["repos"]:
            raise FactoryError(f"{state['id']}: drift is checked after branch create (no base commit yet)")
        bases = {name: info["base_sha"] for name, info in state["repos"].items()}
    text = "\n".join(trail.file(n).read_text(encoding="utf-8") for n in ("impact.md", "solution.md")
                     if trail.file(n).exists())
    read = read_at(trail)
    found: dict[str, list[str]] = {}
    problems: list[str] = []
    for name, base in bases.items():
        sha = read.get(name, "")
        repo = trail.cfg.repo_path(name)
        if not sha:
            problems.append(f"impact.md '## Read at' has no commit for {name}, a plan repo")
        elif not gitutil.ok(repo, "cat-file", "-e", f"{sha}^{{commit}}"):
            problems.append(f"{name}: design's commit {sha[:12]} isn't in this clone; fetch it, then try again")
        else:
            changed = [f for f in gitutil.git(repo, "diff", "--name-only", "-z", sha, base).split("\0") if f]
            replaced = {s for s in trail.cfg.api_specs(name)  # always relied on: design replaces them whole
                        if (trail.file("design") / "api" / name / Path(s).name).is_file()}
            hits = [f for f in changed if f in replaced or cites(text, name, f)]
            if hits:
                found[name] = hits
    if problems:
        raise FactoryError(f"{state['id']}: " + "; ".join(problems))
    return found


def drift_lines(found: dict[str, list[str]]) -> list[str]:
    return [f"{repo}/{f} changed after design read it" for repo, files in found.items() for f in files]


def scrub(text: str, patterns: list[re.Pattern[str]]) -> str:
    """Replace every secret-pattern match, so gate output can be committed with the Intent Trail."""
    for idx, pattern in enumerate(patterns):
        text = pattern.sub(f"[redacted: pattern {idx + 1}]", text)
    return text


def base_commit(repo: Path, base_branch: str) -> str:
    """The latest Base Branch commit: fetched from origin when the repo has one, else the local branch."""
    if not gitutil.has_origin(repo):
        return gitutil.resolve_commit(repo, base_branch)
    proc = subprocess.run(["git", "-C", str(repo), "fetch", "--quiet", "origin", base_branch],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise FactoryError(f"cannot fetch {base_branch} from origin in {repo.name}: {proc.stderr.strip()[:300]}; "
                           "check your network and access, then retry")
    remote = f"refs/remotes/origin/{base_branch}"
    if gitutil.branch_exists(repo, base_branch):
        ahead = int(gitutil.git(repo, "rev-list", "--count", f"{remote}..refs/heads/{base_branch}").strip() or 0)
        if ahead:
            raise FactoryError(f"{repo.name}: local {base_branch} has {ahead} commit(s) that aren't on origin/{base_branch}; "
                               f"push them, or reset {base_branch} to origin/{base_branch}, then retry")
    return gitutil.git(repo, "rev-parse", f"{remote}^{{commit}}").strip()


def _run_command(cwd: Path, argv: list[str], timeout: int, env: dict[str, str] | None = None) -> dict[str, Any]:
    """Run one gate command. Its output goes to a file, not a pipe: a command that leaves a process running, such
    as an [e2e] start that launches the Apps, would otherwise hold the pipe open and the gate would wait for it."""
    started = time.monotonic()
    with tempfile.TemporaryFile() as out:
        def output() -> str:
            out.seek(0)
            return out.read().decode("utf-8", "replace")[-OUTPUT_LIMIT:]
        try:
            proc = subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                  timeout=timeout, env=env)
        except FileNotFoundError:
            return {"run": argv, "passed": False, "reason": f"command not found: {argv[0]}", "exit_code": None,
                    "seconds": 0, "output": ""}
        except subprocess.TimeoutExpired:
            return {"run": argv, "passed": False, "reason": f"timed out after {timeout}s", "exit_code": None,
                    "seconds": timeout, "output": output()}
        return {"run": argv, "passed": proc.returncode == 0, "reason": f"exit {proc.returncode}",
                "exit_code": proc.returncode, "seconds": round(time.monotonic() - started, 2), "output": output()}
