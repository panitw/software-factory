import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / "skills/software-factory"
EXAMPLE = REPO / "examples/payments-demo"
sys.path.insert(0, str(SKILL / "engine"))

from factory.common import Blocked, FactoryError, config_dir, digest, find_project, read_json, write_json
from factory.execution import apply_proposal, apply_run, create_run, lock, run, transition, verify_run
from factory.planner import build_plan, load_plan, write_plan
from factory.policy import resolve_policy
from factory.runner import main as cli
from factory.sandbox import docker, run_container

IMPLEMENTATION = '''"""Payment reference demonstration."""
import re

def health():
    return {"status": "ok"}

def validate_payment_reference(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Z0-9]{6,12}", value) is not None
'''

UNIT_TESTS = '''import importlib.util
from pathlib import Path
import unittest
spec = importlib.util.spec_from_file_location("app", Path(__file__).resolve().parents[1] / "app.py")
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)
class Tests(unittest.TestCase):
    def test_valid(self):
        self.assertTrue(app.validate_payment_reference("ABC123"))
    def test_invalid(self):
        for value in ("", "a12345", "ABC-123", "A"*13, None, 123456):
            self.assertFalse(app.validate_payment_reference(value))
'''


class FactoryCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="factory-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.config = config_dir(self.root)
        for folder in ("policies", "intents", "verification"):
            shutil.copytree(EXAMPLE / ".software-factory" / folder, self.config / folder,
                            ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(EXAMPLE / "sample-app", self.root / "sample-app",
                        ignore=shutil.ignore_patterns("__pycache__"))
        (self.root / "sample-app/app.py").write_text(
            "def health(): return {'status': 'ok'}\n"
            "def validate_payment_reference(value): raise NotImplementedError\n")
        self.intent = "intents/JIRA-DEMO-1.json"
        self.plan = build_plan(self.root, self.intent)

    def proposal(self, code=IMPLEMENTATION, tests=UNIT_TESTS):
        return {"summary": "Implement reference validation", "files": [
            {"path": "sample-app/app.py", "content": code},
            {"path": "sample-app/tests/test_app.py", "content": tests}]}

    def fixture(self, proposal=None):
        path = self.root / "proposal.json"
        write_json(path, self.proposal() if proposal is None else proposal)
        return run(self.root, write_plan(self.root, self.intent), "fixture", path)


class PlanningTests(FactoryCase):
    def test_deterministic_and_work_order_regenerated(self):
        first = write_plan(self.root, self.intent)
        (first.parent / "AGENT_TASK.md").write_text("stale")
        write_plan(self.root, self.intent)
        self.assertEqual(read_json(first), self.plan)
        self.assertIn(self.intent, (first.parent / "AGENT_TASK.md").read_text())
        self.assertNotIn("stale", (first.parent / "AGENT_TASK.md").read_text())

    def test_no_hardcoded_issue_in_work_order(self):
        intent = read_json(self.config / self.intent)
        intent["issue_key"] = "JIRA-DEMO-2"
        write_json(self.config / "intents/JIRA-DEMO-2.json", intent)
        path = write_plan(self.root, "intents/JIRA-DEMO-2.json")
        self.assertIn("intents/JIRA-DEMO-2.json", (path.parent / "AGENT_TASK.md").read_text())

    def test_untrusted_intent_cannot_supply_commands_or_policy(self):
        for key in ("verification", "policy", "workspace", "allowed_paths"):
            intent = read_json(self.config / self.intent)
            intent[key] = "unauthorized"
            write_json(self.config / self.intent, intent)
            with self.assertRaises(FactoryError):
                build_plan(self.root, self.intent)
            intent.pop(key)
            write_json(self.config / self.intent, intent)

    def test_plan_tampering_and_stale_policy_rejected(self):
        path = write_plan(self.root, self.intent)
        plan = read_json(path)
        plan["verification"]["commands"] = [["sh", "-c", "touch /tmp/unsafe"]]
        plan["plan_sha256"] = digest({k: v for k, v in plan.items() if k != "plan_sha256"})
        write_json(path, plan)
        with self.assertRaises(FactoryError):
            load_plan(self.root, path)
        path = write_plan(self.root, self.intent)
        policy = read_json(self.config / "policies/enterprise.json")
        policy["version"] = "0.2.1"
        write_json(self.config / "policies/enterprise.json", policy)
        with self.assertRaises(FactoryError):
            load_plan(self.root, path)

    def test_tribe_can_tighten_but_not_weaken(self):
        policy = resolve_policy(self.root, "payments")
        self.assertEqual(policy["max_file_bytes"], 50000)
        self.assertIn("unit_tests", policy["required_checks"])
        for key, value in (("max_file_bytes", 200000), ("require_tests", False),
                           ("allow_dependency_changes", True), ("network", "allow"),
                           ("execution_timeout_seconds", -1)):
            write_json(self.config / "policies/tribe-payments.json", {"policy_id": "test", "version": "1", key: value})
            with self.assertRaises(FactoryError):
                resolve_policy(self.root, "payments")

    def test_manual_is_blocked_with_snapshot_and_evidence(self):
        folder = run(self.root, write_plan(self.root, self.intent), "manual")
        self.assertEqual(read_json(folder / "manifest.json")["state"], "BLOCKED")
        self.assertFalse(read_json(folder / "evidence.json")["passed"])
        for filename in ("manifest.json", "execution.json", "agent.log", "plan.json", "policy.json", "baseline.json"):
            self.assertTrue((folder / filename).is_file())

    def test_batch_scope_validation_precedes_all_writes(self):
        folder = create_run(self.root, self.plan, "fixture")
        original = (folder / "workspace/sample-app/app.py").read_text()
        for path in ("../outside.py", "/tmp/outside.py", "sample-app/../policy.json",
                     "sample-app/private.py", "sample-app/tests/.env"):
            proposal = self.proposal()
            proposal["files"].append({"path": path, "content": "unauthorized"})
            with self.assertRaises(FactoryError):
                apply_proposal(folder, self.plan, proposal)
            self.assertEqual((folder / "workspace/sample-app/app.py").read_text(), original)

    def test_symlink_and_dependency_proposal_rejected(self):
        folder = create_run(self.root, self.plan, "fixture")
        outside = self.root / "outside.py"
        outside.write_text("untouched")
        (folder / "workspace/sample-app/tests/link.py").symlink_to(outside)
        with self.assertRaises(FactoryError):
            apply_proposal(folder, self.plan, {"summary": "bad", "files": [{"path": "sample-app/tests/link.py", "content": "overwrite"}]})
        self.assertEqual(outside.read_text(), "untouched")
        (folder / "workspace/sample-app/tests/link.py").unlink()
        with self.assertRaises(FactoryError):
            apply_proposal(folder, self.plan, {"summary": "bad", "files": [{"path": "sample-app/tests/requirements.txt", "content": "evil"}]})

    def test_unknown_adapter_denied(self):
        with self.assertRaises(FactoryError):
            run(self.root, write_plan(self.root, self.intent), "not-registered")

    def test_no_direct_running_to_completed(self):
        folder = create_run(self.root, self.plan, "fixture")
        transition(folder, "RUNNING")
        with self.assertRaises(FactoryError):
            transition(folder, "COMPLETED")

    def test_missing_runtime_blocks_without_host_execution(self):
        with patch("factory.verification.image_id", side_effect=Blocked("Docker unavailable")):
            folder = self.fixture()
        self.assertEqual(read_json(folder / "manifest.json")["state"], "BLOCKED")
        self.assertEqual(read_json(folder / "execution.json")["status"], "succeeded")
        self.assertEqual(len(list((folder / "verifications").glob("*.json"))), 1)

    def test_only_one_mutating_operation_per_repository(self):
        with lock(self.root):
            with self.assertRaises(Blocked):
                with lock(self.root):
                    self.fail("Second operation acquired lock")

    def test_secrets_and_source_symlinks_rejected_before_execution(self):
        (self.root / "sample-app/app.py").write_text("# -----BEGIN PRIVATE KEY-----")
        with self.assertRaises(FactoryError):
            run(self.root, write_plan(self.root, self.intent), "manual")
        self.assertFalse((self.config / "outputs/runs").exists())
        (self.root / "sample-app/app.py").unlink()
        (self.root / "sample-app/app.py").symlink_to(self.config / "policies/enterprise.json")
        with self.assertRaises(FactoryError):
            run(self.root, write_plan(self.root, self.intent), "manual")


class PackagingTests(FactoryCase):
    """The engine is a self-contained skill bundle; project state lives in .software-factory/."""

    def quiet_cli(self, *argv):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            code = cli(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_project_discovered_from_nested_directory(self):
        self.assertEqual(find_project(self.root / "sample-app/tests"), self.root.resolve())
        with tempfile.TemporaryDirectory() as unconfigured, self.assertRaises(FactoryError):
            find_project(unconfigured)

    def test_explicit_project_without_config_is_rejected(self):
        nested = self.root / "sample-app"
        code, _, err = self.quiet_cli("--project", str(nested), "project")
        self.assertEqual(code, 1)
        self.assertIn("no .software-factory", err)

    def test_cli_resolves_relative_paths_against_config(self):
        previous = Path.cwd()
        os.chdir(self.root / "sample-app")
        self.addCleanup(os.chdir, previous)
        code, out, _ = self.quiet_cli("plan", "--intent", "intents/JIRA-DEMO-1.json")
        self.assertEqual(code, 0, out)
        self.assertEqual(read_json(self.config / "outputs/plan.json"), self.plan)
        code, _, _ = self.quiet_cli("run", "--adapter", "manual")
        self.assertEqual(code, 2)
        self.assertEqual(len(list((self.config / "outputs/runs").iterdir())), 1)
        self.assertEqual((self.config / "outputs/.gitignore").read_text(), "*\n")

    def test_intent_outside_config_rejected(self):
        outside = self.root / "intent.json"
        shutil.copy(self.config / self.intent, outside)
        with self.assertRaises(FactoryError):
            build_plan(self.root, outside)

    def test_missing_gates_block_without_host_execution(self):
        shutil.rmtree(self.config / "verification")
        with patch("factory.verification.image_id", return_value="sha256:test"), \
             patch("factory.verification.run_container", side_effect=AssertionError("must not run")):
            folder = self.fixture()
        self.assertEqual(read_json(folder / "manifest.json")["state"], "BLOCKED")
        self.assertIn("verification gate", read_json(folder / "manifest.json")["reason"])

    def test_launcher_ignores_project_folder_named_factory(self):
        shadow = self.root / "factory"
        shadow.mkdir()
        (shadow / "__init__.py").write_text("raise SystemExit('shadowed engine')\n")
        (shadow / "__main__.py").write_text("raise SystemExit('shadowed engine')\n")
        result = subprocess.run([str(SKILL / "scripts/factory"), "project"], cwd=self.root, capture_output=True,
                                text=True, env={**os.environ, "FACTORY_PYTHON": sys.executable}, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(self.root.resolve()))

    def test_plugin_bundle_is_self_contained(self):
        for path in ("SKILL.md", "scripts/factory", "engine/requirements.txt", "engine/docker/Dockerfile",
                     "engine/schemas/plan.schema.json", "engine/factory/__main__.py"):
            self.assertTrue((SKILL / path).is_file(), path)
        manifest = read_json(REPO / ".claude-plugin/plugin.json")
        self.assertEqual(manifest["name"], "software-factory")


@unittest.skipUnless(os.environ.get("FACTORY_DOCKER_TESTS") == "1", "set FACTORY_DOCKER_TESTS=1 for real container tests")
class DockerIntegrationTests(FactoryCase):
    def test_complete_verify_apply_and_concurrent_edit_protection(self):
        folder = self.fixture()
        manifest = read_json(folder / "manifest.json")
        self.assertEqual(manifest["state"], "COMPLETED", manifest)
        self.assertEqual([h["state"] for h in manifest["history"]], ["PLANNED", "RUNNING", "VERIFYING", "COMPLETED"])
        original = (self.root / "sample-app/app.py").read_text()
        self.assertIn("NotImplementedError", original)
        (self.root / "sample-app/app.py").write_text("# concurrent edit")
        with self.assertRaises(FactoryError):
            apply_run(self.root, folder.name)
        self.assertEqual((self.root / "sample-app/app.py").read_text(), "# concurrent edit")
        (self.root / "sample-app/app.py").write_text(original)
        apply_run(self.root, folder.name)
        self.assertEqual((self.root / "sample-app/app.py").read_text(), IMPLEMENTATION)
        self.assertTrue(read_json(folder / "manifest.json")["applied"])

    def test_agent_success_cannot_hide_failed_acceptance(self):
        bad_code = "def health(): return {'status': 'ok'}\ndef validate_payment_reference(value): return True\n"
        easy_tests = "import unittest\nclass T(unittest.TestCase):\n def test_pass(self): self.assertTrue(True)\n"
        folder = self.fixture(self.proposal(bad_code, easy_tests))
        self.assertEqual(read_json(folder / "execution.json")["status"], "succeeded")
        self.assertEqual(read_json(folder / "manifest.json")["state"], "FAILED")
        self.assertFalse(read_json(folder / "evidence.json")["checks"]["intent_test_coverage"]["passed"])

    def test_zero_tests_cannot_pass(self):
        folder = self.fixture(self.proposal(tests="# no tests"))
        self.assertEqual(read_json(folder / "manifest.json")["state"], "FAILED")
        self.assertFalse(read_json(folder / "evidence.json")["checks"]["unit_tests"]["passed"])

    def test_manual_resume_and_changed_verified_workspace(self):
        folder = run(self.root, write_plan(self.root, self.intent), "manual")
        apply_proposal(folder, self.plan, self.proposal())
        verify_run(self.root, folder.name)
        self.assertEqual(read_json(folder / "manifest.json")["state"], "COMPLETED")
        self.assertEqual(read_json(folder / "execution.json")["status"], "submitted")
        (folder / "workspace/sample-app/app.py").write_text("# edited after verification")
        with self.assertRaises(FactoryError):
            apply_run(self.root, folder.name)
        verify_run(self.root, folder.name)
        self.assertEqual(read_json(folder / "manifest.json")["state"], "FAILED")
        self.assertEqual(len(list((folder / "verifications").glob("*.json"))), 2)

    def test_container_cannot_write_source_gates_or_use_network(self):
        script = '''import socket
from pathlib import Path
for path in ('/workspace/sample-app/app.py', '/gates/run_tests.py', '/etc/factory-test'):
 try:
  Path(path).write_text('bad')
 except OSError:
  pass
 else:
  raise AssertionError('write unexpectedly permitted: '+path)
try:
 socket.create_connection(('1.1.1.1',443),timeout=1)
except OSError:
 pass
else:
 raise AssertionError('network unexpectedly permitted')
print('isolation verified')
'''
        result = run_container("software-factory-runtime:0.2", ["python", "-c", script],
                               [(self.root, "/workspace"), (self.config / "verification", "/gates")], 10)
        self.assertEqual(result.returncode, 0, result.output)
        self.assertIn("isolation verified", result.output)

    def test_timeout_terminates_container(self):
        before = set(docker(["ps", "-a", "--filter", "name=factory-", "--format", "{{.Names}}"]).splitlines())
        result = run_container("software-factory-runtime:0.2", ["python", "-c", "import time; time.sleep(60)"],
                               [(self.root, "/workspace")], 1)
        self.assertTrue(result.timed_out)
        self.assertEqual(result.returncode, 124)
        after = set(docker(["ps", "-a", "--filter", "name=factory-", "--format", "{{.Names}}"]).splitlines())
        self.assertEqual(after - before, set(), "Timed-out container was not removed")


if __name__ == "__main__":
    unittest.main()
