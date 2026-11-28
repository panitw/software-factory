"""Independent policy gates and tests. Agent exit status is never a quality gate."""
from factory.common import Blocked, FactoryError, in_scope, safe_path, scan_tree
from factory.sandbox import image_id, run_container


def workspace_changes(workspace, plan, baseline):
    # Reject files placed next to the application, including hidden paths and links.
    for path in workspace.rglob("*"):
        relative = path.relative_to(workspace).as_posix()
        if path.is_symlink():
            raise FactoryError(f"Symlink rejected: {relative}")
        if path.is_file() and not relative.startswith(plan["workspace"] + "/"):
            raise FactoryError(f"Out-of-workspace file: {relative}")
    current = scan_tree(workspace, plan["workspace"], plan["policy"])
    changed = sorted(key for key in set(current) | set(baseline) if current.get(key) != baseline.get(key))
    for path in changed:
        if not in_scope(path, plan["allowed_paths"]):
            raise FactoryError(f"Out-of-scope change: {path}")
        if not plan["policy"]["allow_dependency_changes"] and (
            path.rsplit("/", 1)[-1] in {"pyproject.toml", "Pipfile", "Pipfile.lock", "poetry.lock", "uv.lock", "setup.py", "setup.cfg"}
            or path.rsplit("/", 1)[-1].startswith("requirements")
        ):
            raise FactoryError(f"Dependency change denied: {path}")
    return current, changed


def verify(workspace, plan, baseline, gates):
    """gates: the project's trusted verification folder, mounted read-only at /gates."""
    policy = plan["policy"]
    current, changed = workspace_changes(workspace, plan, baseline)
    missing = [p for p in policy["required_paths"] if not safe_path(workspace, p).is_file()]
    checks = {"scope": {"passed": True, "changed_files": changed},
              "no_secrets": {"passed": True, "note": "Configured regex patterns only; not a full secret scanner"},
              "repository_structure": {"passed": not missing, "missing": missing}}
    identity = image_id(policy["verification_image"])
    if not gates.is_dir() or gates.is_symlink() or not (gates / "run_tests.py").is_file():
        raise Blocked(f"Missing trusted verification gate: {gates.name}/run_tests.py")
    for check, mode in (("unit_tests", "unit"), ("intent_test_coverage", "acceptance")):
        if check not in policy["required_checks"]:
            continue
        result = run_container(identity, ["python", "/gates/run_tests.py", mode],
                               [(workspace, "/workspace"), (gates, "/gates")],
                               policy["verification_timeout_seconds"])
        checks[check] = {"passed": result.returncode == 0, "exit_code": result.returncode,
                         "timed_out": result.timed_out, "output": result.output[-12000:]}
    # A read-only container cannot modify sources, but retain an explicit post-check.
    after, _ = workspace_changes(workspace, plan, baseline)
    if after != current:
        raise FactoryError("Workspace changed during verification")
    return {"passed": all(checks[name]["passed"] for name in policy["required_checks"]),
            "required_checks": policy["required_checks"], "checks": checks,
            "verification_image_id": identity, "changed_files": changed}
