"""Sequential task lifecycle, isolated workspaces, evidence and conflict-safe apply."""
import fcntl
import json
import os
import shutil
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from factory.adapters.cli_agent import CliAgentAdapter
from factory.adapters.manual import ManualAdapter
from factory.common import (Blocked, FactoryError, config_dir, digest, in_scope, now, outputs_dir, read_json,
                            safe_path, scan_tree, validate, write_json)
from factory.planner import load_plan, markdown
from factory.verification import verify, workspace_changes

TRANSITIONS = {"PLANNED": {"RUNNING", "BLOCKED", "FAILED"},
               "RUNNING": {"VERIFYING", "BLOCKED", "FAILED"},
               "VERIFYING": {"COMPLETED", "FAILED", "BLOCKED"},
               "BLOCKED": {"VERIFYING", "BLOCKED", "FAILED"},
               "COMPLETED": {"VERIFYING", "BLOCKED"},
               "FAILED": {"VERIFYING", "BLOCKED"}}


@contextmanager
def lock(root):
    outputs = outputs_dir(root)
    outputs.mkdir(parents=True, exist_ok=True)
    # Evidence contains source snapshots; keep it out of the project's commits.
    ignore = outputs / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    with (outputs / ".factory.lock").open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Blocked("Another factory operation is running in this repository") from exc
        yield


def event(run_dir, message, **data):
    # Never write raw CLI output, prompt contents, or authentication material.
    with (run_dir / "agent.log").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"at": now(), "event": message, **data}) + "\n")


def transition(run_dir, state, reason=None):
    manifest = read_json(run_dir / "manifest.json")
    if state not in TRANSITIONS[manifest["state"]]:
        raise FactoryError(f"Invalid transition: {manifest['state']} -> {state}")
    manifest["state"] = state
    manifest["updated_at"] = now()
    manifest["reason"] = reason
    manifest["history"].append({"state": state, "at": manifest["updated_at"], "reason": reason})
    write_json(run_dir / "manifest.json", manifest)
    event(run_dir, "state_changed", state=state, reason=reason)


def locate_run(root, run_id):
    if not run_id.startswith("RUN-") or "/" in run_id or "\\" in run_id:
        raise FactoryError("Invalid run ID")
    folder = safe_path(outputs_dir(root), "runs/" + run_id)
    if not (folder / "manifest.json").is_file():
        raise FactoryError(f"Run not found: {run_id}")
    return folder


