#!/usr/bin/env python3
"""Software Factory 0.2: plan -> run -> verify -> status -> apply."""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from factory.common import CONFIG_DIR, ENGINE, Blocked, FactoryError, config_dir, find_project, read_json
from factory.execution import apply_run, locate_run, run, verify_run
from factory.planner import write_plan

# Default image tags referenced by the enterprise policy template.
IMAGES = {"runtime": "software-factory-runtime:0.2", "agent": "software-factory-codex:0.2"}


def report(folder):
    manifest = read_json(folder / "manifest.json")
    print(json.dumps({**manifest, "directory": str(folder)}, indent=2, ensure_ascii=False))
    return 0 if manifest["state"] == "COMPLETED" else (2 if manifest["state"] == "BLOCKED" else 1)


def resolve(root, value):
    """Relative CLI paths: the current directory first, then the project's .software-factory/."""
    path = Path(value)
    if path.is_absolute():
        return path
    if path.exists():
        return path.resolve()
    return config_dir(root) / path


def build_images():
    """Build the pinned runtime and Codex images from the Dockerfile bundled with the engine."""
    context = ENGINE / "docker"
    for target, tag in IMAGES.items():
        print(f"Building {tag} (target {target})", file=sys.stderr)
        try:
            result = subprocess.run(["docker", "build", "--target", target, "-t", tag,
                                     "-f", str(context / "Dockerfile"), str(context)])
        except OSError as exc:
            raise Blocked("Docker executable is missing") from exc
        if result.returncode:
            raise Blocked(f"docker build failed for {tag}")
    return 0


def main(argv=None, root=None):
    parser = argparse.ArgumentParser(prog="factory", description="Software Factory v0.2.0")
    parser.add_argument("--project", help=f"Project root containing {CONFIG_DIR}/ "
                        "(default: $FACTORY_PROJECT, else the nearest parent of the current directory)")
    sub = parser.add_subparsers(dest="command", required=True)
    plan_parser = sub.add_parser("plan")
    plan_parser.add_argument("--intent", required=True)
    execute = sub.add_parser("run")
    execute.add_argument("--plan", default="outputs/plan.json")
    execute.add_argument("--adapter", choices=["codex", "manual", "fixture"], default="codex")
    execute.add_argument("--proposal", help="JSON test fixture (fixture adapter only)")
    for name in ("status", "apply"):
        sub.add_parser(name).add_argument("--run", required=True)
    check = sub.add_parser("verify")
    group = check.add_mutually_exclusive_group(required=True)
    group.add_argument("--run")
    group.add_argument("--intent", help="v0.1 compatibility: verify a snapshot of current source")
    sub.add_parser("project", help="Print the resolved project root")
    sub.add_parser("build-images", help="Build the runtime and Codex Docker images")
    args = parser.parse_args(argv)
    try:
        if args.command == "build-images":
            return build_images()
        if root is None:
            chosen = args.project or os.environ.get("FACTORY_PROJECT")
            root = find_project(chosen or Path.cwd())
            if chosen and root != Path(chosen).resolve():
                raise FactoryError(f"{chosen} has no {CONFIG_DIR}/ configuration")
        root = Path(root)
        if args.command == "project":
            print(root)
            return 0
        if args.command == "plan":
            path = write_plan(root, resolve(root, args.intent))
            print(f"PLAN created: {path}\nAgent task created/updated: {path.with_name('AGENT_TASK.md')}\nSource intent: {args.intent}")
            return 0
        if args.command == "run":
            proposal = resolve(root, args.proposal) if args.proposal else None
            return report(run(root, resolve(root, args.plan), args.adapter, proposal))
        if args.command == "status":
            report(locate_run(root, args.run))
            return 0
        if args.command == "apply":
            return report(apply_run(root, args.run))
        if args.run:
            return report(verify_run(root, args.run))
        path = write_plan(root, resolve(root, args.intent))
        folder = run(root, path, "manual")
        return report(verify_run(root, folder.name))
    except (FactoryError, OSError, ValueError) as exc:
        print(f"Factory error: {exc}", file=sys.stderr)
        return 2 if isinstance(exc, Blocked) else 1


if __name__ == "__main__":
    raise SystemExit(main())