def create_run(root, plan, adapter):
    run_id = "RUN-" + uuid.uuid4().hex[:12].upper()
    folder = outputs_dir(root) / "runs" / run_id
    folder.mkdir(parents=True)
    stamp = now()
    write_json(folder / "manifest.json", {
        "schema_version": "0.2", "run_id": run_id, "task_id": plan["task_id"],
        "adapter": adapter, "state": "PLANNED", "created_at": stamp, "updated_at": stamp,
        "reason": None, "history": [{"state": "PLANNED", "at": stamp}], "applied": False,
        "plan_sha256": plan["plan_sha256"]})
    write_json(folder / "plan.json", plan)
    write_json(folder / "policy.json", plan["policy"])
    write_json(folder / "execution.json", {"status": "pending", "adapter": adapter})
    write_json(folder / "evidence.json", {"passed": False, "status": "not_verified", "checks": {}})
    (folder / "AGENT_TASK.md").write_text(markdown(plan), encoding="utf-8")
    (folder / "agent.log").touch()
    baseline = scan_tree(root, plan["workspace"], plan["policy"])
    write_json(folder / "baseline.json", baseline)
    for path, content in baseline.items():
        target = safe_path(folder / "workspace", path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return folder


def apply_proposal(folder, plan, proposal):
    validate(proposal, "proposal")
    staged = folder / "workspace"
    paths = set()
    # Validate the complete batch BEFORE writing the first file.
    for item in proposal["files"]:
        path = item["path"]
        safe_path(staged, path)
        if path in paths or not in_scope(path, plan["allowed_paths"]):
            raise FactoryError(f"Duplicate or out-of-scope proposal: {path}")
        paths.add(path)
        if len(item["content"].encode()) > plan["policy"]["max_file_bytes"]:
            raise FactoryError(f"Proposed file exceeds size limit: {path}")
    # Reuse policy scanner on a disposable copy, including dependency/scope checks.
    with tempfile.TemporaryDirectory(prefix="factory-proposal-") as temporary:
        check = Path(temporary)
        shutil.copytree(staged, check, dirs_exist_ok=True)
        for item in proposal["files"]:
            target = safe_path(check, item["path"])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(item["content"], encoding="utf-8")
        workspace_changes(check, plan, read_json(folder / "baseline.json"))
    for item in proposal["files"]:
        target = safe_path(staged, item["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(item["content"], encoding="utf-8")
    event(folder, "proposal_applied", paths=sorted(paths))


def finish_verification(root, folder, plan):
    transition(folder, "VERIFYING")
    result = verify(folder / "workspace", plan, read_json(folder / "baseline.json"), config_dir(root) / "verification")
    result.update({"run_id": folder.name, "timestamp_utc": now(),
                   "plan_sha256": plan["plan_sha256"], "policy_sha256": plan["policy_sha256"],
                   "workspace_sha256": digest(scan_tree(folder / "workspace", plan["workspace"], plan["policy"]))})
    attempts = folder / "verifications"
    attempts.mkdir(exist_ok=True)
    receipt = attempts / f"{len(list(attempts.glob('*.json'))) + 1:03d}.json"
    write_json(receipt, result)
    write_json(folder / "evidence.json", result)
    transition(folder, "COMPLETED" if result["passed"] else "FAILED")


def record_failure(folder, exc):
    state = "BLOCKED" if isinstance(exc, Blocked) else "FAILED"
    was_verifying = read_json(folder / "manifest.json")["state"] == "VERIFYING"
    transition(folder, state, str(exc))
    evidence = {"passed": False, "status": state, "timestamp_utc": now(), "reason": str(exc), "checks": {}}
    if was_verifying:
        attempts = folder / "verifications"
        attempts.mkdir(exist_ok=True)
        write_json(attempts / f"{len(list(attempts.glob('*.json'))) + 1:03d}.json", evidence)
    write_json(folder / "evidence.json", evidence)


def run(root, plan_path, adapter="codex", proposal_path=None):
    with lock(root):
        plan = load_plan(root, plan_path)
        if adapter not in plan["policy"]["allowed_adapters"]:
            raise FactoryError(f"Adapter denied by policy: {adapter}")
        # Preflight BEFORE creating a run prevents partial snapshots on rejected inputs.
        scan_tree(root, plan["workspace"], plan["policy"])
        folder = create_run(root, plan, adapter)
        transition(folder, "RUNNING")
        started = now()
        try:
            if adapter == "fixture":
                if not proposal_path:
                    raise FactoryError("fixture requires --proposal; this adapter is a test double, not an AI agent")
                proposal = read_json(proposal_path)
            else:
                agent = ManualAdapter() if adapter == "manual" else CliAgentAdapter()
                proposal = agent.execute(plan, folder / "workspace", folder)
            apply_proposal(folder, plan, proposal)
            write_json(folder / "execution.json", {"status": "succeeded", "adapter": adapter,
                       "started_at": started, "finished_at": now(), "exit_code": 0,
                       "note": "fixture is a deterministic test double" if adapter == "fixture" else ""})
            finish_verification(root, folder, plan)
        except (FactoryError, OSError, ValueError, KeyboardInterrupt) as exc:
            if isinstance(exc, KeyboardInterrupt):
                exc = Blocked("Run interrupted by operator")
            # Preserve agent success if the subsequent verification infrastructure fails.
            if read_json(folder / "execution.json")["status"] == "pending":
                write_json(folder / "execution.json", {"status": "blocked" if isinstance(exc, Blocked) else "failed",
                           "adapter": adapter, "started_at": started, "finished_at": now(), "reason": str(exc)})
            record_failure(folder, exc)
        return folder


def verify_run(root, run_id):
    with lock(root):
        folder = locate_run(root, run_id)
        try:
            plan = load_plan(root, folder / "plan.json")
            if read_json(folder / "manifest.json")["adapter"] == "manual":
                write_json(folder / "execution.json", {"status": "submitted", "adapter": "manual", "finished_at": now(),
                           "note": "Operator requested verification of the isolated workspace"})
            finish_verification(root, folder, plan)
        except (FactoryError, OSError, ValueError) as exc:
            # Invalidated policy is an operator action, not an agent repair loop.
            if read_json(folder / "manifest.json")["state"] != "VERIFYING":
                exc = Blocked(str(exc))
            record_failure(folder, exc)
        return folder


def apply_run(root, run_id):
    with lock(root):
        folder = locate_run(root, run_id)
        manifest = read_json(folder / "manifest.json")
        if manifest["state"] != "COMPLETED":
            raise FactoryError("Only COMPLETED runs may be applied")
        if manifest["applied"]:
            return folder
        plan = load_plan(root, folder / "plan.json")
        baseline = read_json(folder / "baseline.json")
        current, changed = workspace_changes(folder / "workspace", plan, baseline)
        evidence = read_json(folder / "evidence.json")
        if not evidence.get("passed") or digest(current) != evidence.get("workspace_sha256"):
            raise FactoryError("Verified workspace has changed; verify --run again")
        source = scan_tree(root, plan["workspace"], plan["policy"])
        if source != baseline:
            raise FactoryError("Source workspace changed since this run; refusing to overwrite concurrent edits")
        if any(path not in current for path in changed):
            raise FactoryError("File deletion is not supported by apply in v0.2")
        # Prepare all replacements; roll back this small local transaction on I/O failure.
        backups = {p: source.get(p) for p in changed}
        try:
            for path in changed:
                target = safe_path(root, path)
                target.parent.mkdir(parents=True, exist_ok=True)
                fd, temp = tempfile.mkstemp(dir=target.parent, prefix=".factory-apply-")
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as stream:
                        stream.write(current[path])
                    os.replace(temp, target)
                finally:
                    Path(temp).unlink(missing_ok=True)
        except OSError:
            for path, content in backups.items():
                target = safe_path(root, path)
                if content is None:
                    target.unlink(missing_ok=True)
                else:
                    target.write_text(content, encoding="utf-8")
            raise
        manifest.update({"applied": True, "applied_at": now()})
        write_json(folder / "manifest.json", manifest)
        event(folder, "applied_to_source", paths=changed)
        return folder
