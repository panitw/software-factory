"""Unit tests for the factoryctl helper. Real git repos in temp folders; no AI, no network."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills" / "factory"))

from factoryctl import config as cfgmod  # noqa: E402
from factoryctl.cli import main  # noqa: E402
from factoryctl import gitutil, mdhtml, openapi, techrecord  # noqa: E402
from factoryctl.trail import readiness_problems  # noqa: E402
from factoryctl.util import ConfigError, glob_to_regex  # noqa: E402

PY = sys.executable
PASS = [PY, "-c", "import sys; sys.exit(0)"]
FAIL = [PY, "-c", "import sys; sys.exit(3)"]

READY = textwrap.dedent("""\
    | # | Item | Status | Evidence |
    |---|---|---|---|
    | 1 | Goal / user value | OK | x |
    | 2 | Acceptance criteria | OK | x |
    | 3 | Scope boundary | OK | x |
    | 4 | Target system | OK | x |
    | 5 | API contract | OK | x |
    | 6 | Data | OK | x |
    | 7 | Business rules & validation | OK | x |
    | 8 | Error & edge cases | OK | x |
    | 9 | Dependencies | OK | x |
    | 10 | Non-functional | OK | x |
    | 11 | UX reference | N/A | x |
    | 12 | Test data & verification | OK | x |
    | 13 | Contradictions | OK | x |
    | 14 | Unreadable inputs | OK | x |
    """)


def intent_md(iid: str = "PAY-1", acs: tuple[str, ...] = ("AC-1",), rows: str | None = None, parent: str = "") -> str:
    """An intent.md with acceptance criteria and an Edge-Case Matrix that refines each of them."""
    if rows is None:
        rows = "".join(f"| EC-{n} | a payment | it is retried | {ac} holds | {ac} | source |\n"
                       for n, ac in enumerate(acs, start=1))
    return (f"---\nid: {iid}\nparent: {parent}\ncomplexity:\n---\n\n## Goal\n\nRetry once.\n\n"
            "## Acceptance criteria\n\n" + "".join(f"- **{ac}** {ac.lower()} holds\n" for ac in acs) +
            "\n## Edge-Case Matrix\n\n| EC | Given | When | Then | Refines | Origin |\n|---|---|---|---|---|---|\n" + rows +
            "\n## Out of scope\n\n- refunds\n")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def make_repo(path: Path, files: dict[str, str]) -> None:
    path.mkdir(parents=True)
    git(path, "init", "--quiet", "--initial-branch", "main")
    git(path, "config", "user.email", "dev@example.com")
    git(path, "config", "user.name", "Dev Example")
    for rel, text in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text)
    git(path, "add", "-A")
    git(path, "commit", "--quiet", "-m", "initial")


def make_remote(tmp: Path, name: str, files: dict[str, str]) -> Path:
    """A bare repo standing in for the team's Git server."""
    seed = tmp / "seed" / name
    make_repo(seed, files)
    bare = tmp / "remotes" / f"{name}.git"
    subprocess.run(["git", "clone", "--quiet", "--bare", str(seed), str(bare)], check=True, capture_output=True)
    return bare


def add_submodule(ws: Path, url: Path, name: str, branch: str = "main") -> Path:
    subprocess.run(["git", "-c", "protocol.file.allow=always", "-C", str(ws), "submodule", "add", "--quiet",
                    "-b", branch, str(url), name], check=True, capture_output=True)
    git(ws, "config", "--file", ".gitmodules", f"submodule.{name}.ignore", "all")
    repo = ws / name
    git(repo, "config", "user.email", "dev@example.com")
    git(repo, "config", "user.name", "Dev Example")
    return repo


def other_clone(tmp: Path, remote: Path) -> Path:
    """A second DEV's clone of a remote, to push commits the workspace hasn't seen."""
    other = tmp / "others" / remote.name.removesuffix(".git")
    subprocess.run(["git", "clone", "--quiet", str(remote), str(other)], check=True, capture_output=True)
    git(other, "config", "user.email", "other@example.com")
    git(other, "config", "user.name", "Other Dev")
    return other


def toml_list(argv: list[str]) -> str:
    return "[" + ", ".join(json.dumps(a) for a in argv) + "]"


WHAT = "While building the refund, we found a case the Story doesn't cover: a second refund of the same payment."


class Workspace:
    """A Factory Workspace with two App repos as submodules, each from a bare remote."""

    def __init__(self, tmp: Path, test_cmd: list[str] = PASS, knowledge: str = ""):
        self.tmp = tmp
        self.ws = tmp / "pay-workspace"
        self.remotes = {
            "pay-api": make_remote(tmp, "pay-api", {"src/app.py": "def run():\n    return 1\n", "go.mod": "module pay\n",
                                                    "tests/test_app.py": "def test_run():\n    assert True\n"}),
            "pay-deploy": make_remote(tmp, "pay-deploy", {"k8s/app.yaml": "replicas: 1\n"}),
        }
        make_repo(self.ws, {"README.md": "workspace\n"})
        self.run("workspace", "init")
        for name, remote in self.remotes.items():
            add_submodule(self.ws, remote, name)
        cfg = self.ws / ".software-factory" / "factory.toml"
        cfg.write_text(textwrap.dedent(f"""\
            [workspace]
            name = "pay"

            {knowledge}

            [loop]
            max_review_rounds = 2

            [[apps]]
            name = "PAY"
            prefix = "pay-"

            [repos.pay-api]
            app = "PAY"
            mode = "write"
            gates = [
              {{ kind = "test", run = {toml_list(test_cmd)} }},
              {{ kind = "lint", run = {toml_list(PASS)} }},
            ]

            [repos.pay-deploy]
            app = "PAY"
            mode = "read"
            """))
        self.source = self.ws / "stories" / "PAY-1.md"
        self.source.parent.mkdir()
        self.source.write_text("---\nstory_key: PAY-1\n---\n# Retry payment\n")
        git(self.ws, "add", "-A")
        git(self.ws, "commit", "--quiet", "-m", "Factory Workspace with App repos")

    def run(self, *args: str, ok: bool = True) -> dict:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.chdir(self.ws), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([*args, "--json"])
        data = json.loads(out.getvalue())
        data["exit"] = code
        if args[:2] == ("gate", "run"):
            ok = ok and code in (0, 1)  # a failed gate is a normal outcome, reported with exit 1
        if ok and code != 0 and not (args[:2] == ("gate", "run") and code == 1):
            raise AssertionError(f"{args} failed: {data.get('error')}")
        if not ok and code == 0:
            raise AssertionError(f"{args} unexpectedly succeeded")
        return data

    def trail(self, iid: str = "PAY-1") -> Path:
        return self.ws / ".software-factory" / "intents" / iid

    def write(self, name: str, text: str, iid: str = "PAY-1") -> None:
        path = self.trail(iid) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def plan(self, iid: str = "PAY-1", paths: tuple[str, ...] = ("src/**", "tests/**"), **extra) -> None:
        plan = {"repos": [{"name": "pay-api", "paths": list(paths)}], "tasks": [task(1)], **extra}
        self.write("plan.json", json.dumps(plan), iid)

    def review(self, result: str, iid: str = "PAY-1", ok: bool = True) -> dict:
        """Append a round to tech-review.md, then record it. A question also gets its round in escalations.md."""
        path = self.trail(iid) / "tech-review.md"
        text = path.read_text() if path.exists() else "# Technical Review\n"
        path.write_text(text + f"\n## Round {text.count('## Round') + 1} · {result}\n")
        if result == "question":
            self.escalation("question", iid, stage="design")
        return self.run("tech-review", iid, result, ok=ok)

    def escalation(self, kind: str, iid: str = "PAY-1", stage: str = "build", what: str = WHAT,
                   roles: str = "### For PO\n\n1. Should a second refund be refused?\n   - (a) yes\n   - (b) no\n"
                          "   - Proposed: (a)\n") -> None:
        """Append the round design or build writes to escalations.md before it escalates."""
        path = self.trail(iid) / "escalations.md"
        text = path.read_text() if path.exists() else "# Escalations\n"
        n = len(re.findall(r"^## Round", text, re.M)) + 1
        section = f"### What happened\n\n{what}\n\n" if what is not None else ""
        path.write_text(text + f"\n## Round {n} · 2026-12-06 · {stage} · {kind}\n\n{section}{roles}")

    def to_verified(self, iid: str = "PAY-1") -> None:
        self.run("intent", "new", iid, "--kind", "story", "--title", "Retry payment", "--source", str(self.source))
        self.write("source.md", "story", iid)
        self.write("intent.md", intent_md(iid), iid)
        self.write("readiness.md", READY, iid)
        self.run("intent", "advance", iid, "verified")

    def to_split(self) -> None:
        """PAY-1 verified with three acceptance criteria and set Complicated."""
        self.to_verified()
        self.write("intent.md", intent_md(acs=("AC-1", "AC-2", "AC-3")).replace("- refunds", "AC-7 elsewhere"))
        self.run("intent", "set", "PAY-1", "--complexity", "complicated", "--rule", "multiple-outcomes")

    def breakdown(self, rows: list[tuple[str, str, str]]) -> None:
        table = "".join(f"| {cid} | Part {cid} | PAY: pay-api | {acs} | {deps} |\n" for cid, acs, deps in rows)
        self.write("breakdown.md", "# Breakdown\n\n| Child | Title | Apps and repos | Acceptance criteria | Depends on |\n"
                   "|---|---|---|---|---|\n" + table)

    def to_approved(self, iid: str = "PAY-1", **plan_extra) -> None:
        """From 'verified' to 'solution-approved' as a Simple Intent."""
        self.run("intent", "set", iid, "--complexity", "simple")
        self.write("impact.md", self.impact(), iid)
        self.run("intent", "advance", iid, "analysed")
        self.write("solution.md", "solution", iid)
        self.plan(iid, **plan_extra)
        self.run("intent", "advance", iid, "solution-proposed")
        self.review("pass", iid)
        self.run("intent", "advance", iid, "solution-approved", "--by", "dev")

    def gate_read_repo(self, name: str = "pay-deploy") -> None:
        """Give a read repo test and lint gates, as /factory init does before the factory changes it."""
        cfg = self.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace(f'[repos.{name}]\napp = "PAY"\nmode = "read"\n',
                       f'[repos.{name}]\napp = "PAY"\nmode = "read"\ngates = [\n  {{ kind = "test", run = {toml_list(PASS)} }},\n'
                       f'  {{ kind = "lint", run = {toml_list(PASS)} }},\n]\n'))

    def impact(self) -> str:
        """An impact.md that records the commit each App repo was read at."""
        rows = "".join(f"| {name} | {git(self.ws / name, 'rev-parse', 'HEAD').strip()} |\n" for name in self.remotes)
        return "# Impact\n\n## Read at\n\n| Repo | Commit |\n|---|---|\n" + rows

    def to_building(self, iid: str = "PAY-1", **plan_extra) -> None:  # plan_extra: paths=, dependency_changes=, ...
        self.to_verified(iid)
        self.to_approved(iid, **plan_extra)
        self.run("branch", "create", iid)
        self.write("coverage.json", json.dumps({"EC-1": [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_run"}]}), iid)

    def merge(self) -> str:
        """Merge the workspace's current Intent Branch into main, as its workspace pull request would, and stay on
        main (ADR-0012). Files a stage left uncommitted go with it."""
        branch = gitutil.current_branch(self.ws)
        git(self.ws, "add", "-A")
        if git(self.ws, "status", "--porcelain").strip():
            git(self.ws, "commit", "--quiet", "-m", f"{branch}: the rest")
        git(self.ws, "switch", "--quiet", "main")
        git(self.ws, "merge", "--quiet", "--no-ff", "-m", f"merge {branch}", branch)
        return branch

    def child(self, iid: str) -> None:
        """Merge the current branch (the parent's, or a sibling's), then continue the Child Intent on its own."""
        self.merge()
        self.run("intent", "checkout", iid)

    def change(self, rel: str, text: str, repo: str = "pay-api", commit: bool = True) -> None:
        path = self.ws / repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        if commit:
            git(self.ws / repo, "add", "-A")
            git(self.ws / repo, "commit", "--quiet", "-m", f"PAY-1: change {rel} [DT-1]")


class TempCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()


class ConfigTests(TempCase):
    def test_init_never_overwrites(self):
        w = Workspace(self.tmp)
        before = (w.ws / ".software-factory" / "factory.toml").read_text()
        result = w.run("workspace", "init")
        self.assertEqual(result["created"], [])
        self.assertEqual(before, (w.ws / ".software-factory" / "factory.toml").read_text())
        self.assertIn(".software-factory/cache/", (w.ws / ".gitignore").read_text())
        self.assertIn("~$*", (w.ws / ".gitignore").read_text())  # Office lock files, such as ~$Master.xlsx
        self.assertNotIn(".software-factory/intents/\n", (w.ws / ".gitignore").read_text())  # committed (ADR-0006)
        with contextlib.chdir(w.ws / "stories"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["workspace", "init"]), 0)
        self.assertFalse((w.ws / "stories" / ".software-factory").exists())

    def test_language_is_reported_for_the_skills(self):
        self.assertEqual(cfgmod.validate({})["workspace"]["language"], "en")
        self.assertEqual(cfgmod.validate({"workspace": {"language": "th"}})["workspace"]["language"], "th")
        with self.assertRaises(ConfigError) as ctx:
            cfgmod.validate({"workspace": {"language": "Thai!"}})
        self.assertIn("workspace.language must be a language code", str(ctx.exception))
        w = Workspace(self.tmp)
        result = w.run("config", "check")
        self.assertEqual(result["language"], "en")
        self.assertIn("Language of what people read: en", result["message"])

    def test_a_tech_gov_skill_names_where_to_get_it(self):
        cfgmod.validate({"knowledge": {"tech_gov": [{"kind": "skill", "name": "corp", "source": "https://example.com/corp"}]}})
        with self.assertRaises(ConfigError) as ctx:
            cfgmod.validate({"knowledge": {"tech_gov": [{"kind": "skill", "name": "corp", "source": 3}]}})
        self.assertIn("knowledge.tech_gov[0].source must be a string", str(ctx.exception))
        w = Workspace(self.tmp, knowledge='[knowledge]\ntech_gov = [{ kind = "skill", name = "corp-standards", '
                                          'source = "https://example.com/corp-standards" }]')
        check = w.run("preflight")["agent_checks"][0]
        self.assertIn("install the 'corp-standards' skill in your agent, from https://example.com/corp-standards", check["fix"])
        self.assertIn("from https://example.com/corp-standards", " ".join(w.run("config", "check")["notes"]))

    def test_template_is_valid(self):
        ws = self.tmp / "x-workspace"
        make_repo(ws, {"a": "a"})
        with contextlib.chdir(ws), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["workspace", "init"]), 0)
            self.assertEqual(main(["config", "check"]), 0)

    def test_unknown_keys_and_bad_values_are_reported(self):
        with self.assertRaises(ConfigError) as ctx:
            cfgmod.validate({"workspace": {"nme": "x", "git_host": "gitlab"}, "extra": {},
                             "apps": [{"name": "PAY"}],
                             "repos": {"pay-api": {"app": "NOPE", "gates": [{"kind": "test", "run": "make test"}]}}})
        msg = str(ctx.exception)
        for part in ("workspace.nme", "git_host", "[extra]", "must name a configured app", "argv"):
            self.assertIn(part, msg)
        with self.assertRaises(ConfigError) as ctx:
            cfgmod.validate({"apps": [{"name": "PAY"}], "loop": {"code_review": "deep"},
                             "repos": {"pay-api": {"app": "PAY", "tests": ["../other/**"]}}})
        for part in ("repos.pay-api.tests must be a list of relative globs", "loop.code_review"):
            self.assertIn(part, str(ctx.exception))

    def test_custom_checklist_must_exist(self):
        w = Workspace(self.tmp, knowledge='[readiness]\nchecklist = "dor.md"')
        self.assertIn("checklist not found", w.run("config", "check", ok=False)["error"])
        (w.ws / "dor.md").write_text("| 1 | Goal | OK | x |\n")
        self.assertTrue(w.run("config", "check")["notes"][0].endswith("dor.md"))

    def test_confluence_needs_each_apps_root_page(self):
        with self.assertRaises(ConfigError):
            cfgmod.validate({"publish": {"target": "confluence", "mermaid_extension": "x"}, "apps": [{"name": "PAY"}]})
        link = "https://example.atlassian.net/wiki/spaces/PAY/pages/2788065312/Technical+spec"
        data = cfgmod.validate({"publish": {"target": "confluence", "mermaid_extension": "x"},
                                "apps": [{"name": "PAY", "confluence_root": link}]})
        self.assertEqual(cfgmod.Config(Path("."), data).root_page("PAY"), "2788065312")
        with self.assertRaisesRegex(ConfigError, "page link or ID"):
            cfgmod.validate({"apps": [{"name": "PAY", "confluence_root": "https://example.com/wiki/spaces/PAY"}]})

    def test_the_old_app_page_id_is_refused_with_what_replaced_it(self):
        with self.assertRaisesRegex(ConfigError, "replaced by confluence_root"):
            cfgmod.validate({"apps": [{"name": "PAY", "confluence_page_id": "123"}]})

    def test_mermaid_macro_on_confluence_needs_the_apps_extension(self):
        with self.assertRaisesRegex(ConfigError, "mermaid_extension"):
            cfgmod.validate({"publish": {"target": "confluence"}, "apps": [{"name": "PAY", "confluence_root": "1"}]})
        cfgmod.validate({"publish": {"target": "confluence", "diagrams": "image"},
                         "apps": [{"name": "PAY", "confluence_root": "1"}]})

    def test_gate_rules_can_only_tighten(self):
        base = cfgmod.load_rules(cfgmod.BUNDLED_GATE_RULES)
        eff = cfgmod.merge_rules(base, {"secret_patterns": ["corp-[0-9]{8}"], "gate_timeout_seconds": 60},
                                 {"max_repair_rounds": 2})
        self.assertIn("corp-[0-9]{8}", eff["secret_patterns"])
        self.assertEqual((eff["gate_timeout_seconds"], eff["max_repair_rounds"]), (60, 2))
        for gates, loop in (({"gate_timeout_seconds": 5000}, {}), ({}, {"max_repair_rounds": 9})):
            with self.assertRaises(ConfigError):
                cfgmod.merge_rules(base, gates, loop)

    def test_write_repo_without_required_gate_kind_fails_check(self):
        w = Workspace(self.tmp)
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('{ kind = "lint"', '{ kind = "style"'))
        self.assertEqual(w.run("config", "check", ok=False)["exit"], 2)

    def test_enterprise_rules_from_git(self):
        rules_repo = self.tmp / "tech-gov"
        text = cfgmod.BUNDLED_GATE_RULES.read_text().replace("max_repair_rounds = 3", "max_repair_rounds = 2")
        make_repo(rules_repo, {"gate-rules.toml": text})
        w = Workspace(self.tmp, knowledge=f'[knowledge]\ngate_rules = {{ kind = "git", url = "{rules_repo}", ref = "main", path = "gate-rules.toml" }}')
        result = w.run("config", "check")
        self.assertEqual(result["gate_rules"]["max_repair_rounds"], 2)
        self.assertTrue((w.ws / ".software-factory" / "cache").is_dir())


class WorkspaceTests(TempCase):
    def test_add_app_adds_repos_as_submodules(self):
        w = Workspace(self.tmp)
        portal = make_remote(self.tmp, "web-portal", {"a": "a"})
        ui = make_remote(self.tmp, "web-ui", {"a": "a"})
        w.run("workspace", "add-app", "WEB", "--list", ok=False)  # nothing to list without GitHub
        self.assertIn("URLs or paths", w.run("workspace", "add-app", "WEB", ok=False)["error"])
        rel = f"../remotes/{ui.name}"  # a relative path is stored as an absolute one
        result = w.run("workspace", "add-app", "WEB", "--repos", f"{portal},{rel}", "--write", "web-ui")
        self.assertEqual(result["submodules_added"], ["web-portal", "web-ui"])
        modules = (w.ws / ".gitmodules").read_text()
        self.assertIn(f"url = {ui.resolve()}", modules)
        self.assertIn("ignore = all", modules)
        self.assertTrue((w.ws / "web-ui" / "a").exists())
        cfg = cfgmod.load(w.ws)
        self.assertEqual((cfg.repos["web-ui"]["mode"], cfg.repos["web-portal"]["mode"]), ("write", "read"))
        self.assertEqual(cfg.repos["web-ui"]["app"], "WEB")
        # a second run adds nothing
        self.assertEqual(w.run("workspace", "add-app", "WEB", "--repos", str(ui), "--write", "web-ui")["submodules_added"], [])
        self.assertEqual((w.ws / ".gitmodules").read_text().count('[submodule "web-ui"]'), 1)
        # the workspace stays clean while a repo gets new commits
        (w.ws / "web-ui" / "b").write_text("b")
        git(w.ws / "web-ui", "add", "-A")
        git(w.ws / "web-ui", "-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "--quiet", "-m", "b")
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "web")
        self.assertEqual(git(w.ws, "status", "--porcelain").strip(), "")

    def test_add_app_refuses_a_folder_in_the_way(self):
        w = Workspace(self.tmp)
        ui = make_remote(self.tmp, "web-ui", {"a": "a"})
        (w.ws / "web-ui").mkdir()
        (w.ws / "web-ui" / "notes.txt").write_text("mine")
        self.assertIn("isn't a submodule", w.run("workspace", "add-app", "WEB", "--repos", str(ui), ok=False)["error"])

    def test_github_add_app_uses_https_urls(self):
        w = Workspace(self.tmp)
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('name = "pay"', 'name = "pay"\ngit_host = "github"\ngit_org = "example-org"', 1))
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text('#!/bin/sh\necho \'[{"name": "web-ui", "isArchived": false, "defaultBranchRef": {"name": "main"}},'
                      ' {"name": "web-old", "isArchived": true}, {"name": "web-workspace"}]\'\n')
        gh.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}):
            listed = w.run("workspace", "add-app", "WEB", "--list")
        self.assertEqual([(c["name"], c["url"]) for c in listed["candidates"]],
                         [("web-ui", "https://github.com/example-org/web-ui.git")])


def run_in(path: Path, *args: str) -> dict:
    out = io.StringIO()
    with contextlib.chdir(path), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main([*args, "--json"])
    data = json.loads(out.getvalue())
    data["exit"] = code
    return data


def by_id(result: dict) -> dict[str, dict]:
    return {c["id"]: c for c in result["checks"]}


class PreflightTests(TempCase):
    def edit_config(self, w: Workspace, old: str, new: str) -> None:
        path = w.ws / ".software-factory" / "factory.toml"
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1))

    def test_outside_a_workspace_reports_setup_and_skips_the_rest(self):
        empty = self.tmp / "new-folder"
        empty.mkdir()
        result = run_in(empty, "preflight")
        self.assertEqual(result["exit"], 1)
        self.assertFalse(result["has_config"])
        checks = by_id(result)
        self.assertEqual(checks["python"]["status"], "ok")
        self.assertEqual(checks["git"]["status"], "ok")
        for cid in ("workspace-git", "factory-toml", "gitignore"):
            self.assertEqual(checks[cid]["status"], "fail", cid)
            self.assertTrue(checks[cid]["fix"])
        self.assertEqual(checks["config"]["status"], "skip")
        self.assertNotIn("repo:pay-api", checks)

    def test_configured_workspace_is_ready(self):
        w = Workspace(self.tmp)
        result = w.run("preflight")
        self.assertTrue(result["ready"], result["failed"])
        checks = by_id(result)
        for cid in ("config", "repo:pay-api", "repo:pay-deploy", "gates:pay-api"):
            self.assertEqual(checks[cid]["status"], "ok", cid)
        self.assertEqual(checks["gh"]["status"], "skip")
        self.assertEqual(checks["atlassian"]["status"], "skip")
        self.assertEqual(result["agent_checks"], [])
        self.assertNotIn("deep:pay-api", checks)
        self.assertTrue(any("--deep" in n for n in result["notes"]))

    def test_names_missing_clone_branch_and_gate_tool(self):
        w = Workspace(self.tmp)
        git(w.ws, "config", "--file", ".gitmodules", "submodule.pay-deploy.branch", "develop")
        add_submodule(w.ws, make_remote(self.tmp, "pay-extra", {"a": "a"}), "pay-extra")
        self.edit_config(w, f'{{ kind = "lint", run = {toml_list(PASS)} }}', '{ kind = "lint", run = ["no-such-tool-xyz"] }')
        result = w.run("preflight", ok=False)
        checks = by_id(result)
        self.assertEqual(sorted(result["failed"]), ["gates:pay-api", "repo:pay-deploy"])
        self.assertIn("no-such-tool-xyz", checks["gates:pay-api"]["detail"])
        self.assertIn("develop", checks["repo:pay-deploy"]["fix"])
        self.assertEqual(checks["repo:pay-extra"]["status"], "warn")
        git(w.ws, "config", "--file", ".gitmodules", "submodule.pay-deploy.branch", "main")
        git(w.ws, "submodule", "deinit", "--quiet", "--force", "pay-deploy")
        missing = by_id(w.run("preflight", ok=False))["repo:pay-deploy"]
        self.assertIn("not cloned", missing["detail"])
        self.assertIn("/factory init", missing["fix"])

    def test_github_checks_use_gh(self):
        w = Workspace(self.tmp)
        self.edit_config(w, 'name = "pay"', 'name = "pay"\ngit_host = "github"\ngit_org = "example-org"')
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text('#!/bin/sh\ncase "$1" in\n  --version) echo "gh version 9.9";;\n'
                      '  auth) exit "${FAKE_GH_AUTH:-0}";;\n  repo) exit "${FAKE_GH_REPO:-0}";;\nesac\n')
        gh.chmod(0o755)
        path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
        with mock.patch.dict(os.environ, {"PATH": path, "FAKE_GH_AUTH": "1"}):
            checks = by_id(w.run("preflight", ok=False))
            self.assertEqual((checks["gh"]["status"], checks["gh-auth"]["status"], checks["gh-org"]["status"]),
                             ("ok", "fail", "skip"))
            self.assertIn("gh auth login", checks["gh-auth"]["fix"])
        with mock.patch.dict(os.environ, {"PATH": path, "FAKE_GH_AUTH": "0", "FAKE_GH_REPO": "1"}):
            self.assertEqual(w.run("preflight", ok=False)["failed"], ["gh-org"])
        with mock.patch.dict(os.environ, {"PATH": path, "FAKE_GH_AUTH": "0", "FAKE_GH_REPO": "0"}):
            self.assertEqual(by_id(w.run("preflight"))["gh-org"]["status"], "ok")

    def test_atlassian_checks_follow_the_config(self):
        w = Workspace(self.tmp, knowledge='[sources]\ntracker = "jira"\n\n[knowledge]\nexisting_apps = "confluence"')
        result = w.run("preflight", ok=False)
        self.assertEqual(sorted(result["failed"]), ["atlassian-site", "confluence-roots"])
        self.assertEqual([a["id"] for a in result["agent_checks"]], ["atlassian-signin"])
        self.assertTrue(any("write access" in n for n in result["notes"]))
        self.edit_config(w, 'tracker = "jira"',
                         'tracker = "jira"\natlassian_site = "example.atlassian.net"\njira_ac_field = "Acceptance Criteria"')
        self.edit_config(w, 'prefix = "pay-"', 'prefix = "pay-"\nconfluence_root = "123456"')
        result = w.run("preflight")
        self.assertEqual([a["id"] for a in result["agent_checks"]],
                         ["atlassian-signin", "atlassian-site-access", "jira-ac-field", "confluence-root:PAY"])
        self.assertIn("123456", result["agent_checks"][-1]["check"])

    def test_tech_gov_skill_is_an_agent_check_and_a_missing_path_fails(self):
        w = Workspace(self.tmp, knowledge='[knowledge]\ntech_gov = [{ kind = "skill", name = "corp-standards" }, '
                                          '{ kind = "path", path = "../no-such-kb" }]')
        result = w.run("preflight", ok=False)
        self.assertEqual(result["failed"], ["tech-gov[1]"])
        self.assertEqual([a["id"] for a in result["agent_checks"]], ["tech-gov-skill:corp-standards"])

    def test_deep_runs_gates_only_on_a_clean_base_branch(self):
        w = Workspace(self.tmp, test_cmd=FAIL)
        result = w.run("preflight", "--deep")
        self.assertTrue(result["ready"])  # a failing base branch is a warning, not a blocker
        deep = by_id(result)["deep:pay-api"]
        self.assertEqual(deep["status"], "warn")
        self.assertIn("test (exit 3)", deep["detail"])
        git(w.ws / "pay-api", "switch", "--quiet", "-c", "feature/x")
        self.assertIn("switch to main", by_id(w.run("preflight", "--deep"))["deep:pay-api"]["detail"])
        git(w.ws / "pay-api", "switch", "--quiet", "main")
        (w.ws / "pay-api" / "src" / "app.py").write_text("changed\n")
        self.assertIn("uncommitted", by_id(w.run("preflight", "--deep"))["deep:pay-api"]["detail"])

    def test_git_user_must_be_set(self):
        folder = self.tmp / "plain"
        folder.mkdir()
        empty = self.tmp / "empty.gitconfig"
        empty.write_text("")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(empty), "GIT_CONFIG_NOSYSTEM": "1"}):
            check = by_id(run_in(folder, "preflight"))["git-user"]
        self.assertEqual(check["status"], "fail")
        self.assertIn("user.name", check["detail"])

    def test_add_app_records_the_technical_record_root(self):
        w = Workspace(self.tmp)
        ui = str(make_remote(self.tmp, "web-ui", {"a": "a"}))
        self.assertIn("page link or ID", w.run("workspace", "add-app", "WEB", "--repos", ui, "--root", "abc", ok=False)["error"])
        w.run("workspace", "add-app", "WEB", "--repos", ui, "--root",
              "https://example.atlassian.net/wiki/spaces/WEB/pages/98765/Technical+spec")
        app = next(a for a in cfgmod.load(w.ws).apps if a["name"] == "WEB")
        self.assertEqual(app["confluence_root"], "98765")
        self.assertIn("already exists",
                      w.run("workspace", "add-app", "PAY", "--repos", ui, "--root", "1", ok=False)["error"])


class BaseBranchTests(TempCase):
    def test_add_app_uses_the_base_branch_where_it_exists(self):
        w = Workspace(self.tmp)
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('name = "pay"', 'name = "pay"\nbase_branch = "develop"', 1))
        ui = make_remote(self.tmp, "web-ui", {"a": "a"})
        git(ui, "branch", "develop", "main")
        portal = make_remote(self.tmp, "web-portal", {"a": "a"})
        result = w.run("workspace", "add-app", "WEB", "--repos", f"{ui},{portal}", "--write", "web-ui")
        modules = {e.name: e.branch for e in __import__("factoryctl.workspace").workspace.read_manifest(w.ws)}
        self.assertEqual((modules["web-ui"], modules["web-portal"]), ("develop", "main"))
        self.assertEqual(result["not_on_base_branch"], {"web-portal": "main"})
        self.assertEqual(git(w.ws / "web-ui", "branch", "--show-current").strip(), "develop")

    def test_init_clones_and_checks_out_for_a_joining_dev(self):
        w = Workspace(self.tmp)
        joiner = self.tmp / "joiner" / "pay-workspace"
        subprocess.run(["git", "clone", "--quiet", str(w.ws), str(joiner)], check=True, capture_output=True)
        self.assertFalse((joiner / "pay-api" / "src").exists())  # submodules not cloned yet
        self.assertIn("not cloned", by_id(run_in(joiner, "preflight"))["repo:pay-api"]["detail"])
        with mock.patch.dict(os.environ, {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "protocol.file.allow",
                                          "GIT_CONFIG_VALUE_0": "always"}):
            result = run_in(joiner, "workspace", "checkout")
        self.assertEqual(result["exit"], 0, result)
        self.assertEqual(sorted(result["cloned"]), ["pay-api", "pay-deploy"])
        self.assertEqual(sorted(result["switched"]), ["pay-api: a detached HEAD → main", "pay-deploy: a detached HEAD → main"])
        self.assertEqual(git(joiner / "pay-api", "branch", "--show-current").strip(), "main")
        self.assertTrue((joiner / "pay-api" / "src" / "app.py").exists())

    def test_checkout_switches_and_updates_only_clean_repos(self):
        w = Workspace(self.tmp)
        deploy = w.ws / "pay-deploy"
        git(deploy, "switch", "--quiet", "-c", "experiment")
        warn = by_id(w.run("preflight"))["checkout:pay-deploy"]
        self.assertEqual(warn["status"], "warn")
        self.assertIn("on experiment, work starts from main", warn["detail"])
        other = other_clone(self.tmp, w.remotes["pay-deploy"])
        (other / "NEW.md").write_text("pushed by someone else\n")
        git(other, "add", "-A")
        git(other, "commit", "--quiet", "-m", "newer")
        git(other, "push", "--quiet", "origin", "main")
        (deploy / "k8s" / "app.yaml").write_text("replicas: 2\n")
        result = w.run("workspace", "checkout")
        self.assertIn("uncommitted", result["skipped"]["pay-deploy"])
        git(deploy, "checkout", "--quiet", "--", ".")
        result = w.run("workspace", "checkout")
        self.assertEqual(result["switched"], ["pay-deploy: experiment → main"])
        self.assertEqual(result["updated"], ["pay-deploy"])
        self.assertTrue((deploy / "NEW.md").exists())
        self.assertNotIn("checkout:pay-deploy", by_id(w.run("preflight")))
        self.assertIn("not in .gitmodules", w.run("workspace", "checkout", "--repos", "nope", ok=False)["error"])

    def test_checkout_leaves_a_repo_on_its_intent_branch(self):
        w = Workspace(self.tmp)
        w.to_building()
        self.assertNotIn("checkout:pay-api", by_id(w.run("preflight")))
        result = w.run("workspace", "checkout")
        self.assertIn("Intent branch feature/PAY-1-retry-payment", result["skipped"]["pay-api"])

    def test_branch_create_starts_from_the_latest_origin_base(self):
        w = Workspace(self.tmp)
        other = other_clone(self.tmp, w.remotes["pay-api"])
        (other / "NEW.md").write_text("pushed by someone else\n")
        git(other, "add", "-A")
        git(other, "commit", "--quiet", "-m", "newer work")
        git(other, "push", "--quiet", "origin", "main")
        newest = git(other, "rev-parse", "HEAD").strip()
        w.to_verified()
        w.to_approved()
        state = w.run("branch", "create", "PAY-1")
        self.assertEqual(state["repos"]["pay-api"]["base_sha"], newest)
        self.assertTrue((w.ws / "pay-api" / "NEW.md").exists())

    def test_branch_create_refuses_unpushed_base_commits(self):
        w = Workspace(self.tmp)
        api = w.ws / "pay-api"
        (api / "LOCAL.md").write_text("not pushed\n")
        git(api, "add", "-A")
        git(api, "commit", "--quiet", "-m", "local only")
        w.to_verified()
        w.to_approved()
        error = w.run("branch", "create", "PAY-1", ok=False)["error"]
        self.assertIn("1 commit(s) that aren't on origin/main", error)

    def test_is_repo_is_false_in_an_uninitialised_submodule(self):
        w = Workspace(self.tmp)
        from factoryctl import gitutil
        git(w.ws, "submodule", "deinit", "--quiet", "--force", "pay-deploy")
        self.assertTrue((w.ws / "pay-deploy").is_dir())
        self.assertFalse(gitutil.is_repo(w.ws / "pay-deploy"))
        self.assertTrue(gitutil.is_repo(w.ws / "pay-api"))


class LifecycleTests(TempCase):
    def test_happy_path_to_building(self):
        w = Workspace(self.tmp)
        w.to_building()
        state = w.run("status", "PAY-1")
        self.assertEqual(state["state"], "building")
        self.assertEqual(state["source_type"], "markdown")
        self.assertEqual(git(w.ws / "pay-api", "rev-parse", "--abbrev-ref", "HEAD").strip(), "feature/PAY-1-retry-payment")
        self.assertIn("complexity: simple", (w.trail() / "intent.md").read_text())

    def test_refused_transitions(self):
        w = Workspace(self.tmp)
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "T", "--source", str(w.source))
        self.assertEqual(w.run("intent", "advance", "PAY-1", "building", ok=False)["exit"], 1)
        self.assertIn("missing", w.run("intent", "advance", "PAY-1", "verified", ok=False)["error"])
        w.write("source.md", "s")
        w.write("intent.md", "i")
        w.write("readiness.md", READY.replace("| 2 | Acceptance criteria | OK", "| 2 | Acceptance criteria | ASSUMED"))
        self.assertIn("may not be ASSUMED", w.run("intent", "advance", "PAY-1", "verified", ok=False)["error"])

    def test_blank_or_missing_items_block_verification(self):
        w = Workspace(self.tmp)
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "T", "--source", str(w.source))
        w.write("source.md", "s")
        w.write("intent.md", "i")
        w.write("readiness.md", READY.replace("| 2 | Acceptance criteria | OK | x |", "| 2 | Acceptance criteria | | |")
                .replace("| 7 | Business rules & validation | OK | x |\n", ""))
        error = w.run("intent", "advance", "PAY-1", "verified", ok=False)["error"]
        self.assertIn("'2 Acceptance criteria' has no status", error)
        self.assertIn("'7 Business rules & validation' has no status", error)

    def test_gaps_go_to_enrichment(self):
        w = Workspace(self.tmp)
        w.run("intent", "new", "PAY-1", "--kind", "jira-task", "--title", "T")
        self.assertEqual(w.run("status", "PAY-1")["source_type"], "jira")
        w.write("source.md", "s")
        w.write("readiness.md", READY.replace("| 11 | UX reference | N/A", "| 11 | UX reference | GAP-CLARIFY"))
        w.write("questions.md", "## BA\n1. Which screen?")
        w.run("intent", "advance", "PAY-1", "needs-enrichment")
        w.write("intent.md", intent_md())
        w.run("intent", "advance", "PAY-1", "verified", ok=False)
        w.write("readiness.md", READY)
        w.run("intent", "advance", "PAY-1", "verified")

    def test_solution_approval_needs_dev_and_pass(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", "i")
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "s")
        w.plan()
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev", ok=False)  # no review yet
        w.run("tech-review", "PAY-1", "pass", ok=False)  # no round written in tech-review.md
        w.review("pass")
        w.run("tech-review", "PAY-1", "pass", ok=False)  # the same round recorded twice
        self.assertEqual(w.run("status", "PAY-1")["waiting_on"], "DEV approval of solution.md")
        w.run("intent", "advance", "PAY-1", "solution-approved", ok=False)  # confirm_solution needs dev
        w.write("design/decisions.md", "changed after review")
        self.assertIn("review it again", w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev", ok=False)["error"])
        w.review("pass")
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")

    def test_plan_with_overrides_needs_dev_even_without_confirm(self):
        w = Workspace(self.tmp)
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace("max_review_rounds = 2", "max_review_rounds = 2\nconfirm_solution = false"))
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", "i")
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "s")
        w.plan(dependency_changes=[{"repo": "pay-api", "file": "go.mod", "reason": "client lib"}])
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.review("pass")
        self.assertIn("DEV must approve", w.run("intent", "advance", "PAY-1", "solution-approved", ok=False)["error"])
        w.plan()  # no dependency change: the AI may approve when confirm_solution = false
        w.review("pass")
        w.run("intent", "advance", "PAY-1", "solution-approved")

    def _proposed(self, w: Workspace, **plan_extra) -> None:
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", "i")
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "s")
        w.plan(**plan_extra)
        w.run("intent", "advance", "PAY-1", "solution-proposed")

    def test_review_rounds_count_fails_in_a_row(self):
        w = Workspace(self.tmp)
        self._proposed(w)
        w.review("fail")
        w.write("solution.md", "s2")
        w.review("pass")
        w.write("solution.md", "s3")  # the DEV asked for a change
        self.assertEqual(w.review("fail")["state"], "solution-proposed")  # 1 fail in a row, cap is 2
        self.assertEqual(w.review("question")["state"], "escalated")  # a question needs no revision first
        self.assertEqual(len(w.run("status", "PAY-1")["reviews"]), 4)
        self.assertIn("PAY-1: Technical Review round 1 fail", git(w.ws, "log", "--format=%s"))  # each round is on record

    def test_review_escalation_cannot_skip_approval(self):
        w = Workspace(self.tmp)
        self._proposed(w)
        w.review("question")
        self.assertIn("not from building", w.run("intent", "advance", "PAY-1", "building", "--by", "dev", ok=False)["error"])
        w.run("intent", "advance", "PAY-1", "solution-proposed", "--by", "dev", "--note", "use option a")

    def test_branch_create_refuses_a_plan_widened_after_approval(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.to_approved()
        w.plan(paths=("**",))
        self.assertIn("changed after the DEV approved", w.run("branch", "create", "PAY-1", ok=False)["error"])

    def test_plan_check_matches_design_and_config(self):
        w = Workspace(self.tmp)
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('mode = "write"', 'mode = "write"\napi_spec = "api/openapi.yaml"', 1)
                       .replace('{ kind = "lint", run = ', f'{{ kind = "api-spec", run = {toml_list(PASS)} }},\n  {{ kind = "lint", run = ', 1))
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", "i")
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "s")
        w.write("design/api/pay-api/spec.yaml", "openapi: 3.0.0\n")
        w.write("design/api/pay-deploy/openapi.yaml", "openapi: 3.0.0\n")
        w.plan(dependency_changes=[{"repo": "pay-api", "file": "src/app.py", "reason": "x"}],
               read_overrides=[{"repo": "pay-deploy", "reason": "x", "approved_by_dev": True}],
               tasks=[{"id": "DT-1", "title": "vague"}])
        error = w.run("intent", "advance", "PAY-1", "solution-proposed", ok=False)["error"]
        for part in ("must be named openapi.yaml", "must include its api_spec", "design/api/pay-deploy/",
                     "read_overrides names 'pay-deploy'", "not a dependency manifest", "Development Task DT-1 needs files"):
            self.assertIn(part, error)
        (w.trail() / "design/api/pay-api/spec.yaml").rename(w.trail() / "design/api/pay-api/openapi.yaml")
        (w.trail() / "design/api/pay-deploy/openapi.yaml").unlink()
        w.plan(paths=("src/**", "tests/**", "api/openapi.yaml"))
        w.run("intent", "advance", "PAY-1", "solution-proposed")

    def test_review_cap_escalates(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", "i")
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "s")
        w.plan()
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.review("fail")
        w.review("pass", ok=False)  # nothing was revised after the fail
        w.write("solution.md", "s, revised")
        self.assertEqual(w.review("fail")["state"], "escalated")
        w.run("intent", "advance", "PAY-1", "solution-proposed", ok=False)  # needs dev
        self.assertIn("--note", w.run("intent", "advance", "PAY-1", "solution-proposed", "--by", "dev", ok=False)["error"])
        state = w.run("intent", "advance", "PAY-1", "solution-proposed", "--by", "dev", "--note", "keep the service layer")
        self.assertEqual(state["review_rounds"], 0)

    def test_read_repo_in_plan_needs_override(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", "i")
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "s")
        w.write("plan.json", json.dumps({"repos": [{"name": "pay-deploy", "paths": ["k8s/**"]}]}))
        self.assertIn("read repo", w.run("intent", "advance", "PAY-1", "solution-proposed", ok=False)["error"])
        w.write("plan.json", json.dumps({"repos": [{"name": "pay-deploy", "paths": ["k8s/**"]}],
                                         "read_overrides": [{"repo": "pay-deploy", "reason": "new env var", "approved_by_dev": True}],
                                         "tasks": [task(1, repos=("pay-deploy",))]}))
        error = w.run("intent", "advance", "PAY-1", "solution-proposed", ok=False)["error"]
        self.assertIn("pay-deploy has no gate of kind test, lint", error)  # it could never pass the gate
        self.assertIn("/factory init", error)
        self.assertEqual(by_id(w.run("preflight", ok=False))["gates-needed:pay-deploy"]["status"], "fail")
        w.gate_read_repo()
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('[repos.pay-deploy]\napp = "PAY"\nmode = "read"\n',
                                               '[repos.pay-deploy]\napp = "PAY"\nmode = "read"\napi_spec = "api/spec.yaml"\n'))
        self.assertIn("pay-deploy has no gate of kind api-spec", w.run("intent", "advance", "PAY-1", "solution-proposed",
                                                                         ok=False)["error"])  # a changed spec must be validated
        cfg.write_text(cfg.read_text().replace('api_spec = "api/spec.yaml"\n', ''))
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        self.assertEqual(by_id(w.run("preflight"))["gates-needed:pay-deploy"]["status"], "ok")

    def test_complexity_records_the_rule_that_fired(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "complicated", ok=False)  # which rule?
        w.run("intent", "set", "PAY-1", "--complexity", "complicated", "--rule", "big", ok=False)
        w.run("intent", "set", "PAY-1", "--complexity", "simple", "--rule", "too-large", ok=False)
        state = w.run("intent", "set", "PAY-1", "--complexity", "complicated", "--rule", "new-integration,multiple-outcomes")
        self.assertEqual(state["complexity_rules"], ["new-integration", "multiple-outcomes"])
        w.run("intent", "advance", "PAY-1", "analysed", ok=False)  # Complicated never goes straight to design

    def test_breakdown_creates_children(self):
        w = Workspace(self.tmp)
        w.to_split()
        w.run("intent", "new", "PAY-1.1", "--kind", "story", "--title", "x", ok=False)  # only from breakdown.md
        self.assertIn("breakdown.md is missing", w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", ok=False)["error"])
        w.breakdown([("PAY-1.1", "AC-1", "PAY-1.2"), ("PAY-1.2", "AC-2, AC-9", "")])
        error = w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", ok=False)["error"]
        for part in ("AC-3 is not assigned", "AC-9 is not an acceptance criterion", "only on earlier Child Intents"):
            self.assertIn(part, error)
        w.breakdown([("PAY-1.1", "AC-1, AC-2", "–"), ("PAY-1.2", "AC-3", "PAY-1.1")])
        w.run("intent", "advance", "PAY-1", "broken-down", ok=False)  # the DEV approves the breakdown
        state = w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved as proposed")
        self.assertEqual(state["children"], ["PAY-1.1", "PAY-1.2"])
        child = w.run("status", "PAY-1.2")
        self.assertEqual((child["state"], child["parent"], child["depends_on"]), ("gathered", "PAY-1", ["PAY-1.1"]))
        self.assertEqual(child["source"], w.run("status", "PAY-1")["source"])
        self.assertEqual((w.trail("PAY-1.2") / "source.md").read_text(), "story")
        self.assertEqual(w.run("status", "PAY-1")["waiting_on"], "its Child Intents")

    def test_breakdown_refuses_what_it_cannot_read(self):
        w = Workspace(self.tmp)
        w.to_split()
        w.breakdown([("**PAY-1.1**", "AC-1, AC-2", "–"), ("PAY-1.2", "AC-3", "PAY-1.1, PAY-7"),
                     ("PAY 1.3", "AC-3", "PAY-1.2"), ("PAY-1.3", "AC-1..AC-3", "3.1")])
        error = w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "ok", ok=False)["error"]
        for part in ("'PAY 1.3' is not a Child Intent", "depends on 'PAY-7'", "depends on '3.1'", "not a range"):
            self.assertIn(part, error)
        self.assertNotIn("PAY-1.1**", error)  # emphasis around an ID is fine
        w.breakdown([("PAY-1.1", "AC-1, AC-2", ""), ("PAY-1.2", "AC-3", "PAY-1.1")])
        w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", ok=False)  # the DEV's decision, as a note
        w.write("state.json", json.dumps({"id": "PAY-1.2"}), "PAY-1.2")  # left over from an earlier attempt
        self.assertIn("nothing was created", w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev",
                                                   "--note", "ok", ok=False)["error"])
        self.assertFalse((w.trail("PAY-1.1") / "state.json").exists())
        (w.trail("PAY-1.2") / "state.json").unlink()
        state = w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved as proposed")
        self.assertEqual([r["acs"] for r in state["breakdown"]], [["AC-1", "AC-2"], ["AC-3"]])

    def test_child_complexity_and_simple_without_breakdown(self):
        w = Workspace(self.tmp)
        w.to_split()
        w.breakdown([("PAY-1.1", "AC-1, AC-2", ""), ("PAY-1.2", "AC-3", "PAY-1.1")])
        self.assertEqual(w.run("status", "PAY-1")["waiting_on"], "DEV approval of breakdown.md")
        w.run("intent", "set", "PAY-1", "--complexity", "simple")  # the DEV says it is Simple after all
        self.assertEqual(w.run("status", "PAY-1")["waiting_on"], "design")
        w.write("impact.md", "impact")
        self.assertIn("no breakdown.md", w.run("intent", "advance", "PAY-1", "analysed", ok=False)["error"])
        (w.trail() / "breakdown.md").unlink()
        w.run("intent", "advance", "PAY-1", "analysed")

        w2 = Workspace(self.tmp / "second")
        w2.to_split()
        w2.breakdown([("PAY-1.1", "AC-1, AC-2", ""), ("PAY-1.2", "AC-3", "PAY-1.1")])
        w2.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved")
        self.assertIn("builds after PAY-1.1", w2.run("status", "PAY-1.2")["waiting_on"])
        w2.child("PAY-1.2")
        w2.write("intent.md", intent_md("PAY-1.2", parent="PAY-1"), "PAY-1.2")
        w2.write("readiness.md", READY, "PAY-1.2")
        w2.run("intent", "advance", "PAY-1.2", "verified")
        w2.run("intent", "set", "PAY-1.2", "--complexity", "complicated", "--rule", "new-integration", ok=False)
        w2.run("intent", "set", "PAY-1.2", "--complexity", "simple")
        text = (w2.trail("PAY-1.2") / "intent.md").read_text()
        self.assertIn("complexity: simple\n---\n\n## Goal", text)
        self.assertNotIn(" \n", text)

    def test_parent_publishes_when_every_child_has(self):
        w = Workspace(self.tmp)
        w.to_split()
        w.breakdown([("PAY-1.1", "AC-1, AC-2", ""), ("PAY-1.2", "AC-3", "PAY-1.1")])
        w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved")
        sha = git(w.ws / "pay-api", "rev-parse", "HEAD").strip()
        for iid in ("PAY-1.1", "PAY-1.2"):
            w.child(iid)  # after the parent's branch, then PAY-1.1's, has merged
            state_file = w.trail(iid) / "state.json"
            state = json.loads(state_file.read_text())  # as if the child had run the whole loop
            state.update(state="merged", repos={"pay-api": {"branch": "main", "base_branch": "main", "base_sha": sha}})
            state_file.write_text(json.dumps(state))
            w.write("delivery.md", f"# Delivery Record {iid}\n", iid)
            self.assertEqual(w.run("publish", "local", iid)["state"], "published")
            parent_page = (w.ws / "published" / "PAY" / "intents" / "PAY-1.md").read_text()
            # the Child Intent being published is still `merged` while its pages are built: shown as published
            self.assertRegex(parent_page, rf"- \[{re.escape(iid)} · [^\]]+\]\({re.escape(iid)}\.md\) \(published\)")
            expected = "broken-down" if iid == "PAY-1.1" else "published"
            self.assertEqual(w.run("status", "PAY-1")["state"], expected)
        self.assertTrue((w.ws / "stories" / "PAY-1.PAY-1.2.delivery.md").exists())

    def test_child_waits_for_its_dependency(self):
        w = Workspace(self.tmp)
        w.to_split()
        w.breakdown([("PAY-1.1", "AC-1, AC-2", ""), ("PAY-1.2", "AC-3", "PAY-1.1")])
        w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved")
        w.merge()
        for iid in ("PAY-1.2", "PAY-1.1"):
            w.run("intent", "checkout", iid)
            w.write("intent.md", intent_md(iid, parent="PAY-1"), iid)
            w.write("readiness.md", READY, iid)
            w.run("intent", "advance", iid, "verified")
            if iid == "PAY-1.2":  # PAY-1.1 is still gathered on main: its own branch isn't merged
                w.to_approved("PAY-1.2")
                self.assertIn("PAY-1.1 (gathered)", w.run("branch", "create", "PAY-1.2", ok=False)["error"])
                self.assertEqual(w.run("status", "PAY-1.2")["waiting_on"], "PAY-1.1 (gathered) to merge")
        w.to_approved("PAY-1.1")
        w.run("branch", "create", "PAY-1.1")  # no dependency: builds at once


class EdgeCaseMatrixTests(TempCase):
    def verify(self, w: Workspace, text: str, ok: bool = True) -> dict:
        w.write("intent.md", text)
        return w.run("intent", "advance", "PAY-1", "verified", ok=ok)

    def start(self) -> Workspace:
        w = Workspace(self.tmp)
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", "--source", str(w.source))
        w.write("source.md", "story")
        w.write("readiness.md", READY)
        return w

    def test_every_acceptance_criterion_needs_a_row(self):
        w = self.start()
        rows = "| EC-1 | a payment | it is retried | it succeeds | AC-1 | source |\n"
        error = self.verify(w, intent_md(acs=("AC-1", "AC-2"), rows=rows), ok=False)["error"]
        self.assertIn("AC-2 is not refined by any Edge-Case Matrix row", error)

    def test_a_row_must_refine_an_existing_criterion(self):
        w = self.start()
        rows = ("| EC-1 | a payment | it is retried | it succeeds | AC-1 | source |\n"
                "| EC-2 | a refund | it arrives | it is ignored | AC-9 | assumed |\n"
                "| EC-3 | a refund | it arrives twice | it is ignored | – | assumed |\n")
        error = self.verify(w, intent_md(rows=rows), ok=False)["error"]
        self.assertIn("EC-2 refines AC-9, which is not an acceptance criterion", error)
        self.assertIn("EC-3 refines no acceptance criterion", error)

    def test_rows_need_given_when_then_and_their_own_id(self):
        w = self.start()
        rows = ("| EC-1 | a payment | it is retried |  | AC-1 | source |\n"
                "| EC-1 | a refund | | it is ignored | AC-1 | assumed |\n"
                "| E2 | a refund | it arrives | it is ignored | AC-1 | assumed |\n"
                "| EC-4 | a refund | it arrives | it is ignored | AC-1 | guessed |\n")
        error = self.verify(w, intent_md(rows=rows), ok=False)["error"]
        for part in ("EC-1 has an empty Then", "EC-1 has an empty When", "duplicate row EC-1",
                     "'E2' is not a row id (EC-1, EC-2, …)", "EC-4 Origin 'guessed'"):
            self.assertIn(part, error)

    def test_a_matrix_it_cannot_read_is_refused(self):
        w = self.start()
        no_matrix = intent_md().replace("## Edge-Case Matrix", "## Edge cases")
        self.assertIn("intent.md has no '## Edge-Case Matrix' table", self.verify(w, no_matrix, ok=False)["error"])
        no_column = intent_md().replace("| Origin |", "|").replace("| source |", "|")
        self.assertIn("Edge-Case Matrix is missing columns: ['origin']", self.verify(w, no_column, ok=False)["error"])
        no_acs = intent_md().replace("- **AC-1** ac-1 holds\n", "")
        self.assertIn("intent.md has no AC-n under '## Acceptance criteria'", self.verify(w, no_acs, ok=False)["error"])

    def test_a_child_is_checked_against_its_own_criteria(self):
        w = Workspace(self.tmp)
        w.to_split()
        w.breakdown([("PAY-1.1", "AC-1, AC-2", ""), ("PAY-1.2", "AC-3", "PAY-1.1")])
        w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved")
        w.child("PAY-1.2")
        w.write("readiness.md", READY, "PAY-1.2")
        w.write("intent.md", intent_md("PAY-1.2", parent="PAY-1", rows="| EC-1 | a | b | c | AC-3 | source |\n"), "PAY-1.2")
        error = w.run("intent", "advance", "PAY-1.2", "verified", ok=False)["error"]
        self.assertIn("EC-1 refines AC-3, which is not an acceptance criterion", error)
        w.write("intent.md", intent_md("PAY-1.2", parent="PAY-1").replace("- **AC-1** ac-1 holds", "- **AC-1** ac-1 holds (parent AC-3)")
                .replace("| AC-1 | source |", "| AC-1 | source (parent EC-4) |"), "PAY-1.2")
        w.run("intent", "advance", "PAY-1.2", "verified")  # "(parent AC-3)" is a note, not a criterion of the child
        w.run("intent", "set", "PAY-1.2", "--complexity", "simple")
        self.assertEqual(w.run("status", "PAY-1.2")["waiting_on"], "design · builds after PAY-1.1 (gathered) merge")


def task(n: int = 1, serves: tuple[str, ...] = ("AC-1",), repos: tuple[str, ...] = ("pay-api",), **extra) -> dict:
    return {"id": f"DT-{n}", "title": f"task {n}", "repos": list(repos), "files": ["src/app.py"],
            "action": "add the retry", "rationale": "AC needs it", "serves": list(serves), "status": "todo", **extra}


class DevelopmentTaskTests(TempCase):
    def to_analysed(self) -> Workspace:
        w = Workspace(self.tmp)
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", "impact")
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "solution")
        return w

    def test_a_solution_needs_development_tasks(self):
        w = self.to_analysed()
        w.plan(tasks=[])
        error = w.run("intent", "advance", "PAY-1", "solution-proposed", ok=False)["error"]
        self.assertIn("plan.json needs the Development Tasks", error)
        self.assertIn("plan.json needs the Development Tasks", w.run("plan", "check", "PAY-1", ok=False)["error"])

    def test_tasks_name_their_work_and_serve_every_criterion(self):
        w = self.to_analysed()
        w.write("intent.md", intent_md(acs=("AC-1", "AC-2")))
        w.plan(tasks=[task(1, repos=("pay-deploy",)), task(1), task(2, serves=("AC-9",)),
                      task(3, files=[], action=""), task(4, status="started"), {"id": "T4", "title": "x"}])
        error = w.run("intent", "advance", "PAY-1", "solution-proposed", ok=False)["error"]
        for part in ("Development Task DT-1 names repos outside the plan: ['pay-deploy']", "duplicate Development Task id DT-1",
                     "Development Task DT-2 serves AC-9, which is not an acceptance criterion", "Development Task DT-3 needs files",
                     "Development Task DT-3 needs an action", "Development Task DT-4 status 'started' must be todo or done",
                     "Development Task id 'T4' must be DT-<n>", "AC-2 is not served by any Development Task"):
            self.assertIn(part, error)
        w.plan(tasks=[task(1), task(2, serves=("AC-1", "AC-2"))])
        w.run("intent", "advance", "PAY-1", "solution-proposed")

    def test_approval_fixes_the_tasks_but_not_their_progress(self):
        w = Workspace(self.tmp)
        w.to_building(tasks=[task(1), task(2)])
        w.change("src/app.py", "x = 2\n")
        w.plan(tasks=[task(1, status="done"), task(2, status="done")])
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])
        w2 = Workspace(self.tmp / "second")
        w2.to_building(tasks=[task(1), task(2)])
        w2.change("src/app.py", "x = 2\n")
        w2.plan(tasks=[task(1, action="also rewrite the client"), task(2)])  # the AI re-plans after approval
        result = w2.run("gate", "run", "PAY-1")
        self.assertFalse(result["checks"]["scope"]["passed"])


DIAGRAMS = "## Diagrams\n\n| File | Type | Required because | Covers |\n|---|---|---|---|\n"


class DiagramTests(TempCase):
    def test_listed_diagrams_and_design_files_match(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", "impact")
        w.run("intent", "advance", "PAY-1", "analysed")
        w.plan()
        w.write("design/sequence-retry.mmd", "sequenceDiagram\n")
        w.write("design/state-payment.mmd", "stateDiagram-v2\n")
        w.write("solution.md", "# Solution\n\n" + DIAGRAMS +
                "| `design/sequence-retry.mmd` | sequence | crosses the bank | AC-1, EC-1 |\n"
                "| design/activity-refund.mmd | activity | three branches | AC-1 |\n")
        error = w.run("plan", "check", "PAY-1", ok=False)["error"]
        self.assertIn("design/activity-refund.mmd is listed under Diagrams but missing", error)
        self.assertIn("design/state-payment.mmd is not listed under '## Diagrams' in solution.md", error)

    def test_each_diagram_is_named_for_its_type(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", "impact")
        w.run("intent", "advance", "PAY-1", "analysed")
        w.plan()
        for name in ("flow-retry.mmd", "component-PAY.mmd", "data-PAY.mmd", "state-payment.mmd"):
            w.write(f"design/{name}", "erDiagram\n" if name.startswith("data-") else "flowchart LR\n")
        w.write("design/changes.md", "# What changed\n\n## component-PAY.mmd\n\n- added the ledger\n\n"
                "## data-PAY.mmd\n\n- added REFUND\n")
        rows = ("| flow-retry.mmd | sequence | x | AC-1 |\n| component-PAY.mmd | C4 | x | AC-1 |\n"
                "| data-PAY.mmd | data model | x | AC-1 |\n| state-payment.mmd | State | x | AC-1 |\n")
        w.write("solution.md", "# Solution\n\n" + DIAGRAMS + rows)
        error = w.run("plan", "check", "PAY-1", ok=False)["error"]
        self.assertIn("design/flow-retry.mmd is a sequence diagram, so its file name starts with 'sequence-'", error)
        self.assertIn("design/component-PAY.mmd has type 'c4'", error)
        self.assertNotIn("data-PAY", error)
        self.assertNotIn("state-payment", error)
        (w.trail() / "design" / "flow-retry.mmd").rename(w.trail() / "design" / "sequence-retry.mmd")
        w.write("solution.md", "# Solution\n\n" + DIAGRAMS + rows.replace("flow-retry", "sequence-retry").replace("C4", "component"))
        w.run("plan", "check", "PAY-1")
        w.run("intent", "advance", "PAY-1", "solution-proposed")


MAPPINGS = "## Field Mappings\n\n| File | API | Covers |\n|---|---|---|\n"
ER_PAY = 'erDiagram\n  PAYMENT {\n    bigint id PK "the payment"\n    numeric amount "in THB"\n  }\n'
MAPPING = ("# Field Mapping: pay-api POST /payments\n\n| Field | Column | Rule | AC |\n|---|---|---|---|\n"
           "| `request.body.amount` | `PAYMENT.amount` | more than 0 | AC-1 |\n| `response.body.id` | `PAYMENT.id` | | |\n")


class TechnicalRecordDiagramTests(TempCase):
    """The checks behind the Technical Record's pages: whole-App diagrams, ER diagrams and API-tied sequences."""

    def analysed(self, w: Workspace) -> None:
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", "impact")
        w.run("intent", "advance", "PAY-1", "analysed")
        w.plan()

    def test_whole_app_diagrams_are_named_for_an_app_and_say_what_changed(self):
        w = Workspace(self.tmp)
        self.analysed(w)
        w.write("design/component-WEB.mmd", "flowchart LR\n")
        w.write("design/er-PAY.mmd", "%% the App's tables\nflowchart LR\n")
        w.write("solution.md", "# Solution\n\n" + API_DIAGRAMS + "| component-WEB.mmd | component | x | AC-1 | |\n"
                "| er-PAY.mmd | ER | x | AC-1 | – |\n")
        error = w.run("plan", "check", "PAY-1", ok=False)["error"]
        self.assertIn("named for an App in factory.toml (component-<APP>.mmd), not 'WEB'", error)
        self.assertIn("design/er-PAY.mmd needs its What changed list under '## er-PAY.mmd' in design/changes.md", error)
        self.assertIn("design/er-PAY.mmd is an ER diagram, so it must be a Mermaid erDiagram", error)
        (w.trail() / "design" / "component-WEB.mmd").rename(w.trail() / "design" / "component-PAY.mmd")
        w.write("design/er-PAY.mmd", "---\ntitle: PAY\n---\n%% the App's tables\nerDiagram\n  PAYMENT {\n    bigint id PK\n  }\n")
        w.write("design/changes.md", "## component-PAY.mmd\n\n- added the ledger\n\n## er-PAY.mmd\n\n- added PAYMENT\n")
        w.write("solution.md", "# Solution\n\n" + API_DIAGRAMS + "| component-PAY.mmd | component | x | AC-1 | |\n"
                "| er-PAY.mmd | ER | x | AC-1 | – |\n")
        w.run("plan", "check", "PAY-1")
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        self.assertEqual(json.loads((w.trail() / "state.json").read_text())["read_diagrams"],
                         {"PAY": {"component": None, "er": None, "mappings": {}}})

    def test_a_sequence_diagram_tied_to_an_api_method_must_name_one_in_the_spec(self):
        w = Workspace(self.tmp)
        self.analysed(w)
        w.write("design/sequence-create.mmd", "sequenceDiagram\n")
        w.write("design/activity-create.mmd", "flowchart TD\n")

        def check(api: str, activity_api: str = "") -> str:
            w.write("solution.md", "# Solution\n\n" + API_DIAGRAMS + f"| sequence-create.mmd | sequence | x | AC-1 | {api} |\n"
                    f"| activity-create.mmd | activity | x | AC-1 | {activity_api} |\n")
            result = w.run("plan", "check", "PAY-1", ok=False) if api != "ok" else None
            return result["error"] if result else ""
        self.assertIn("'pay-api' is not a repo with an api_spec", check("pay-api POST /payments"))
        with_spec(w)
        w.plan(paths=("src/**", "tests/**", "api/**"))
        self.assertIn("POST /refunds is not in pay-api's api/openapi.yaml", check("pay-api POST /refunds"))
        self.assertIn("is '<repo> <METHOD> <path>'", check("POST /payments"))
        self.assertIn("'FETCH' is not an HTTP method", check("pay-api FETCH /payments"))
        self.assertIn("only a sequence diagram is tied to an API method",
                      check("pay-api POST /payments", "pay-api POST /payments"))
        w.write("design/api/pay-api/openapi.yaml", SPEC_V1.replace("/payments", "/refunds"))
        w.write("solution.md", "# Solution\n\n" + API_DIAGRAMS + "| sequence-create.mmd | sequence | x | AC-1 | "
                "`pay-api post /refunds` |\n| activity-create.mmd | activity | x | AC-1 | |\n")
        w.run("plan", "check", "PAY-1")  # this Intent's copy of the spec counts


    def test_every_entity_of_an_er_diagram_has_its_attributes(self):
        w = Workspace(self.tmp)
        self.analysed(w)
        w.write("design/er-PAY.mmd", 'erDiagram\n  PAYMENT ||--o{ REFUND : "refunded by"\n  PAYMENT {\n'
                '    bigint id PK "the payment"\n  }\n  LEDGER {}\n')
        w.write("design/changes.md", "## er-PAY.mmd\n\n- drawn from the code: nothing changed\n")
        w.write("solution.md", "# Solution\n\n" + API_DIAGRAMS + "| er-PAY.mmd | ER | x | AC-1 | |\n")
        error = w.run("plan", "check", "PAY-1", ok=False)["error"]
        self.assertIn("design/er-PAY.mmd: the entities LEDGER, REFUND have no attributes", error)
        self.assertNotIn("PAYMENT", error)
        w.write("design/er-PAY.mmd", 'erDiagram\n  PAYMENT ||--o{ REFUND : "refunded by"\n  PAYMENT {\n'
                '    bigint id PK "the payment"\n  }\n  REFUND {\n    bigint payment_id FK "null: until paid"\n  }\n'
                '  LEDGER["Ledger entry"] { text entry }\n')
        w.run("plan", "check", "PAY-1")

    def mapped(self, w: Workspace, rows: str, er: str | None = ER_PAY, ok: bool = False) -> str:
        """Write a Field Mapping of pay-api POST /payments with these rows (and the App's ER diagram), and return
        what plan check refuses, or "" when it passes."""
        w.write("design/mapping-create.md", "| Field | Column | Rule | AC |\n|---|---|---|---|\n" + rows)
        diagrams = ""
        if er:
            w.write("design/er-PAY.mmd", er)
            w.write("design/changes.md", "## er-PAY.mmd\n\n- drawn from the code: nothing changed\n")
            diagrams = API_DIAGRAMS + "| er-PAY.mmd | ER | x | AC-1 | |\n\n"
        elif (w.trail() / "design" / "er-PAY.mmd").exists():
            (w.trail() / "design" / "er-PAY.mmd").unlink()
        w.write("solution.md", "# Solution\n\n" + diagrams + MAPPINGS + "| mapping-create.md | pay-api POST /payments | AC-1 |\n")
        return w.run("plan", "check", "PAY-1", ok=ok).get("error", "")

    def test_field_mappings_are_listed_and_each_names_one_method(self):
        w = Workspace(self.tmp)
        self.analysed(w)
        w.write("design/er-PAY.mmd", ER_PAY)
        w.write("design/changes.md", "## er-PAY.mmd\n\n- drawn from the code: nothing changed\n")
        w.write("design/mapping-create.md", MAPPING)
        w.write("design/mapping-list.md", MAPPING)

        def check(*rows: str, ok: bool = False) -> str:
            w.write("solution.md", "# Solution\n\n" + API_DIAGRAMS + "| er-PAY.mmd | ER | x | AC-1 | |\n\n" + MAPPINGS
                    + "".join(f"| {r} | AC-1 |\n" for r in rows))
            return w.run("plan", "check", "PAY-1", ok=ok).get("error", "")
        error = check("mapping-create.md | pay-api POST /payments", "mapping-refund.md | pay-api POST /refunds")
        self.assertIn("design/mapping-refund.md is listed under Field Mappings but missing from the trail", error)
        self.assertIn("design/mapping-list.md is not listed under '## Field Mappings' in solution.md", error)
        (w.trail() / "design" / "mapping-list.md").unlink()
        self.assertIn("design/mapping-create.md: the API column is '<repo> <METHOD> <path>'",
                      check("mapping-create.md | POST /payments"))
        self.assertIn("'pay-web' is not a repo in factory.toml", check("mapping-create.md | pay-web POST /payments"))
        w.write("design/mapping-list.md", MAPPING)
        self.assertIn("design/mapping-create.md and design/mapping-list.md map the same method",
                      check("mapping-create.md | pay-api POST /payments", "mapping-list.md | `pay-api post /payments`"))
        (w.trail() / "design" / "mapping-list.md").unlink()
        w.run("plan", "check", "PAY-1", ok=False)  # the duplicate row still names the missing file
        check("mapping-create.md | pay-api POST /payments", ok=True)  # pay-api has no api_spec: the method isn't checked
        with_spec(w)
        w.plan(paths=("src/**", "tests/**", "api/**"))
        self.assertIn("design/mapping-create.md: POST /refunds is not in pay-api's api/openapi.yaml",
                      check("mapping-create.md | pay-api POST /refunds"))
        check("mapping-create.md | pay-api POST /payments", ok=True)
        w.run("intent", "advance", "PAY-1", "solution-proposed")

    def test_a_field_mapping_names_columns_of_the_apps_er_diagram(self):
        w = Workspace(self.tmp)
        self.analysed(w)
        rows = ("| `request.body.amount` | `PAYMENT.amount` | | AC-1 |\n"
                "| `request.body.note` | `PAYMENT.note` | | AC-1 |\n"
                "| `request.body.ref` | `ORDER.ref, PAYMENT.id` | | |\n"
                "| `response.body.at` | `computed: time of the response` | | |\n"
                "| `response.body.rate` | external: FX service | | |\n"
                "| `body.x` | `PAYMENT.id` | | AC-9 |\n"
                "| `response.body.y` | | | |\n")
        error = self.mapped(w, rows, er=None)
        self.assertIn("design/mapping-create.md: PAY has no ER diagram to check its columns against", error)
        self.assertIn("design/mapping-create.md: field 'body.x' starts with 'request.' or 'response.'", error)
        self.assertIn("design/mapping-create.md: 'body.x' serves AC-9, which intent.md doesn't have", error)
        ledger = w.ws / ".software-factory" / "technical-record" / "PAY.json"
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text(json.dumps({"app": "PAY", "current": {"er": {"intent": "PAY-0", "text": ER_PAY}},
                                      "pages": {"confluence": {}, "local": {}}}))
        error = self.mapped(w, rows, er=None)  # the App's current ER diagram, from its Technical Record
        self.assertNotIn("no ER diagram", error)
        self.assertIn("'request.body.note': PAYMENT.note is not an attribute of PAYMENT in PAY's ER diagram", error)
        self.assertIn("'request.body.ref': ORDER is not an entity of PAY's ER diagram", error)
        self.assertIn("'response.body.y' names no column: write table.column, 'computed: <how>' or "
                      "'external: <system>'", error)
        self.assertNotIn("'response.body.at'", error)
        self.assertNotIn("'response.body.rate'", error)
        self.assertNotIn("'request.body.amount'", error)
        error = self.mapped(w, rows, er=ER_PAY.replace('numeric amount "in THB"', 'numeric amount\n    text note'))
        self.assertNotIn("request.body.note", error)  # this Intent's ER diagram comes first
        self.mapped(w, "| `request.body.amount` | `payment.AMOUNT` | | AC-1 |\n", er=None, ok=True)


class GateTests(TempCase):
    def test_gate_passes_and_records(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.change("src/app.py", "def run():\n    return 2\n")
        result = w.run("gate", "run", "PAY-1")
        self.assertTrue(result["passed"], result["checks"])
        self.assertEqual(result["state"], "gate-passed")
        self.assertTrue((w.trail() / "gates" / "round-01.json").exists())

    def test_scope_secrets_dependencies(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.change("docs/notes.md", "outside\n")
        w.change("src/conf.py", 'password = "hunter2hunter2"\n')
        w.change("go.mod", "module pay\nrequire x v1\n")
        result = w.run("gate", "run", "PAY-1")
        checks = result["checks"]
        self.assertFalse(checks["scope"]["passed"])
        self.assertFalse(checks["secrets"]["passed"])
        self.assertNotIn("hunter2", json.dumps(result))  # never logs the secret
        self.assertFalse(checks["dependencies"]["passed"])
        self.assertTrue(checks["repo-gates"]["passed"])
        self.assertEqual(result["state"], "building")
        findings = w.run("finding", "list", "PAY-1")["findings"]
        self.assertTrue(all(f["source"] == "gate" and f["severity"] == "blocking" for f in findings))

    def test_uncommitted_and_untracked_changes_are_checked(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.change("other/new.txt", "x\n", commit=False)
        self.assertFalse(w.run("gate", "run", "PAY-1")["checks"]["scope"]["passed"])

    def test_approved_dependency_change_passes(self):
        w = Workspace(self.tmp)
        w.to_building(paths=("src/**", "go.mod"),
                      dependency_changes=[{"repo": "pay-api", "file": "go.mod", "reason": "retry lib"}])
        w.change("go.mod", "module pay\nrequire x v1\n")
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])

    def test_repair_cap_escalates_and_dev_resumes(self):
        w = Workspace(self.tmp, test_cmd=FAIL)
        w.to_building()
        w.change("src/app.py", "x = 1\n")
        states = [w.run("gate", "run", "PAY-1")["state"] for _ in range(3)]
        self.assertEqual(states, ["building", "building", "escalated"])
        w.run("gate", "run", "PAY-1", ok=False)
        state = w.run("intent", "advance", "PAY-1", "building", "--by", "dev", "--note", "fixed the flaky test")
        self.assertEqual(state["repair_rounds"], 0)

    def test_open_code_review_finding_blocks(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.change("src/app.py", "x = 1\n")
        f = w.run("finding", "add", "PAY-1", "--severity", "blocking", "--source", "code-review", "--text", "no test for retry")
        w.run("finding", "add", "PAY-1", "--severity", "advisory", "--source", "code-review", "--text", "naming")
        self.assertFalse(w.run("gate", "run", "PAY-1")["checks"]["findings"]["passed"])
        w.run("finding", "resolve", "PAY-1", f["id"])
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])

    def test_widening_the_approved_plan_fails_scope(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.change("docs/notes.md", "x\n")
        w.plan(paths=("src/**", "docs/**"))  # the AI widens its own scope after approval
        result = w.run("gate", "run", "PAY-1")
        self.assertFalse(result["checks"]["scope"]["passed"])
        self.assertIn("changed since the DEV approved", json.dumps(result["checks"]["scope"]))

    def test_missing_command_fails_gate(self):
        w = Workspace(self.tmp, test_cmd=["definitely-not-a-command-xyz"])
        w.to_building()
        w.change("src/app.py", "x = 1\n")
        result = w.run("gate", "run", "PAY-1")
        self.assertFalse(result["checks"]["repo-gates"]["passed"])


class AcceptAndPublishTests(TempCase):
    def _to_in_review(self, w: Workspace) -> None:
        w.to_building()
        w.change("src/app.py", "def run():\n    return 2\n")
        w.run("gate", "run", "PAY-1")
        w.write("review.md", "# Review Pack\n")
        w.run("intent", "advance", "PAY-1", "in-review")

    def test_reject_then_accept_open_merge_publish_locally(self):
        w = Workspace(self.tmp)
        self._to_in_review(w)
        w.run("verdict", "PAY-1", "reject", ok=False)  # needs a reason
        state = w.run("verdict", "PAY-1", "reject", "--reason", "retry fires twice on timeout")
        self.assertEqual(state["state"], "building")
        self.assertFalse(w.run("gate", "run", "PAY-1")["passed"])  # output-review Finding is open
        fid = [f for f in w.run("finding", "list", "PAY-1")["findings"] if f["source"] == "output-review"][0]["id"]
        w.run("finding", "resolve", "PAY-1", fid)
        w.run("gate", "run", "PAY-1")
        w.run("intent", "advance", "PAY-1", "in-review")
        w.run("pr", "open", "PAY-1", ok=False)  # no accept yet
        w.run("verdict", "PAY-1", "accept")
        self.assertEqual(w.run("status", "PAY-1")["waiting_on"], "pr open (accepted)")
        prs = w.run("pr", "open", "PAY-1")["prs"]
        self.assertEqual(list(prs), ["pay-api"])
        self.assertFalse(w.run("pr", "status", "PAY-1")["merged"])
        api = w.ws / "pay-api"
        git(api, "switch", "--quiet", "main")
        git(api, "merge", "--quiet", "--no-ff", "-m", "merge", "feature/PAY-1-retry-payment")
        self.assertEqual(w.run("pr", "status", "PAY-1")["state"], "merged")
        self.assertEqual(w.run("status", "PAY-1")["rejections"], 1)
        w.run("publish", "plan", "PAY-1", ok=False)  # delivery.md missing
        w.write("delivery.md", "# Delivery Record PAY-1\n")
        w.write("design/api/pay-api/openapi.yaml", "openapi: 3.0.0\n")
        w.write("design/sequence-retry.mmd", "sequenceDiagram\n  A->>B: retry\n")
        w.write("design/decisions.md", "Retry once with backoff.\n")
        result = w.run("publish", "local", "PAY-1")
        self.assertEqual(result["state"], "published")
        record = w.ws / "published" / "PAY"
        intent = (record / "intents" / "PAY-1.md").read_text()
        for part in ("# PAY-1 · Retry payment", "sequenceDiagram", "Retry once", "merged into main"):
            self.assertIn(part, intent)
        architecture = (record / "architecture.md").read_text()
        self.assertIn("Retry once", architecture)
        self.assertIn("| [PAY-1](intents/PAY-1.md) | Retry payment |", architecture)
        self.assertIn("people write its overview here", (record / "index.md").read_text())
        self.assertTrue((w.ws / "stories" / "PAY-1.delivery.md").exists())

    def test_jira_targets_are_marked_by_the_agent(self):
        w = Workspace(self.tmp)
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment")
        state_file = w.trail() / "state.json"
        state = json.loads(state_file.read_text())
        state.update(state="merged", repos={"pay-api": {"branch": "b", "base_branch": "main", "base_sha": "x"}})
        state_file.write_text(json.dumps(state))
        w.write("delivery.md", "record")
        targets = w.run("publish", "plan", "PAY-1")["targets"]
        self.assertEqual(sorted(targets), ["jira:PAY-1", "local:PAY"])
        w.run("publish", "mark", "PAY-1", "jira:PAY-1", "failed", "--detail", "MCP timeout")
        self.assertEqual(w.run("publish", "local", "PAY-1")["state"], "merged")
        self.assertEqual(w.run("publish", "mark", "PAY-1", "jira:PAY-1", "ok")["state"], "published")


SPEC_V1 = "openapi: 3.0.0\npaths:\n  /payments:\n    post:\n      summary: create\n"
SPEC_V2 = (SPEC_V1 + "    get:\n      summary: list\n  '/payments/{id}':\n    get:\n      summary: one\n"
           "components:\n  schemas: {}\n")
API_DIAGRAMS = "## Diagrams\n\n| File | Type | Required because | Covers | API |\n|---|---|---|---|---|\n"


def with_spec(w: Workspace, text: str = SPEC_V1) -> None:
    """Give pay-api an api_spec, with its api-spec gate, and merge a first version of the spec."""
    cfg = w.ws / ".software-factory" / "factory.toml"
    toml = "\n".join(line.strip() for line in cfg.read_text().splitlines()) + "\n"  # TOML doesn't mind
    assert '[repos.pay-api]\napp = "PAY"\nmode = "write"\ngates = [\n' in toml
    cfg.write_text(toml.replace(
        '[repos.pay-api]\napp = "PAY"\nmode = "write"\ngates = [\n',
        f'[repos.pay-api]\napp = "PAY"\nmode = "write"\napi_spec = "api/openapi.yaml"\ngates = [\n'
        f'  {{ kind = "api-spec", run = {toml_list(PASS)} }},\n'))
    merge_spec(w, text)


def merge_spec(w: Workspace, text: str) -> str:
    """Change the spec on pay-api's main and push it, as a merged PR would; return the commit before."""
    api = w.ws / "pay-api"
    before = git(api, "rev-parse", "HEAD").strip()
    w.change("api/openapi.yaml", text)
    git(api, "push", "--quiet", "origin", "HEAD:main")
    return before


class TechnicalRecordTests(TempCase):
    """The Technical Record (ADR-0009): a tree of generated pages per App, from its ledger and the merged spec."""

    def with_spec(self, w: Workspace, text: str = SPEC_V1) -> None:
        with_spec(w, text)

    def merge_spec(self, w: Workspace, text: str) -> str:
        return merge_spec(w, text)

    def deliver(self, w: Workspace, iid: str, design: dict[str, str] | None = None, solution: str = "solution",
                base_sha: str = "", read: dict | None = None, repos: tuple[str, ...] = ("pay-api",)) -> None:
        """An Intent that ran the whole loop to merge, with these Design Artifacts."""
        w.run("intent", "new", iid, "--kind", "story", "--title", f"Change {iid}", "--source", str(w.source))
        sha = base_sha or git(w.ws / "pay-api", "rev-parse", "HEAD").strip()
        state_file = w.trail(iid) / "state.json"
        state = json.loads(state_file.read_text())
        state.update(state="merged", repos={r: {"branch": f"feature/{iid}", "base_branch": "main", "base_sha": sha,
                                                "pr": f"feature/{iid} merged into main"} for r in repos})
        if read is not None:
            state["read_diagrams"] = read
        state_file.write_text(json.dumps(state))
        w.write("intent.md", f"# {iid}\n\n## Goal\n\nThe goal of {iid}.\n", iid)
        w.write("delivery.md", f"# Delivery Record {iid}\n", iid)
        w.write("solution.md", solution, iid)
        for name, text in (design or {}).items():
            w.write(f"design/{name}", text, iid)
        git(w.ws, "add", "-A", ".software-factory/intents")
        git(w.ws, "commit", "--quiet", "-m", f"{iid}: delivered")

    def publish(self, w: Workspace, iid: str, ok: bool = True) -> dict:
        """Publish on the Intent's branch, rebased on main first when it is behind, then merge the branch into
        main, as its workspace pull request would (ADR-0012)."""
        w.run("intent", "checkout", iid)
        if subprocess.run(["git", "-C", str(w.ws), "merge-base", "--is-ancestor", "main", "HEAD"]).returncode:
            git(w.ws, "rebase", "--quiet", "main")
        result = w.run("publish", "local", iid, ok=ok)
        if ok and result["state"] == "published":
            w.merge()
        return result

    def page(self, w: Workspace, rel: str) -> str:
        return (w.ws / "published" / "PAY" / rel).read_text()

    def test_current_diagrams_are_replaced_and_flows_stay_on_the_intent_page(self):
        w = Workspace(self.tmp)
        self.deliver(w, "PAY-1", {"sequence-retry.mmd": "sequenceDiagram\n  A->>B: v1\n",
                                  "state-payment.mmd": "stateDiagram-v2\n  new --> paid\n",
                                  "component-PAY.mmd": "flowchart LR\n  api --> bank\n",
                                  "er-PAY.mmd": "erDiagram\n  PAYMENT {}\n",
                                  "changes.md": "## component-PAY.mmd\n\n- added the bank\n\n## er-PAY.mmd\n\n- added PAYMENT\n",
                                  "decisions.md": "# Decisions\n\n## D-1 Compute, don't store\n\nWhy.\n"})
        self.publish(w, "PAY-1")
        (w.ws / "published" / "PAY" / "index.md").write_text("# PAY\n\nOur own overview.\n")
        self.deliver(w, "PAY-2", {"sequence-refund.mmd": "sequenceDiagram\n  A->>B: refund\n",
                                  "activity-refund.mmd": "flowchart TD\n  a --> b\n",
                                  "state-payment.mmd": "stateDiagram-v2\n  paid --> refunded\n",
                                  "component-PAY.mmd": "flowchart LR\n  api --> ledger\n"})
        self.publish(w, "PAY-2")
        architecture = self.page(w, "architecture.md")
        self.assertTrue(architecture.startswith("# PAY · Architecture\n\n> [!INFO] Generated by the Software Factory"))
        self.assertIn("paid --> refunded", architecture)
        self.assertNotIn("new --> paid", architecture)  # the current state diagram of Payment
        self.assertIn("api --> ledger", architecture)
        self.assertNotIn("api --> bank", architecture)  # one current component diagram per App
        self.assertIn("Last changed by [PAY-2 · Change PAY-2](intents/PAY-2.md)", architecture)
        self.assertNotIn("sequenceDiagram", architecture)  # flows stay on their Intent's page
        self.assertIn("#### D-1 Compute, don't store", architecture)
        self.assertNotIn("# Decisions", architecture)
        self.assertIn("PAYMENT {}", self.page(w, "er-diagram.md"))  # PAY-2 didn't change the ER diagram
        self.assertEqual(self.page(w, "index.md"), "# PAY\n\nOur own overview.\n")  # the root belongs to people
        first = self.page(w, "intents/PAY-1.md")
        for part in ("The goal of PAY-1.", "A->>B: v1", "### What changed", "- added the bank", "### D-1 Compute"):
            self.assertIn(part, first)
        self.assertIn("A->>B: refund", self.page(w, "intents/PAY-2.md"))
        listing = self.page(w, "intents/index.md")
        self.assertLess(listing.index("PAY-1 · Change PAY-1"), listing.index("PAY-2 · Change PAY-2"))

    def test_api_pages_follow_the_merged_spec(self):
        w = Workspace(self.tmp)
        self.with_spec(w)
        before = self.merge_spec(w, SPEC_V2)
        self.deliver(w, "PAY-1", {"api/pay-api/openapi.yaml": SPEC_V2,
                                  "sequence-create.mmd": "sequenceDiagram\n  A->>B: create\n"},
                     solution="# Solution\n\n" + API_DIAGRAMS + "| design/sequence-create.mmd | sequence | x | AC-1 | "
                     "pay-api POST /payments |\n", base_sha=before)
        self.publish(w, "PAY-1")
        service = self.page(w, "apis/pay-api/index.md")
        self.assertIn("- [/payments](payments.md) · POST, GET", service)
        self.assertIn("- [/payments/{id}](payments-id.md) · GET", service)
        self.assertIn("schemas: {}", service)  # the whole spec file
        payments = self.page(w, "apis/pay-api/payments.md")
        self.assertTrue(payments.startswith("# PAY · pay-api /payments\n"))
        self.assertLess(payments.index("## POST"), payments.index("A->>B: create"))
        self.assertLess(payments.index("A->>B: create"), payments.index("## GET"))
        self.assertIn("summary: list\n```\n\n### Sequence diagram\n\nNo sequence diagram yet.", payments)
        self.assertIn("[pay-api](index.md)", payments)
        intent = self.page(w, "intents/PAY-1.md")
        self.assertIn("### GET /payments (pay-api, added)", intent)
        self.assertIn("### GET /payments/{id} (pay-api, added)", intent)
        self.assertNotIn("POST /payments (pay-api, ", intent)  # unchanged by this Intent
        self.assertIn("Current: [pay-api /payments](../apis/pay-api/payments.md)", intent)
        self.assertIn("### POST /payments (pay-api)", intent)  # its sequence diagram, tied to the method
        self.merge_spec(w, SPEC_V1)  # PAY-2 removes /payments/{id} and GET /payments
        self.deliver(w, "PAY-2")
        self.publish(w, "PAY-2")
        gone = self.page(w, "apis/pay-api/payments-id.md")
        self.assertTrue(gone.startswith("# [DELETED] PAY · pay-api /payments/{id}\n"))
        self.assertIn("was removed from the spec of [pay-api](index.md) by [PAY-2 · Change PAY-2]", gone)
        self.assertIn("## Removed paths", self.page(w, "apis/pay-api/index.md"))
        self.assertNotIn("## GET", self.page(w, "apis/pay-api/payments.md"))
        self.merge_spec(w, SPEC_V2)  # PAY-3 brings it back: the same page, no longer deleted
        self.deliver(w, "PAY-3")
        self.publish(w, "PAY-3")
        self.assertTrue(self.page(w, "apis/pay-api/payments-id.md").startswith("# PAY · pay-api /payments/{id}\n"))
        self.assertNotIn("## Removed paths", self.page(w, "apis/pay-api/index.md"))

    def test_confluence_pages_are_written_one_at_a_time(self):
        w = Workspace(self.tmp, knowledge='[sources]\natlassian_site = "example.atlassian.net"\n\n[publish]\n'
                      'target = "confluence"\nmermaid_extension = "app-1/env-1/static/mermaid-diagram"')
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('prefix = "pay-"', 'prefix = "pay-"\nconfluence_root = "100"'))
        self.with_spec(w)
        self.deliver(w, "PAY-1", {"component-PAY.mmd": "flowchart LR\n  api --> bank\n",
                                  "changes.md": "## component-PAY.mmd\n\n- added the bank\n"})
        planned = w.run("publish", "plan", "PAY-1")
        self.assertEqual([p["key"] for p in planned["pages"]["PAY"]],
                         ["architecture", "er", "apis", "api:pay-api", "api:pay-api:/payments", "intents", "intent:PAY-1"])
        self.assertIn("not written yet", w.run("publish", "mark", "PAY-1", "confluence:PAY", "ok", ok=False)["error"])
        ids, order = {}, []
        while True:
            step = w.run("publish", "next", "PAY-1", "PAY")
            if step["done"]:
                break
            order.append(step["key"])
            self.assertEqual(step["page_id"], ids.get(step["key"]))  # a page written again is updated in place
            parent = {"architecture": "100", "er": "100", "apis": "100", "intents": "100",
                      "api:pay-api": ids.get("apis"), "api:pay-api:/payments": ids.get("api:pay-api"),
                      "intent:PAY-1": ids.get("intents")}[step["key"]]
            self.assertEqual(step["parent_id"], parent)
            intent_link = f'href="https://example.atlassian.net/wiki/pages/viewpage.action?pageId={ids.get("intent:PAY-1")}"'
            if step["key"] == "architecture" and "intent:PAY-1" not in ids:
                self.assertIn('data-extension-key="app-1/env-1/static/mermaid-diagram"', step["html"])
                self.assertIn("&quot;index&quot;:0", step["html"])
                self.assertIn('<code class="language-mermaid">flowchart LR', step["html"])
                self.assertIn('<div data-type="panel-info">', step["html"])
                self.assertNotIn("<a href", step["html"])  # the Intent's page has no page ID yet
            elif step["key"] in ids:  # written again, now that every page it links to exists
                self.assertNotIn("pageId=None", step["html"])
                if step["key"] in ("architecture", "intents"):
                    self.assertIn(intent_link, step["html"])
            ids.setdefault(step["key"], str(200 + len(ids)))
            w.run("publish", "page", "PAY-1", "PAY", step["key"], "--page-id", ids[step["key"]])
        self.assertEqual(order, ["architecture", "er", "apis", "api:pay-api", "api:pay-api:/payments", "intents",
                                 "intent:PAY-1", "architecture", "apis", "api:pay-api", "intents"])
        self.assertIn("already the page of", w.run("publish", "page", "PAY-1", "PAY", "er", "--page-id",
                                                    ids["architecture"], ok=False)["error"])
        w.run("publish", "mark", "PAY-1", "confluence:PAY", "ok")
        self.assertEqual(self.publish(w, "PAY-1")["state"], "published")  # the delivery record
        self.deliver(w, "PAY-2", {"decisions.md": "# Decisions\n\nKeep it simple.\n"})
        actions = {p["key"]: p["action"] for p in w.run("publish", "plan", "PAY-2")["pages"]["PAY"]}
        self.assertEqual(actions["architecture"], "write")
        self.assertEqual(actions["er"], "unchanged")
        self.assertEqual(actions["api:pay-api:/payments"], "unchanged")
        step = w.run("publish", "next", "PAY-2", "PAY")
        self.assertEqual((step["key"], step["page_id"]), ("architecture", ids["architecture"]))
        self.assertIn(f'href="https://example.atlassian.net/wiki/pages/viewpage.action?pageId={ids["intent:PAY-1"]}"',
                      step["html"])

    def test_another_intents_change_to_a_whole_app_diagram_is_merged_first(self):
        w = Workspace(self.tmp)
        unread = {"PAY": {"component": None, "er": None}}
        self.deliver(w, "PAY-1", {"component-PAY.mmd": "flowchart LR\n  api --> bank\n"}, read=unread)
        self.deliver(w, "PAY-2", {"component-PAY.mmd": "flowchart LR\n  api --> ledger\n"}, read=unread)
        self.publish(w, "PAY-1")
        error = self.publish(w, "PAY-2", ok=False)["error"]
        self.assertIn("PAY component diagram: PAY-1 published a change to it", error)
        self.assertIn("reconciled/component-PAY.mmd", w.run("publish", "reconcile", "PAY-2", "PAY", "component",
                                                            "--by", "dev", ok=False)["error"])
        w.write("reconciled/component-PAY.mmd", "flowchart LR\n  api --> bank\n  api --> ledger\n", "PAY-2")
        w.run("publish", "reconcile", "PAY-2", "PAY", "component", ok=False)  # the DEV approves it
        w.run("publish", "reconcile", "PAY-2", "PAY", "component", "--by", "dev")
        self.assertEqual(self.publish(w, "PAY-2")["state"], "published")
        architecture = self.page(w, "architecture.md")
        self.assertIn("api --> bank\n  api --> ledger", architecture)
        self.assertIn("Merged at Publish with the change PAY-1 made", architecture)
        self.assertIn("As this Intent's design left it", self.page(w, "intents/PAY-2.md"))
        current = json.loads((w.ws / ".software-factory" / "technical-record" / "PAY.json").read_text())["current"]
        self.deliver(w, "PAY-3", {"component-PAY.mmd": "flowchart LR\n  api --> audit\n"},
                     read={"PAY": {"component": current["component"]["digest"], "er": None}})
        self.publish(w, "PAY-3")  # designed from the current diagram: nothing to merge

    def test_publish_waits_for_a_branch_behind_the_base_branch(self):
        w = Workspace(self.tmp)
        bare = self.tmp / "workspace.git"
        git(self.tmp, "init", "--quiet", "--bare", str(bare))
        git(w.ws, "remote", "add", "origin", str(bare))
        git(w.ws, "push", "--quiet", "-u", "origin", "HEAD")
        self.deliver(w, "PAY-1")
        other = self.tmp / "other"
        git(self.tmp, "clone", "--quiet", str(bare), str(other))
        git(other, "config", "user.email", "b@example.com")
        git(other, "config", "user.name", "Dev B")
        (other / "notes.md").write_text("B's Intent, merged\n")
        git(other, "add", "-A")
        git(other, "commit", "--quiet", "-m", "B")
        git(other, "push", "--quiet")
        error = w.run("publish", "local", "PAY-1", ok=False)["error"]
        self.assertIn("doesn't contain origin/main. Rebase it first", error)
        git(w.ws, "rebase", "--quiet", "origin/main")
        self.assertEqual(w.run("publish", "local", "PAY-1")["state"], "published")

    def test_the_ledger_starts_from_the_intents_published_before_it(self):
        w = Workspace(self.tmp)
        self.deliver(w, "PAY-1", {"decisions.md": "# Decisions\n\nRetry once.\n"})
        self.publish(w, "PAY-1")
        (w.ws / ".software-factory" / "technical-record" / "PAY.json").unlink()  # as in a workspace from before v2.1
        self.deliver(w, "PAY-2", {"decisions.md": "# Decisions\n\nRefund in full.\n"})
        self.publish(w, "PAY-2")
        architecture = self.page(w, "architecture.md")
        self.assertIn("Retry once.", architecture)
        self.assertIn("| [PAY-1](intents/PAY-1.md) | Change PAY-1 |", architecture)
        self.assertIn("Refund in full.", architecture)

    def test_an_intent_that_spans_apps_has_a_page_in_each(self):
        w = Workspace(self.tmp)
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('[repos.pay-deploy]\napp = "PAY"', '[repos.pay-deploy]\napp = "OPS"')
                       .replace('[[apps]]\nname = "PAY"', '[[apps]]\nname = "OPS"\nprefix = "ops-"\n\n[[apps]]\nname = "PAY"'))
        self.deliver(w, "PAY-1", repos=("pay-api", "pay-deploy"))
        self.publish(w, "PAY-1")
        pay = self.page(w, "intents/PAY-1.md")
        self.assertTrue(pay.startswith("# PAY-1 · Change PAY-1 · PAY\n"))
        self.assertIn("- Apps: [OPS](../../OPS/intents/PAY-1.md), PAY", pay)
        ops = (w.ws / "published" / "OPS" / "intents" / "PAY-1.md").read_text()
        self.assertIn("- Apps: OPS, [PAY](../../PAY/intents/PAY-1.md)", ops)
        self.assertIn("also OPS", self.page(w, "intents/index.md"))

    def test_a_field_mapping_is_the_current_one_of_its_method(self):
        w = Workspace(self.tmp)
        self.with_spec(w, SPEC_V2)
        listed = "# Solution\n\n" + MAPPINGS + "| mapping-create.md | pay-api POST /payments | AC-1 |\n"
        self.deliver(w, "PAY-1", {"mapping-create.md": MAPPING}, solution=listed)
        self.publish(w, "PAY-1")
        payments = self.page(w, "apis/pay-api/payments.md")
        self.assertIn("### Field mapping\n\n| Field | Column | Rule |\n|---|---|---|\n"
                      "| `request.body.amount` | `PAYMENT.amount` | more than 0 |\n| `response.body.id` | `PAYMENT.id` | |\n",
                      payments)
        self.assertNotIn("AC-1", payments)  # acceptance criteria belong to the Intent, not to the method
        self.assertIn("Last changed by [PAY-1 · Change PAY-1](../../intents/PAY-1.md)", payments)
        self.assertLess(payments.index("### Field mapping"), payments.index("## GET"))
        self.assertIn("### Field mapping\n\nNo field mapping yet.", payments[payments.index("## GET"):])
        intent = self.page(w, "intents/PAY-1.md")
        self.assertIn("## Field mappings\n\n### POST /payments (pay-api)\n\n| Field | Column | Rule | AC |", intent)
        self.assertIn("Current: [pay-api /payments](../apis/pay-api/payments.md)", intent)
        self.deliver(w, "PAY-2", {"mapping-create.md": MAPPING.replace("more than 0", "at least 1")}, solution=listed)
        self.publish(w, "PAY-2")
        payments = self.page(w, "apis/pay-api/payments.md")
        self.assertIn("at least 1", payments)
        self.assertNotIn("more than 0", payments)
        self.assertIn("Last changed by [PAY-2 · Change PAY-2]", payments)
        self.merge_spec(w, "openapi: 3.0.0\npaths:\n  /orders:\n    get:\n      summary: list\n")
        self.deliver(w, "PAY-3")
        self.publish(w, "PAY-3")
        gone = self.page(w, "apis/pay-api/payments.md")
        self.assertTrue(gone.startswith("# [DELETED] PAY · pay-api /payments\n"))
        self.assertIn("## Last field mappings\n\n### POST\n\n| Field | Column | Rule |", gone)
        self.assertIn("at least 1", gone)

    def test_a_field_mapping_of_a_repo_without_a_spec_stays_on_the_intent_page(self):
        w = Workspace(self.tmp)
        self.deliver(w, "PAY-1", {"mapping-create.md": MAPPING},
                     solution="# Solution\n\n" + MAPPINGS + "| mapping-create.md | pay-api POST /payments | AC-1 |\n")
        self.publish(w, "PAY-1")
        intent = self.page(w, "intents/PAY-1.md")
        self.assertIn("### POST /payments (pay-api)\n\n| Field | Column | Rule | AC |", intent)
        self.assertNotIn("Current:", intent)
        current = json.loads((w.ws / ".software-factory" / "technical-record" / "PAY.json").read_text())["current"]
        self.assertEqual(current["mappings"]["pay-api POST /payments"]["intent"], "PAY-1")

    def test_another_intents_change_to_a_field_mapping_is_merged_first(self):
        w = Workspace(self.tmp)
        self.with_spec(w)
        unread = {"PAY": {"component": None, "er": None, "mappings": {}}}
        listed = "# Solution\n\n" + MAPPINGS + "| mapping-create.md | pay-api POST /payments | AC-1 |\n"
        extra = "| `request.body.note` | `PAYMENT.note` | | AC-1 |\n"
        self.deliver(w, "PAY-1", {"mapping-create.md": MAPPING}, solution=listed, read=unread)
        self.deliver(w, "PAY-2", {"mapping-create.md": MAPPING + extra}, solution=listed, read=unread)
        self.publish(w, "PAY-1")
        error = self.publish(w, "PAY-2", ok=False)["error"]
        self.assertIn("PAY Field Mapping of pay-api POST /payments: PAY-1 published a change to it", error)
        self.assertIn("factoryctl publish reconcile PAY-2 PAY mapping-create --by dev", error)
        self.assertIn("reconciled/mapping-create.md", w.run("publish", "reconcile", "PAY-2", "PAY", "mapping-create",
                                                            "--by", "dev", ok=False)["error"])
        self.assertIn("no Field Mapping mapping-other.md", w.run("publish", "reconcile", "PAY-2", "PAY", "mapping-other",
                                                                "--by", "dev", ok=False)["error"])
        w.write("reconciled/mapping-create.md", MAPPING.replace("more than 0", "at least 1") + extra, "PAY-2")
        w.run("publish", "reconcile", "PAY-2", "PAY", "mapping-create", "--by", "dev")
        self.assertEqual(self.publish(w, "PAY-2")["state"], "published")
        payments = self.page(w, "apis/pay-api/payments.md")
        self.assertIn("at least 1", payments)
        self.assertIn("Merged at Publish with the change PAY-1 made", payments)
        self.assertIn("As this Intent's design left it", self.page(w, "intents/PAY-2.md"))
        current = json.loads((w.ws / ".software-factory" / "technical-record" / "PAY.json").read_text())["current"]
        read = {"PAY": {"component": None, "er": None,
                        "mappings": {"pay-api POST /payments": current["mappings"]["pay-api POST /payments"]["digest"]}}}
        self.deliver(w, "PAY-3", {"mapping-create.md": MAPPING}, solution=listed, read=read)
        self.publish(w, "PAY-3")  # designed from the current mapping: nothing to merge
        self.deliver(w, "PAY-4", {"mapping-create.md": MAPPING + extra}, solution=listed,
                     read={"PAY": {"component": None, "er": None}})
        self.publish(w, "PAY-4")  # designed before the factory recorded the mappings it read


class CommittedTrailTests(TempCase):
    def log(self, w: Workspace, *paths: str) -> list[str]:
        return git(w.ws, "log", "--format=%s", "--", *paths).splitlines()

    def test_each_transition_commits_only_that_intent(self):
        w = Workspace(self.tmp)
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", "--source", str(w.source))
        w.write("source.md", "story")
        w.write("intent.md", intent_md())
        w.write("readiness.md", READY)
        (w.ws / "notes.md").write_text("the DEV's own work\n")
        git(w.ws, "add", "notes.md")
        w.run("intent", "advance", "PAY-1", "verified")
        self.assertEqual(self.log(w, ".software-factory/intents/PAY-1")[:2], ["PAY-1: gathered → verified", "PAY-1: created (gathered)"])
        files = git(w.ws, "show", "--name-only", "--format=", "HEAD").split()
        self.assertEqual(sorted(files), sorted(f".software-factory/intents/PAY-1/{n}" for n in
                                               ("intent.md", "readiness.md", "source.md", "state.json")))
        self.assertIn("A  notes.md", git(w.ws, "status", "--porcelain"))  # still staged, not committed
        self.assertEqual(git(w.ws, "status", "--porcelain", "--", ".software-factory"), "")

    def test_a_secret_in_the_trail_blocks_the_commit_but_not_the_transition(self):
        w = Workspace(self.tmp)
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", "--source", str(w.source))
        w.write("source.md", "story\n-----BEGIN RSA PRIVATE KEY-----\nabc\n")  # pasted into the Jira issue
        w.write("intent.md", intent_md())
        w.write("readiness.md", READY)
        result = w.run("intent", "advance", "PAY-1", "verified")
        self.assertEqual(result["state"], "verified")
        warning = " ".join(result["warnings"])
        self.assertIn(".software-factory/intents/PAY-1/source.md matches secret pattern #1", warning)
        self.assertNotIn("BEGIN RSA", warning)
        self.assertEqual(self.log(w, ".software-factory/intents/PAY-1"), ["PAY-1: created (gathered)"])
        w.write("source.md", "story\n[key removed]\n")
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", "impact")
        w.run("intent", "advance", "PAY-1", "analysed")
        self.assertEqual(self.log(w, ".software-factory/intents/PAY-1")[:2], ["PAY-1: verified → analysed",
                                                                            "PAY-1: complexity simple"])

    def test_gate_output_is_scrubbed_before_it_is_recorded(self):
        leak = [PY, "-c", "import sys; print('connecting with token = \\'s3cr3t-value-123\\''); sys.exit(3)"]
        w = Workspace(self.tmp, test_cmd=leak)
        w.to_building()
        w.change("src/app.py", "x = 2\n")
        w.run("gate", "run", "PAY-1")
        output = json.loads((w.trail() / "gates" / "round-01.json").read_text())["commands"][0]["output"]
        self.assertEqual(output, "connecting with [redacted: pattern 6]\n")
        w.run("gate", "run", "PAY-1")
        w.run("gate", "run", "PAY-1")  # the third failed round escalates, which commits the trail
        self.assertEqual(self.log(w, ".software-factory/intents/PAY-1")[0], "PAY-1: building → escalated")

    def test_init_stops_ignoring_trails_in_an_older_workspace(self):
        w = Workspace(self.tmp)
        old = ("node_modules/\n\n# Software Factory: Intent Trails and KB caches are "
               "local working state\n.software-factory/intents/\n.software-factory/cache/\n")
        (w.ws / ".gitignore").write_text(old)
        self.assertEqual(by_id(w.run("preflight", ok=False))["gitignore"]["status"], "fail")
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", "--source", str(w.source))
        self.assertIn("is gitignored by an older factory block", " ".join(
            w.run("intent", "new", "PAY-2", "--kind", "story", "--title", "x", "--source", str(w.source))["warnings"]))
        self.assertEqual(w.run("workspace", "init")["created"], [".gitignore (Intent Trails are now committed)",
                                                                 ".gitignore (factory block)"])
        text = (w.ws / ".gitignore").read_text()
        self.assertNotIn(".software-factory/intents/", text.splitlines())  # only the attachments under it stay ignored
        self.assertIn("node_modules/", text)
        self.assertIn(".software-factory/cache/", text)
        self.assertEqual(by_id(w.run("preflight"))["gitignore"]["status"], "ok")

    def test_status_reminds_the_dev_to_push_trail_commits(self):
        w = Workspace(self.tmp)
        remote = self.tmp / "remotes" / "pay-workspace.git"
        subprocess.run(["git", "clone", "--quiet", "--bare", str(w.ws), str(remote)], check=True, capture_output=True)
        git(w.ws, "remote", "add", "origin", str(remote))
        git(w.ws, "fetch", "--quiet", "origin")
        git(w.ws, "branch", "--quiet", "--set-upstream-to", "origin/main")
        self.assertEqual(w.run("status")["trail_unpushed"], 0)
        w.to_verified()
        result = w.run("status")
        self.assertIn("the Intent Branch feature/PAY-1-retry-payment is not on origin", result["message"])
        git(w.ws, "push", "--quiet", "-u", "origin", "feature/PAY-1-retry-payment")
        self.assertNotIn("not on origin", w.run("status")["message"])
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        result = w.run("status")
        self.assertEqual(result["trail_unpushed"], 1)
        self.assertIn("1 Intent Trail commit is not pushed", result["message"])
        git(w.ws, "push", "--quiet")
        self.assertNotIn("not pushed", w.run("status", "PAY-1")["message"])

    def test_a_conflicted_state_file_is_refused(self):
        w = Workspace(self.tmp)
        w.to_verified()
        state = (w.trail() / "state.json").read_text()
        w.write("state.json", "<<<<<<< HEAD\n" + state + "=======\n" + state + ">>>>>>> origin/main\n")
        for args in (("status", "PAY-1"), ("status",), ("intent", "set", "PAY-1", "--complexity", "simple")):
            error = w.run(*args, ok=False)["error"]
            self.assertIn(".software-factory/intents/PAY-1/state.json has git conflict markers", error)


class DriftTests(TempCase):
    def design_at_head(self, w: Workspace) -> None:
        """PAY-1 approved, with impact.md recording the pay-api commit design read."""
        w.to_verified()
        sha = git(w.ws / "pay-api", "rev-parse", "HEAD").strip()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", "# Impact\n\n## Read at\n\n| Repo | Commit |\n|---|---|\n"
                f"| pay-api | {sha} |\n\n## Existing behaviour\n\n- `pay-api/src/app.py:1` run() returns 1\n")
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "solution")
        w.plan()
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.review("pass")
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")

    def test_cited_files_that_moved_since_design_are_reported(self):
        w = Workspace(self.tmp)
        self.design_at_head(w)
        other = other_clone(self.tmp, w.remotes["pay-api"])
        (other / "src" / "app.py").write_text("def run():\n    return 3\n")
        (other / "NEW.md").write_text("unrelated\n")
        git(other, "add", "-A")
        git(other, "commit", "--quiet", "-m", "someone else's change")
        git(other, "push", "--quiet", "origin", "main")
        error = w.run("branch", "create", "PAY-1", ok=False)["error"]
        self.assertIn("pay-api/src/app.py changed after design read it", error)
        status = w.run("status", "PAY-1")
        self.assertEqual(status["state"], "solution-approved")
        self.assertEqual(status["drift_found"]["files"], {"pay-api": ["src/app.py"]})
        self.assertEqual(git(w.ws, "log", "-1", "--format=%s", "--", ".software-factory/intents/PAY-1"),
                         "PAY-1: drift found at branch create\n")  # teammates see it too
        self.assertIn("DEV: continue past drift (branch create --accept-drift) or have the design redone", status["waiting_on"])
        self.assertEqual(git(w.ws / "pay-api", "rev-parse", "--abbrev-ref", "HEAD").strip(), "main")
        w.run("branch", "create", "PAY-1", "--accept-drift", "--note", "fine", ok=False)  # the DEV decides
        w.run("branch", "create", "PAY-1", "--accept-drift", "--by", "dev", ok=False)  # with a note
        state = w.run("branch", "create", "PAY-1", "--accept-drift", "--by", "dev", "--note", "only a comment changed")
        self.assertEqual(w.run("status", "PAY-1")["state"], "building")
        self.assertNotIn("drift_found", w.run("status", "PAY-1"))
        self.assertEqual(state["drift_accepted"]["files"], {"pay-api": ["src/app.py"]})
        result = w.run("drift", "PAY-1", ok=False)  # still reported, for the record
        self.assertEqual((result["exit"], result["drift"]), (1, {"pay-api": ["src/app.py"]}))

    def test_drift_on_a_replaced_api_spec_cannot_be_accepted(self):
        w = Workspace(self.tmp)
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('mode = "write"', 'mode = "write"\napi_spec = "api/openapi.json"', 1)
                       .replace('{ kind = "lint", run = ', f'{{ kind = "api-spec", run = {toml_list(PASS)} }},\n  {{ kind = "lint", run = ', 1))
        w.to_verified()
        sha = git(w.ws / "pay-api", "rev-parse", "HEAD").strip()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", f"# Impact\n\n## Read at\n\n| Repo | Commit |\n|---|---|\n| pay-api | {sha} |\n")  # the spec isn't cited
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "solution")
        w.write("design/api/pay-api/openapi.json", '{"openapi": "3.0.3", "paths": {}}\n')
        w.plan(paths=("src/**", "tests/**", "api/openapi.json"))
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.review("pass")
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")
        other = other_clone(self.tmp, w.remotes["pay-api"])
        (other / "api").mkdir()
        (other / "api" / "openapi.json").write_text('{"openapi": "3.0.3", "paths": {"/merged": {}}}\n')  # another Intent's spec
        git(other, "add", "-A")
        git(other, "commit", "--quiet", "-m", "PAY-9 merged")
        git(other, "push", "--quiet", "origin", "main")
        error = w.run("branch", "create", "PAY-1", "--accept-drift", "--by", "dev", "--note", "fine", ok=False)["error"]
        self.assertIn("pay-api/api/openapi.json is the api_spec this design replaces whole", error)

    def test_only_files_cited_in_that_repo_count(self):
        w = Workspace(self.tmp)
        self.design_at_head(w)
        other = other_clone(self.tmp, w.remotes["pay-api"])
        (other / "app.py").write_text("a different file with the same name\n")  # src/app.py is cited, app.py isn't
        (other / "README.md").write_text("readme\n")  # cited below for pay-deploy only
        git(other, "add", "-A")
        git(other, "commit", "--quiet", "-m", "unrelated change")
        git(other, "push", "--quiet", "origin", "main")
        w.write("solution.md", "Update `pay-deploy/README.md`.\n")  # as if written before approval
        w.run("branch", "create", "PAY-1")
        self.assertEqual(w.run("drift", "PAY-1")["drift"], {})

    def test_a_plan_repo_with_no_recorded_commit_is_refused(self):
        w = Workspace(self.tmp)
        self.design_at_head(w)
        w.write("impact.md", (w.trail() / "impact.md").read_text().replace("| pay-api |", "| pay-deploy |"))
        self.assertIn("impact.md '## Read at' has no commit for pay-api", w.run("branch", "create", "PAY-1", ok=False)["error"])

    def test_the_dev_can_have_the_design_redone_after_drift(self):
        w = Workspace(self.tmp)
        self.design_at_head(w)
        other = other_clone(self.tmp, w.remotes["pay-api"])
        (other / "src" / "app.py").write_text("def run():\n    return 3\n")
        git(other, "commit", "--quiet", "-am", "someone else's change")
        git(other, "push", "--quiet", "origin", "main")
        w.run("intent", "advance", "PAY-1", "solution-proposed", "--note", "redo it", ok=False)  # the DEV decides
        w.run("intent", "advance", "PAY-1", "solution-proposed", "--by", "dev", ok=False)  # with a note
        w.run("branch", "create", "PAY-1", ok=False)  # finds the drift
        state = w.run("intent", "advance", "PAY-1", "solution-proposed", "--by", "dev", "--note", "src/app.py moved")
        self.assertEqual(state["state"], "solution-proposed")
        self.assertEqual(state["drift_found"]["files"], {"pay-api": ["src/app.py"]})  # design reads it from here
        self.assertNotIn("plan_fingerprint", state)
        self.assertNotIn("content_fingerprint", state)
        error = w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev", ok=False)["error"]
        self.assertIn("the last Technical Review must be 'pass'", error)  # reviewed and approved again
        git(w.ws / "pay-api", "fetch", "--quiet", "origin")
        w.write("impact.md", (w.trail() / "impact.md").read_text().replace(
            git(w.ws / "pay-api", "rev-parse", "HEAD").strip(), git(w.ws / "pay-api", "rev-parse", "origin/main").strip()))
        w.write("solution.md", "solution, revised for the moved src/app.py")
        w.review("pass")
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")
        w.run("branch", "create", "PAY-1")
        self.assertNotIn("drift_found", w.run("status", "PAY-1"))
        self.assertIn("not an allowed transition", w.run("intent", "advance", "PAY-1", "solution-proposed", "--by", "dev",
                                                         "--note", "again", ok=False)["error"])  # only from solution-approved
        other = Workspace(self.tmp / "other")
        other.to_verified()
        self.assertIn("not an allowed transition", other.run("intent", "advance", "PAY-1", "solution-proposed", "--by", "dev",
                                                             "--note", "x", ok=False)["error"])

    def test_no_drift_when_the_base_has_not_moved(self):
        w = Workspace(self.tmp)
        self.design_at_head(w)
        w.run("branch", "create", "PAY-1")
        result = w.run("drift", "PAY-1")
        self.assertEqual(result["drift"], {})


class DiffTests(TempCase):
    def test_diff_writes_a_patch_per_repo_and_counts_lines_without_tests(self):
        w = Workspace(self.tmp)
        override = [{"repo": "pay-deploy", "reason": "new env var", "approved_by_dev": True}]
        w.gate_read_repo()
        repos = [{"name": "pay-api", "paths": ["src/**", "tests/**"]}, {"name": "pay-deploy", "paths": ["k8s/**"]}]
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", w.impact())
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "solution")
        w.write("plan.json", json.dumps({"repos": repos, "read_overrides": override,
                                         "tasks": [task(1, repos=("pay-api", "pay-deploy"))]}))
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.review("pass")
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")
        w.run("branch", "create", "PAY-1")
        w.change("src/app.py", "def run():\n    return 2\n")  # committed: one line changed
        w.change("src/extra.py", "a = 1\nb = 2\n", commit=False)  # untracked: two lines
        w.change("tests/test_new.py", "x = 1\ny = 2\nz = 3\n", commit=False)  # a test: not counted
        w.change("debug.log", "noise\n", commit=False)
        exclude = Path(git(w.ws / "pay-api", "rev-parse", "--absolute-git-dir").strip()) / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text("*.log\n")  # ignored: not in the diff
        w.change("k8s/app.yaml", "replicas: 2\n", repo="pay-deploy")
        result = w.run("diff", "PAY-1")
        self.assertEqual(result["repos"]["pay-api"]["changed_lines"], 4)
        self.assertEqual(result["repos"]["pay-api"]["test_lines"], 3)
        self.assertEqual(result["repos"]["pay-deploy"]["changed_lines"], 2)
        patch = (w.trail() / "review" / "diff-pay-api.patch").read_text()
        for part in ("+    return 2", "+b = 2", "+z = 3"):
            self.assertIn(part, patch)
        self.assertNotIn("noise", patch)
        self.assertTrue((w.trail() / "review" / "diff-pay-deploy.patch").exists())
        self.assertEqual(result["changed_lines"], 6)
        self.assertEqual((result["repos"]["pay-api"]["code_files"], result["repos"]["pay-api"]["test_files"]), (2, 1))
        self.assertIn("2 files, 4 changed lines; tests: 1 file, 3 lines", result["message"])

    def test_unusual_file_names_are_still_matched_as_tests(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.change("tests/test_ชำระเงิน.py", "a = 1\nb = 2\n")  # git quotes such names without -z
        result = w.run("diff", "PAY-1")
        self.assertEqual((result["repos"]["pay-api"]["changed_lines"], result["repos"]["pay-api"]["test_lines"]), (0, 2))


class ReviewDepthTests(TempCase):
    def test_auto_depth_follows_the_size_of_the_diff(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.change("src/big.py", "x = 1\n" * 300)
        w.change("tests/test_big.py", "y = 1\n" * 500)  # tests don't count
        result = w.run("review", "depth", "PAY-1")
        self.assertEqual((result["depth"], result["changed_lines"]), ("quick", 300))
        w.change("src/big.py", "x = 1\n" * 301)
        result = w.run("review", "depth", "PAY-1")
        self.assertEqual(result["depth"], "thorough")
        self.assertIn("301 changed lines", result["reason"])
        recorded = w.run("status", "PAY-1")["review_depth"]
        self.assertEqual((recorded["depth"], recorded["setting"]), ("thorough", "auto"))

    def test_more_than_one_repo_is_thorough(self):
        w = Workspace(self.tmp)
        override = [{"repo": "pay-deploy", "reason": "new env var", "approved_by_dev": True}]
        w.gate_read_repo()
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", w.impact())
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "solution")
        w.write("plan.json", json.dumps({"repos": [{"name": "pay-api", "paths": ["src/**"]},
                                                   {"name": "pay-deploy", "paths": ["k8s/**"]}],
                                         "read_overrides": override, "tasks": [task(1, repos=("pay-api", "pay-deploy"))]}))
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.review("pass")
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")
        w.run("branch", "create", "PAY-1")
        w.change("src/app.py", "x = 2\n")
        self.assertEqual(w.run("review", "depth", "PAY-1")["depth"], "quick")
        w.change("k8s/app.yaml", "replicas: 2\n", repo="pay-deploy")
        result = w.run("review", "depth", "PAY-1")
        self.assertEqual(result["depth"], "thorough")
        self.assertIn("2 repos changed", result["reason"])

    def test_an_explicit_setting_wins(self):
        w = Workspace(self.tmp)
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace("max_review_rounds = 2", 'max_review_rounds = 2\ncode_review = "quick"'))
        w.to_building()
        w.change("src/big.py", "x = 1\n" * 1000)
        result = w.run("review", "depth", "PAY-1")
        self.assertEqual((result["depth"], result["setting"]), ("quick", "quick"))

    def test_after_a_reject_the_full_set_runs(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.change("src/app.py", "def run():\n    return 2\n")
        self.assertEqual(w.run("review", "depth", "PAY-1")["depth"], "quick")
        w.run("gate", "run", "PAY-1")
        w.write("review.md", "# Review Pack\n")
        w.run("intent", "advance", "PAY-1", "in-review")
        w.run("verdict", "PAY-1", "reject", "--reason", "wrong rounding")
        result = w.run("review", "depth", "PAY-1")
        self.assertEqual(result["depth"], "thorough")
        self.assertIn("after a reject Verdict", result["reason"])

    def test_a_fix_is_diffed_from_where_the_last_review_stopped(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.change("src/app.py", "def run():\n    return 2\n")
        w.run("review", "depth", "PAY-1")
        w.change("src/app.py", "def run():\n    return 3\n")  # the fix for a Finding
        w.change("src/helper.py", "h = 1\n", commit=False)
        result = w.run("diff", "PAY-1", "--since-review")
        patch = (w.trail() / "review" / "fix-pay-api.patch").read_text()
        self.assertIn("+    return 3", patch)
        self.assertIn("-    return 2", patch)
        self.assertNotIn("return 1", patch)
        self.assertIn("+h = 1", patch)
        self.assertEqual(result["repos"]["pay-api"]["patch"], ".software-factory/intents/PAY-1/review/fix-pay-api.patch")
        git(w.ws / "pay-api", "add", "-A")
        git(w.ws / "pay-api", "commit", "--quiet", "-m", "PAY-1: fix F-001")  # helper.py was reviewed untracked
        w.change("src/app.py", "def run():\n    return 4\n")  # a second fix: only it is new
        w.run("diff", "PAY-1", "--since-review")
        patch = (w.trail() / "review" / "fix-pay-api.patch").read_text()
        self.assertIn("+    return 4", patch)
        self.assertNotIn("h = 1", patch)


class CoverageTests(TempCase):
    def test_every_matrix_row_maps_to_a_test_that_exists(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.write("intent.md", intent_md(acs=("AC-1", "AC-2")))
        w.to_approved(tasks=[task(1, serves=("AC-1", "AC-2"))])
        w.run("branch", "create", "PAY-1")
        w.change("src/app.py", "def run():\n    return 2\n")
        w.change("tests/test_new.py", "def test_two():\n    assert True\n", commit=False)  # untracked, in the diff
        w.write("coverage.json", json.dumps({
            "EC-1": [{"repo": "pay-deploy", "file": "k8s/app.yaml", "test": "replicas"},
                     {"repo": "pay-api", "file": "tests/test_gone.py", "test": "test_x"},
                     {"repo": "pay-api", "file": "tests/test_app.py", "test": "test_never_written"}]}))
        result = w.run("gate", "run", "PAY-1")
        problems = " ".join(result["checks"]["coverage"]["problems"])
        for part in ("EC-2 has no test in coverage.json", "EC-1: pay-deploy is not a plan repo",
                     "EC-1: pay-api/tests/test_gone.py is not in the repo", "EC-1: 'test_never_written' is not in pay-api/tests/test_app.py"):
            self.assertIn(part, problems)
        self.assertTrue(any("[coverage]" in f["text"] for f in w.run("finding", "list", "PAY-1")["findings"]))
        w.write("coverage.json", json.dumps({"EC-1": [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_ru"}],
                                             "EC-2": [{"repo": "pay-api", "file": "tests/test_new.py", "test": "test_two"}]}))
        self.assertIn("'test_ru' is not in pay-api/tests/test_app.py",
                      " ".join(w.run("gate", "run", "PAY-1")["checks"]["coverage"]["problems"]))  # a whole name only
        w.write("coverage.json", json.dumps({"EC-1": [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_run"}],
                                             "EC-2": [{"repo": "pay-api", "file": "tests/test_new.py", "test": "test_two"}]}))
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])

    def test_a_missing_map_fails_and_the_check_cannot_be_removed(self):
        w = Workspace(self.tmp)
        w.to_building()
        (w.trail() / "coverage.json").unlink()
        w.change("src/app.py", "def run():\n    return 2\n")
        result = w.run("gate", "run", "PAY-1")
        self.assertIn("coverage.json is missing", " ".join(result["checks"]["coverage"]["problems"]))
        base = cfgmod.load_rules(cfgmod.BUNDLED_GATE_RULES)
        with self.assertRaises(ConfigError) as ctx:
            cfgmod.merge_rules(base, {"required_checks": ["repo-gates", "scope", "secrets", "dependencies", "findings"]}, {})
        self.assertIn("required_checks leaves out ['coverage', 'up-to-date']", str(ctx.exception))
        eff = cfgmod.merge_rules(base, {"required_checks": base["required_checks"]}, {})
        self.assertIn("coverage", eff["required_checks"])


class LockedContentTests(TempCase):
    SOLUTION = "# Solution\n\n## Boundaries\n\n- **Never:** change the /v1 response\n\n## Approach\n\nretry\n"

    def approved(self, extra: dict[str, bytes] | None = None) -> Workspace:
        w = Workspace(self.tmp)
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", w.impact())
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", self.SOLUTION)
        w.write("design/sequence-retry.mmd", "sequenceDiagram\n  A->>B: charge\n")
        for name, data in (extra or {}).items():
            (w.trail() / name).write_bytes(data)
        w.write("solution.md", self.SOLUTION + DIAGRAMS + "| design/sequence-retry.mmd | sequence | x | AC-1 |\n")
        w.plan()
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.review("pass")
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")
        w.run("branch", "create", "PAY-1")
        w.write("coverage.json", json.dumps({"EC-1": [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_run"}]}))
        w.change("src/app.py", "def run():\n    return 2\n")
        return w

    def scope(self, w: Workspace) -> str:
        return " ".join(w.run("gate", "run", "PAY-1")["checks"]["scope"]["problems"])

    def test_approved_content_cannot_change_in_build(self):
        edits = {
            "intent.md Acceptance criteria": ("intent.md", "- **AC-1** ac-1 holds", "- **AC-1** ac-1 holds twice"),
            "intent.md Edge-Case Matrix": ("intent.md", "| it is retried |", "| it is retried twice |"),
            "solution.md Boundaries": ("solution.md", "change the /v1 response", "change nothing"),
            "design/sequence-retry.mmd": ("design/sequence-retry.mmd", "charge", "refund"),
        }
        for part, (name, old, new) in edits.items():
            with self.subTest(part):
                self.tmp = Path(self._tmp.name) / part.replace(" ", "-").replace("/", "-")
                w = self.approved()
                w.write(name, (w.trail() / name).read_text().replace(old, new))
                self.assertIn(f"{part} changed after the DEV approved it", self.scope(w))
                self.assertIn(part, w.run("status", "PAY-1")["locked_changes"])

    def test_a_binary_design_file_is_locked_byte_for_byte(self):
        w = self.approved(extra={"design/logo.png": b"\x89PNG\xff\x00"})
        (w.trail() / "design" / "logo.png").write_bytes(b"\x89PNG\xfe\x00")  # both bytes are invalid UTF-8
        self.assertEqual(w.run("status", "PAY-1")["locked_changes"], ["design/logo.png"])

    def test_no_lock_warning_while_the_design_is_being_redone(self):
        w = self.approved()
        w.write("intent.md", (w.trail() / "intent.md").read_text().replace("ac-1 holds", "ac-1 holds after review"))
        for _ in range(3):
            w.run("gate", "run", "PAY-1")
        w.run("intent", "advance", "PAY-1", "solution-proposed", "--by", "dev", "--note", "the PO changed AC-1")
        status = w.run("status", "PAY-1")
        self.assertEqual(status["locked_changes"], [])
        self.assertNotIn("changed after the DEV approved", status["message"])

    def test_assumptions_and_answers_stay_editable(self):
        w = self.approved()
        text = (w.trail() / "intent.md").read_text().replace("## Out of scope",
               "## Assumptions\n\n- EC-1 assumed\n\n## Answers\n\n| Q | Role |\n|---|---|\n| 1 | PO |\n\n## Out of scope")
        w.write("intent.md", text.replace("\n", "\r\n"))  # line endings don't count either
        self.assertEqual(w.run("status", "PAY-1")["locked_changes"], [])
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])

    def test_re_approval_locks_the_new_content(self):
        w = self.approved()
        w.write("intent.md", (w.trail() / "intent.md").read_text().replace("ac-1 holds", "ac-1 holds after review"))
        for _ in range(3):
            w.run("gate", "run", "PAY-1")
        self.assertEqual(w.run("status", "PAY-1")["state"], "escalated")
        w.run("intent", "advance", "PAY-1", "solution-proposed", "--by", "dev", "--note", "the PO changed AC-1")
        w.review("pass")
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")
        w.run("branch", "create", "PAY-1")
        for finding in w.run("finding", "list", "PAY-1")["findings"]:
            if finding["status"] == "open" and finding["source"] != "gate":
                w.run("finding", "resolve", "PAY-1", finding["id"])
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])


class TriageTests(TempCase):
    def finding(self, w: Workspace, text: str = "src/app.py:2 returns 2 for a timeout") -> str:
        return w.run("finding", "add", "PAY-1", "--severity", "blocking", "--source", "code-review", "--text", text)["id"]

    def test_triage_records_the_verdict_route_and_group(self):
        w = Workspace(self.tmp)
        w.to_building()
        fid = self.finding(w)
        f = w.run("finding", "triage", "PAY-1", fid, "--verdict", "real", "--route", "patch", "--group", "retry")
        self.assertEqual((f["verdict"], f["route"], f["group"], f["severity"]), ("real", "patch", "retry", "blocking"))
        other = self.finding(w, "src/app.py:9 logs the card number")
        f = w.run("finding", "triage", "PAY-1", other, "--verdict", "real", "--route", "defer", "--group", "logging",
                  "--title", "Mask card numbers in logs", "--app", "PAY", "--ac", "No log line holds a full card number",
                  "--evidence", "pay-api/src/app.py:9")
        self.assertEqual((f["severity"], f["story"]["title"], f["story"]["evidence"]),
                         ("advisory", "Mask card numbers in logs", "pay-api/src/app.py:9"))
        dismissed = self.finding(w, "src/app.py:1 unused import")
        f = w.run("finding", "triage", "PAY-1", dismissed, "--verdict", "false", "--note", "the import is used on line 4")
        self.assertEqual((f["verdict"], f.get("route")), ("false", None))

    def test_triage_refuses_what_it_cannot_record(self):
        w = Workspace(self.tmp)
        w.to_building()
        fid = self.finding(w)
        for args, part in (
            ((), "a real Finding needs --route (patch, defer, intent-gap, bad-plan) and --group"),
            (("--route", "defer", "--group", "g"), "a deferred Finding needs --title, --app, --ac and --evidence"),
            (("--route", "defer", "--group", "g", "--title", "t", "--app", "NOPE", "--ac", "a", "--evidence", "pay-api/x.py:1"),
             "'NOPE' is not an App"),
            (("--route", "defer", "--group", "g", "--title", "t", "--app", "PAY", "--ac", "a", "--evidence", "at 10:30"),
             "--evidence must be <repo>/<path>:<line> in a configured repo"),
        ):
            error = w.run("finding", "triage", "PAY-1", fid, "--verdict", "real", *args, ok=False)["error"]
            self.assertIn(part, error)
        w.run("finding", "triage", "PAY-1", fid, "--verdict", "real", "--route", "bad-plan", "--group", "retry")
        second = self.finding(w, "src/app.py:3 same root cause")
        error = w.run("finding", "triage", "PAY-1", second, "--verdict", "real", "--route", "patch", "--group", "retry",
                      ok=False)["error"]
        self.assertIn("group 'retry' is routed bad-plan", error)
        self.assertIn("false Finding needs --note", w.run("finding", "triage", "PAY-1", second, "--verdict", "false",
                                                           ok=False)["error"])
        self.assertIn("a false Finding has no route", w.run("finding", "triage", "PAY-1", second, "--verdict", "false",
                                                             "--note", "n", "--route", "patch", ok=False)["error"])
        third = self.finding(w, "src/app.py:4 also the retry")
        w.run("finding", "triage", "PAY-1", third, "--verdict", "real", "--route", "patch", "--group", " retry ", ok=False)  # trimmed: still bad-plan

    def test_re_triage_drops_what_no_longer_applies(self):
        w = Workspace(self.tmp)
        w.to_building()
        fid = self.finding(w)
        w.run("finding", "triage", "PAY-1", fid, "--verdict", "real", "--route", "defer", "--group", "later",
              "--title", "t", "--app", "PAY", "--ac", "a", "--evidence", "pay-api/src/app.py:2", "--note", "out of scope")
        f = w.run("finding", "triage", "PAY-1", fid, "--verdict", "real", "--route", "patch", "--group", "now")
        self.assertEqual((f["severity"], f.get("story"), f.get("triage_note")), ("blocking", None, None))

    def test_deferred_work_reaches_the_delivery_record(self):
        w = Workspace(self.tmp)
        w.to_building()
        fid = self.finding(w, "pay-api/src/app.py:9 logs the card number")
        w.run("finding", "triage", "PAY-1", fid, "--verdict", "real", "--route", "defer", "--group", "logging",
              "--title", "Mask card numbers in logs", "--app", "PAY", "--ac", "No log line holds a full card number",
              "--evidence", "pay-api/src/app.py:9")
        same = self.finding(w, "pay-api/src/client.py:4 logs the card number too")
        w.run("finding", "triage", "PAY-1", same, "--verdict", "real", "--route", "defer", "--group", "logging")  # the group's Story
        self.assertIn("group 'logging' already has its candidate Story", w.run(
            "finding", "triage", "PAY-1", same, "--verdict", "real", "--route", "defer", "--group", "logging",
            "--title", "t", "--app", "PAY", "--ac", "a", "--evidence", "pay-api/src/client.py:4", ok=False)["error"])
        state_file = w.trail() / "state.json"
        state = json.loads(state_file.read_text())
        state["state"] = "merged"  # as if accepted and merged
        state_file.write_text(json.dumps(state))
        w.write("delivery.md", "# Delivery Record PAY-1\n\n## Verdict\n\naccepted\n")
        w.run("publish", "local", "PAY-1")
        record = (w.ws / "stories" / "PAY-1.delivery.md").read_text()
        self.assertEqual(record, (w.trail() / "delivery.md").read_text())  # the Jira comment gets the same text
        for part in ("## Deferred Work", "### Mask card numbers in logs", "App: PAY",
                     "Why: pay-api/src/app.py:9 logs the card number", "Suggested acceptance criterion: No log line",
                     f"({fid})", f"({same})", "pay-api/src/client.py:4 logs the card number too", "The PO decides whether"):
            self.assertIn(part, record)
        self.assertEqual(record.count("### Mask card numbers in logs"), 1)  # one Story per root cause
        w.run("publish", "plan", "PAY-1")  # publishing again never repeats the section
        self.assertEqual((w.trail() / "delivery.md").read_text().count("## Deferred Work"), 1)

    def test_a_dev_reject_reason_is_never_triaged_false(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.change("src/app.py", "def run():\n    return 2\n")
        w.run("gate", "run", "PAY-1")
        w.write("review.md", "# Review Pack\n")
        w.run("intent", "advance", "PAY-1", "in-review")
        w.run("verdict", "PAY-1", "reject", "--reason", "the reference must be upper case")
        fid = [f for f in w.run("finding", "list", "PAY-1")["findings"] if f["source"] == "output-review"][0]["id"]
        error = w.run("finding", "triage", "PAY-1", fid, "--verdict", "false", "--note", "already upper case", ok=False)["error"]
        self.assertIn("a reject reason is the DEV's decision", error)

    def test_a_false_finding_does_not_block_the_gate(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.change("src/app.py", "def run():\n    return 2\n")
        fid = self.finding(w, "src/app.py:1 unused import")
        self.assertFalse(w.run("gate", "run", "PAY-1")["checks"]["findings"]["passed"])
        w.run("finding", "triage", "PAY-1", fid, "--verdict", "false", "--note", "there is no import")
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])

    def test_escalation_goes_to_the_dev_without_a_repair_round(self):
        w = Workspace(self.tmp)
        w.to_building()
        gap = self.finding(w, "src/app.py:2 a second refund: 409 or no-op? the matrix doesn't say")
        w.run("finding", "triage", "PAY-1", gap, "--verdict", "real", "--route", "intent-gap", "--group", "refund")
        self.assertIn("--ask", w.run("finding", "escalate", "PAY-1", "--group", "refund", ok=False)["error"])
        w.escalation("intent-gap")
        state = w.run("finding", "escalate", "PAY-1", "--group", "refund", "--ask", "409, or a no-op?")
        self.assertEqual(state["state"], "escalated")
        self.assertEqual(w.run("status", "PAY-1")["waiting_on"], "DEV: 409, or a no-op? (escalations.md, round 1)")
        self.assertEqual((state["repair_rounds"], state["escalation"]["route"]), (0, "intent-gap"))
        self.assertIn(gap, state["history"][-1]["note"])
        w.run("intent", "advance", "PAY-1", "building", "--by", "dev", ok=False)  # the answer is the note
        state = w.run("intent", "advance", "PAY-1", "building", "--by", "dev", "--note", "PO: 409")  # an answered intent gap
        self.assertNotIn("escalation", state)
        self.assertEqual(state["escalations"][-1]["resolution"], "PO: 409")
        f = next(f for f in w.run("finding", "list", "PAY-1")["findings"] if f["id"] == gap)
        self.assertEqual((f["status"], f["resolution"]), ("resolved", "DEV: PO: 409 (asked: 409, or a no-op?)"))
        w.change("src/app.py", "def run():\n    return 409\n")
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])  # the answered gap no longer blocks

    def test_several_groups_go_to_the_dev_together(self):
        w = Workspace(self.tmp)
        w.to_building()
        one = self.finding(w, "src/app.py:2 a second refund: 409 or a no-op?")
        two = self.finding(w, "src/app.py:3 refund of a pending payment?")
        w.run("finding", "triage", "PAY-1", one, "--verdict", "real", "--route", "intent-gap", "--group", "second")
        w.run("finding", "triage", "PAY-1", two, "--verdict", "real", "--route", "intent-gap", "--group", "pending")
        w.escalation("intent-gap")
        state = w.run("finding", "escalate", "PAY-1", "--group", "second", "--group", "pending", "--group", "second",
                      "--ask", "1. 409 or no-op? 2. refund a pending payment?")
        self.assertEqual(state["escalation"]["groups"], ["second", "pending"])
        self.assertEqual(len(state["escalation"]["findings"]), 2)
        w.run("intent", "advance", "PAY-1", "building", "--by", "dev", "--note", "1. 409 2. no")
        self.assertEqual({f["status"] for f in w.run("finding", "list", "PAY-1")["findings"]}, {"resolved"})

    def test_a_bad_plan_goes_back_to_design(self):
        w = Workspace(self.tmp)
        w.to_building()
        fid = self.finding(w, "solution.md: DT-1 retries in the wrong layer")
        w.run("finding", "triage", "PAY-1", fid, "--verdict", "real", "--route", "bad-plan", "--group", " design ")
        w.escalation("bad-plan")
        self.assertEqual(w.run("finding", "escalate", "PAY-1", "--group", "design", "--ask", "409, or a no-op?")["escalation"]["route"], "bad-plan")
        state = w.run("intent", "advance", "PAY-1", "solution-proposed", "--by", "dev", "--note", "retry in the client")
        self.assertNotIn("escalation", state)
        self.assertEqual(w.run("finding", "list", "PAY-1")["findings"][0]["status"], "resolved")
        self.assertIn("not in 'building'", w.run("finding", "escalate", "PAY-1", "--group", "design", "--ask", "409, or a no-op?", ok=False)["error"])
        self.assertNotIn("escalation", w.run("status", "PAY-1"))  # a refused escalation leaves nothing behind

    def test_escalation_is_refused_for_groups_that_are_not_for_the_dev(self):
        w = Workspace(self.tmp)
        w.to_building()
        fix = self.finding(w)
        w.run("finding", "triage", "PAY-1", fix, "--verdict", "real", "--route", "patch", "--group", "retry")
        self.assertIn("routed patch", w.run("finding", "escalate", "PAY-1", "--group", "retry", "--ask", "409, or a no-op?", ok=False)["error"])
        self.assertIn("no group 'nope'", w.run("finding", "escalate", "PAY-1", "--group", "nope", "--ask", "409, or a no-op?", ok=False)["error"])
        plan = self.finding(w, "solution.md: the retry belongs in the client")
        w.run("finding", "triage", "PAY-1", plan, "--verdict", "real", "--route", "bad-plan", "--group", "design")
        w.run("finding", "resolve", "PAY-1", plan)
        self.assertIn("no open real Finding", w.run("finding", "escalate", "PAY-1", "--group", "design", "--ask", "409, or a no-op?", ok=False)["error"])
        w.run("intent", "advance", "PAY-1", "escalated", ok=False)  # only through gate run or finding escalate


class EscalationTests(TempCase):
    """escalations.md: a round per Escalation, in plain terms, with the DEV's answer (v2.3)."""

    def gap(self, w: Workspace) -> None:
        w.to_building()
        fid = w.run("finding", "add", "PAY-1", "--severity", "blocking", "--source", "code-review",
                    "--text", "src/app.py:2 a second refund: 409 or no-op?")["id"]
        w.run("finding", "triage", "PAY-1", fid, "--verdict", "real", "--route", "intent-gap", "--group", "refund")

    def escalate(self, w: Workspace, ok: bool = True) -> dict:
        return w.run("finding", "escalate", "PAY-1", "--group", "refund", "--ask", "409, or a no-op?", ok=ok)

    def rounds(self, w: Workspace) -> str:
        return (w.trail() / "escalations.md").read_text()

    def test_an_escalation_needs_its_round_written_first(self):
        w = Workspace(self.tmp)
        self.gap(w)
        self.assertIn("write round 1 of escalations.md", self.escalate(w, ok=False)["error"])
        w.escalation("intent-gap", what=None)
        self.assertIn("round 1 of escalations.md needs '### What happened'", self.escalate(w, ok=False)["error"])
        (w.trail() / "escalations.md").unlink()
        w.escalation("intent-gap", roles="")
        self.assertIn("round 1 of escalations.md needs a '### For <role>' section", self.escalate(w, ok=False)["error"])
        (w.trail() / "escalations.md").unlink()
        w.escalation("bad-plan")
        self.assertIn("round 1 of escalations.md is headed for 'bad-plan', but this escalation is 'intent-gap'",
                      self.escalate(w, ok=False)["error"])
        (w.trail() / "escalations.md").unlink()
        w.escalation("intent-gap")
        self.assertEqual(self.escalate(w)["state"], "escalated")
        self.assertEqual(w.run("status", "PAY-1")["waiting_on"], "DEV: 409, or a no-op? (escalations.md, round 1)")
        w.run("intent", "advance", "PAY-1", "building", "--by", "dev", "--note", "PO: refuse it with 409")
        text = self.rounds(w)
        self.assertRegex(text, r"\*\*Answer\*\* \(Dev Example, \d{4}-\d\d-\d\d\): PO: refuse it with 409\n$")
        self.assertIn("### What happened\n\n" + WHAT, text)
        fid = w.run("finding", "add", "PAY-1", "--severity", "blocking", "--source", "code-review", "--text", "x")["id"]
        w.run("finding", "triage", "PAY-1", fid, "--verdict", "real", "--route", "intent-gap", "--group", "again")
        self.assertIn("write round 2 of escalations.md",  # round 1 is answered: the next escalation needs its own
                      w.run("finding", "escalate", "PAY-1", "--group", "again", "--ask", "?", ok=False)["error"])

    def test_a_technical_review_question_needs_its_round(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", w.impact())
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "s")
        w.plan()
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.write("tech-review.md", "# Technical Review\n\n## Round 1 · question\n\nQuestion: see escalations.md round 1\n")
        self.assertIn("write round 1 of escalations.md", w.run("tech-review", "PAY-1", "question", ok=False)["error"])
        w.escalation("question", stage="design")
        self.assertEqual(w.run("tech-review", "PAY-1", "question", "--note", "retry or not?")["state"], "escalated")
        self.assertEqual(w.run("status", "PAY-1")["waiting_on"],
                         "DEV: a Technical Review question (escalations.md, round 1)")
        w.run("intent", "advance", "PAY-1", "solution-proposed", "--by", "dev", "--note", "retry once")
        self.assertIn("**Answer** (Dev Example, ", self.rounds(w))

    def test_a_refused_answer_writes_nothing_and_an_old_question_gets_its_round(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", w.impact())
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "s")
        w.plan()
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.write("tech-review.md", "# Technical Review\n\n## Round 1 · question\n")
        w.escalation("question", stage="design")
        w.run("tech-review", "PAY-1", "question", "--note", "retry or not?")
        (w.trail() / "escalations.md").unlink()  # as for an Intent escalated by v2.2
        self.assertEqual(w.run("status", "PAY-1")["waiting_on"],
                         "DEV: a Technical Review question or the round cap (see tech-review.md)")
        w.run("intent", "advance", "PAY-1", "building", "--by", "dev", "--note", "retry once", ok=False)
        self.assertFalse((w.trail() / "escalations.md").exists())
        w.run("intent", "advance", "PAY-1", "solution-proposed", "--by", "dev", "--note", "retry once")
        text = self.rounds(w)
        self.assertRegex(text, r"## Round 1 · \d{4}-\d\d-\d\d · design · question \(escalated before v2\.3\)\n")
        self.assertIn("The factory recorded: Technical Review question: retry or not?", text)
        self.assertEqual(text.count("**Answer**"), 1)

    def test_a_cap_writes_its_own_round(self):
        w = Workspace(self.tmp, test_cmd=FAIL)
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", w.impact())
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "s")
        w.plan()
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.review("fail")
        w.write("solution.md", "s, revised")
        w.write("tech-review.md", (w.trail() / "tech-review.md").read_text() +
                "\n## Round 2 · fail\n\n**Must change before it can pass:** 1. retry in the client\n")
        self.assertEqual(w.run("tech-review", "PAY-1", "fail", "--note", "still in the wrong layer")["state"], "escalated")
        text = self.rounds(w)
        self.assertRegex(text, r"## Round 1 · \d{4}-\d\d-\d\d · design · review-cap\n")
        self.assertIn("### What happened\n\nThe automatic design review asked for changes 2 times in a row", text)
        self.assertIn("### Technical detail (for DEV)", text)
        self.assertIn("still in the wrong layer", text)
        self.assertIn("1. retry in the client", text)
        self.assertTrue(text.startswith("# Escalations: PAY-1 Retry payment\n"))
        self.assertIn("Read what the review asks for, under Technical detail below", text)
        self.assertNotIn("tech-review.md, then", text)
        self.assertIn("review-cap\n\n<!-- The helper's draft", text)
        status = w.run("status", "PAY-1")
        self.assertEqual(status["waiting_on"], "DEV: the design review cap (escalations.md, round 1)")
        self.assertIn("round 1 of escalations.md is still the helper's draft", status["message"])
        path = w.trail() / "escalations.md"
        path.write_text("\n".join(ln for ln in path.read_text().split("\n") if "The helper's draft" not in ln))
        self.assertNotIn("helper's draft", w.run("status")["message"])
        w.run("intent", "advance", "PAY-1", "solution-proposed", "--by", "dev", "--note", "keep it in the service")
        w.review("pass")
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")
        w.run("branch", "create", "PAY-1")
        w.write("coverage.json", json.dumps({"EC-1": [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_run"}]}))
        w.change("src/app.py", "def run():\n    return 2\n")
        for _ in range(3):
            w.run("gate", "run", "PAY-1")
        self.assertEqual(w.run("status", "PAY-1")["state"], "escalated")
        text = self.rounds(w)
        self.assertRegex(text, r"## Round 2 · \d{4}-\d\d-\d\d · build · repair-cap\n")
        self.assertIn("The automatic checks still fail after 3 rounds of fixes", text)
        self.assertIn("[repo-gates]", text)  # the open Blocking Findings, for the DEV
        w.run("intent", "advance", "PAY-1", "building", "--by", "dev", "--note", "fix the test command")
        self.assertEqual(self.rounds(w).count("**Answer**"), 2)

    def test_an_intent_escalated_before_v2_3_gets_its_round_when_answered(self):
        w = Workspace(self.tmp)
        self.gap(w)
        w.escalation("intent-gap")
        self.escalate(w)
        (w.trail() / "escalations.md").unlink()  # as for an Intent escalated by v2.2
        w.run("intent", "advance", "PAY-1", "building", "--by", "dev", "--note", "PO: 409")
        text = self.rounds(w)
        self.assertRegex(text, r"## Round 1 · \d{4}-\d\d-\d\d · build · intent-gap \(escalated before v2\.3\)\n")
        self.assertIn("409, or a no-op?", text)
        self.assertIn("**Answer** (Dev Example, ", text)


class ApiSpecTests(TempCase):
    def with_spec(self, w: Workspace, spec: str, gate: bool = True) -> None:
        cfg = w.ws / ".software-factory" / "factory.toml"
        extra = f'api_spec = "{spec}"\n'
        if gate:
            extra += f'gates = [\n  {{ kind = "test", run = {toml_list(PASS)} }},\n  {{ kind = "lint", run = {toml_list(PASS)} }},\n' \
                     f'  {{ kind = "api-spec", run = {toml_list(PASS)} }},\n]\n'
        text = cfg.read_text()
        start = text.index('mode = "write"\n') + len('mode = "write"\n')
        end = text.index("]\n", start) + 2
        cfg.write_text(text[:start] + extra + text[end:] if gate else text[:start] + extra + text[start:])

    def test_a_repo_with_an_api_spec_needs_a_spec_gate(self):
        w = Workspace(self.tmp)
        self.with_spec(w, "api/openapi.yaml", gate=False)
        error = w.run("config", "check", ok=False)["error"]
        self.assertIn("pay-api has api_spec = 'api/openapi.yaml' but no gate of kind 'api-spec'", error)
        w2 = Workspace(self.tmp / "second")
        self.with_spec(w2, "api/openapi.yaml")
        w2.run("config", "check")

    def test_a_json_spec_must_parse_at_design(self):
        w = Workspace(self.tmp)
        self.with_spec(w, "api/openapi.json")
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", w.impact())
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "solution")
        w.plan(paths=("src/**", "tests/**", "api/openapi.json"))
        w.write("design/api/pay-api/openapi.json", '{"openapi": "3.0.3",\n "paths": {"/x": {"get": {}},}}\n')
        error = w.run("plan", "check", "PAY-1", ok=False)["error"]
        self.assertIn("design/api/pay-api/openapi.json is not valid JSON (line 2", error)
        (w.trail() / "design/api/pay-api/openapi.json").write_bytes(b'{"x": "\xff"}')
        self.assertIn("openapi.json is not valid JSON (not UTF-8", w.run("plan", "check", "PAY-1", ok=False)["error"])
        w.write("design/api/pay-api/openapi.json", '{"openapi": "3.0.3", "paths": {}}\n')
        self.assertEqual(w.run("plan", "check", "PAY-1")["specs_checked_at_gate"], [])

    def test_a_yaml_spec_is_left_to_the_gate(self):
        w = Workspace(self.tmp)
        self.with_spec(w, "api/openapi.yaml")
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", w.impact())
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "solution")
        w.plan(paths=("src/**", "tests/**", "api/openapi.yaml"))
        w.write("design/api/pay-api/openapi.yaml", "info: {description: up to 5,000,000 satang}\n")  # wrong, but YAML
        result = w.run("plan", "check", "PAY-1")
        self.assertIn("checked at the Quality Gate by the api-spec gate", result["message"])


class DemoTests(TempCase):
    def test_setup_seeds_a_solution_approved_intent(self):
        target = self.tmp / "demo"
        proc = subprocess.run([str(ROOT / "examples" / "demo" / "setup.sh"), "--seed-solution", str(target)],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctl = ROOT / "skills" / "factory" / "scripts" / "factoryctl"
        out = subprocess.run([str(ctl), "status", "PAY-1", "--json"], cwd=target / "demo-workspace",
                             capture_output=True, text=True)
        self.assertEqual(json.loads(out.stdout)["state"], "solution-approved")
        tests = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
                               cwd=target / "demo-workspace" / "pay-api", capture_output=True, text=True)
        self.assertEqual(tests.returncode, 0, tests.stderr)
        ws = target / "demo-workspace"
        self.assertIn("PAY-1: solution-proposed → solution-approved", git(ws, "log", "--format=%s"))
        for args in (["branch", "create", "PAY-1"], ["drift", "PAY-1"]):
            run = subprocess.run([str(ctl), *args, "--json"], cwd=ws, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        again = subprocess.run([str(ROOT / "examples" / "demo" / "setup.sh"), str(target)], capture_output=True, text=True)
        self.assertNotEqual(again.returncode, 0)  # refuses a non-empty folder


class AttachmentTests(TempCase):
    """Source Issue attachments stay out of git; source.md records their hashes (ADR-0011)."""

    def test_source_attachments_stay_out_of_git_and_are_hashed(self):
        w = Workspace(self.tmp)
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", "--source", str(w.source))
        self.assertEqual(w.run("intent", "attachments", "PAY-1")["attachments"], [])
        folder = w.trail() / "attachments"
        (folder / "sheets").mkdir(parents=True)
        (folder / "Master.xlsx").write_bytes(b"PK\x03\x04 master")
        (folder / "sheets" / "rates.csv").write_text("a,b\n")
        result = w.run("intent", "attachments", "PAY-1")
        self.assertEqual([(a["name"], a["size"]) for a in result["attachments"]],
                         [("Master.xlsx", 11), ("sheets/rates.csv", 4)])
        self.assertEqual(result["attachments"][0]["sha256"], hashlib.sha256(b"PK\x03\x04 master").hexdigest())
        self.assertIn("Master.xlsx  11 bytes  sha256 ", result["message"])
        self.assertEqual(git(w.ws, "status", "--porcelain", "--ignored", "--", str(folder)).strip(),
                         "!! .software-factory/intents/PAY-1/attachments/")
        self.assertIn("not found", w.run("intent", "attachments", "PAY-9", ok=False)["error"])

    def test_preflight_warns_until_source_attachments_are_ignored(self):
        w = Workspace(self.tmp)
        gitignore = w.ws / ".gitignore"
        gitignore.write_text(gitignore.read_text().replace(".software-factory/intents/*/attachments/\n", ""))
        checks = by_id(w.run("preflight"))
        self.assertEqual(checks["gitignore-attachments"]["status"], "warn")
        self.assertIn("ADR-0011", checks["gitignore-attachments"]["detail"])
        self.assertEqual(w.run("workspace", "init")["created"], [".gitignore (factory block)"])
        self.assertEqual(by_id(w.run("preflight"))["gitignore-attachments"]["status"], "ok")


class WindowsTests(TempCase):
    """What breaks on Windows: a console that can't encode the output, gate output that isn't UTF-8, a snapshot
    that sees changes Git itself doesn't, and skills checked out as symlink files."""

    def test_output_the_console_cannot_encode_is_replaced_not_a_crash(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", w.impact())
        raw = io.BytesIO()
        console = io.TextIOWrapper(raw, encoding="cp874")  # a Thai Windows console: no '→'
        with contextlib.chdir(w.ws), contextlib.redirect_stdout(console):
            code = main(["intent", "advance", "PAY-1", "analysed"])
        console.flush()
        self.assertEqual(code, 0)
        self.assertEqual(raw.getvalue(), b"PAY-1 ? analysed\n")

    def test_gate_output_that_is_not_utf8_is_recorded(self):
        noisy = [PY, "-c", "import sys; sys.stdout.buffer.write(bytes([0xe0, 0xb8, 0x81, 0xff]) + b' passed')"]
        w = Workspace(self.tmp, test_cmd=noisy)
        w.to_building()
        w.change("src/app.py", "def run():\n    return 2\n")
        result = w.run("gate", "run", "PAY-1")
        test = next(g for r in result["repos"].values() for g in r["gates"] if g["kind"] == "test") \
            if "repos" in result else None
        output = json.dumps(result, ensure_ascii=False)
        self.assertIn("\u0e01\ufffd passed", output if test is None else test["output"])

    def test_a_snapshot_keeps_the_recorded_mode_and_line_endings_of_unchanged_files(self):
        repo = self.tmp / "repo"
        make_repo(repo, {"run.sh": "echo hi\n", "data.json": "{\r\n}\r\n"})
        git(repo, "update-index", "--chmod=+x", "run.sh")
        git(repo, "commit", "--quiet", "-m", "executable")
        git(repo, "config", "core.fileMode", "false")  # as on Windows: the working file has no exec bit
        git(repo, "config", "core.autocrlf", "true")
        self.assertEqual(git(repo, "status", "--porcelain"), "")
        head = git(repo, "rev-parse", "HEAD^{tree}").strip()
        self.assertEqual(gitutil.patch(repo, head, gitutil.snapshot(repo)), "")
        (repo / "new.txt").write_text("new\n")
        self.assertIn("+++ b/new.txt", gitutil.patch(repo, head, gitutil.snapshot(repo)))

    def test_preflight_finds_a_skill_checked_out_as_a_symlink_file(self):
        w = Workspace(self.tmp)
        skills = w.ws / ".claude" / "skills"
        (skills / "factory-intake").mkdir(parents=True)
        (skills / "factory-intake" / "SKILL.md").write_text("---\nname: factory-intake\n---\n")
        self.assertEqual(by_id(w.run("preflight"))["skills"]["status"], "ok")
        (skills / "factory").write_text("../../.agents/skills/factory")  # what Windows makes of a symlink
        check = by_id(w.run("preflight", ok=False))["skills"]
        self.assertEqual(check["status"], "fail")
        self.assertIn(".claude/skills/factory is a file, not a folder", check["detail"])
        self.assertIn("copy", check["fix"])

    def test_preflight_warns_until_office_lock_files_are_ignored(self):
        w = Workspace(self.tmp)
        gitignore = w.ws / ".gitignore"
        gitignore.write_text(gitignore.read_text().replace("~$*\n", ""))
        checks = by_id(w.run("preflight"))
        self.assertEqual(checks["gitignore"]["status"], "ok")
        self.assertEqual(checks["gitignore-office"]["status"], "warn")
        self.assertEqual(w.run("workspace", "init")["created"], [".gitignore (factory block)"])
        self.assertEqual(by_id(w.run("preflight"))["gitignore-office"]["status"], "ok")


class ChoiceLayoutTests(TempCase):
    """v2.4: each option, and the proposal, is its own list item; the helper warns when they run together."""

    def test_unit(self):
        from factoryctl import escalations
        crowded = "1. Which?\n   (a) change the design: fix DT-4 (b) keep it. Proposed (a) because it is small\n"
        self.assertEqual(len(escalations.crowded_options(crowded)), 1)
        listed = "1. Which?\n   - (a) change the design\n   - (b) keep it\n   - Proposed: (a), because (b) costs more\n"
        self.assertEqual(escalations.crowded_options(listed), [])

    def test_a_round_with_options_in_one_paragraph_is_warned_about(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.to_approved()
        w.run("branch", "create", "PAY-1")
        w.run("finding", "add", "PAY-1", "--severity", "blocking", "--source", "code-review", "--text", "gap")
        w.run("finding", "triage", "PAY-1", "F-001", "--verdict", "real", "--route", "intent-gap", "--group", "G1")
        w.escalation("intent-gap", roles="### For PO\n\n1. Refuse a second refund? (a) yes, with 409 (b) no, "
                                         "refund again. Proposed (a) because it is safer\n")
        result = w.run("finding", "escalate", "PAY-1", "--group", "G1", "--ask", "refuse a second refund?")
        self.assertEqual(result["state"], "escalated")
        self.assertIn("round 1 of escalations.md: 1 line run options together", " ".join(result["warnings"]))

    def test_a_listed_round_and_questions_are_not_warned_about(self):
        w = Workspace(self.tmp)
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", "--source", str(w.source))
        w.write("source.md", "story")
        w.write("intent.md", intent_md())
        w.write("readiness.md", READY.replace("OK", "GAP-CLARIFY", 1))
        w.write("questions.md", "# Open questions\n\n## For PO\n\n1. Retry how often? (a) once (b) twice\n")
        result = w.run("intent", "advance", "PAY-1", "needs-enrichment")
        self.assertIn("questions.md: 1 line run options together", " ".join(result.get("warnings", [])))


class TrialFixTests(TempCase):
    """v2.5: fixes from the VR-182 trial, and migrating an Intent started before v2.4."""

    def test_a_semicolon_in_sequence_or_state_text_is_refused(self):
        from factoryctl.trail import semicolon_problems
        seq = "sequenceDiagram\n  TS->>TS: begin; advisory lock\n  A->>B: \"a; b\"\n  %% note: x; y\n  A->>B: ok;\n"
        found = semicolon_problems("design/sequence-x.mmd", seq)
        self.assertEqual(len(found), 1)
        self.assertIn("design/sequence-x.mmd line 2: ';' ends a Mermaid statement", found[0])
        self.assertEqual(semicolon_problems("s", "stateDiagram-v2\n  new --> paid : pay; then settle\n")[0][:9], "s line 2:")
        self.assertEqual(semicolon_problems("f", "flowchart LR\n  A-->B; B-->C\n"), [])  # a flowchart may chain
        self.assertEqual(semicolon_problems("e", 'erDiagram\n  P {\n    int id PK "one; two"\n  }\n'), [])

    def test_plan_check_names_the_line(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.write("design/sequence-retry.mmd", "sequenceDiagram\n  A->>B: retry; then wait\n")
        w.write("solution.md", "# Solution\n\n## Diagrams\n\n| File | Type |\n|---|---|\n| design/sequence-retry.mmd | sequence |\n")
        w.plan()
        error = w.run("plan", "check", "PAY-1", ok=False)["error"]
        self.assertIn("design/sequence-retry.mmd line 2: ';' ends a Mermaid statement", error)

    def test_a_long_ask_is_warned_about(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.run("finding", "add", "PAY-1", "--severity", "blocking", "--source", "code-review", "--text", "gap")
        w.run("finding", "triage", "PAY-1", "F-001", "--verdict", "real", "--route", "intent-gap", "--group", "G1")
        w.escalation("intent-gap")
        result = w.run("finding", "escalate", "PAY-1", "--group", "G1", "--ask", "x" * 130)
        self.assertIn("--ask is 130 characters", " ".join(result["warnings"]))

    def _before_v2_4(self, w: Workspace) -> None:
        """PAY-1 waiting on questions, with a Thai copy of questions.md, as a team kept it before v2.3."""
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('name = "pay"\n', 'name = "pay"\nlanguage = "th"\n', 1))
        git(w.ws, "commit", "--quiet", "-am", "language th")
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", "--source", str(w.source))
        git(w.ws, "switch", "--quiet", "main")
        git(w.ws, "merge", "--quiet", "--ff-only", "feature/PAY-1-retry-payment")
        git(w.ws, "branch", "--quiet", "-D", "feature/PAY-1-retry-payment")
        state_file = w.trail() / "state.json"
        state = json.loads(state_file.read_text())
        state.pop("workspace_branch")
        state["state"] = "needs-enrichment"
        state_file.write_text(json.dumps(state))
        w.write("questions.md", "# Open questions\n\n## For PO\n\n1. Retry how often?\n")
        w.write("questions.th.md", "# คำถาม\n\n## สำหรับ PO\n\n1. retry กี่ครั้ง\n")
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "PAY-1 before v2.4")

    def test_checkout_lists_what_to_tidy_and_migrate_commits_it(self):
        w = Workspace(self.tmp)
        self._before_v2_4(w)
        result = w.run("intent", "checkout", "PAY-1")
        found = result["migration"]
        self.assertEqual(found["language"], "th")
        self.assertEqual(found["copies"], [{"copy": "questions.th.md", "of": "questions.md", "of_exists": True}])
        self.assertEqual(found["people_files"], ["questions.md: the open questions"])
        self.assertIn("questions.th.md: a copy of questions.md in th", result["message"])
        self.assertIn("nothing in its trail has changed", w.run("intent", "migrate", "PAY-1", ok=False)["error"])
        w.write("questions.md", "# Open questions\n\n## For PO\n\n1. retry กี่ครั้ง\n   - (a) ครั้งเดียว\n")
        (w.trail() / "questions.th.md").unlink()
        done = w.run("intent", "migrate", "PAY-1")
        self.assertEqual(done["committed"], ["questions.md", "questions.th.md"])
        self.assertIn("PAY-1: tidied at migration (questions.md, questions.th.md)", git(w.ws, "log", "-1", "--format=%s"))
        self.assertEqual(git(w.ws, "status", "--porcelain", "--", ".software-factory/intents").strip(), "")

    def test_an_intent_on_its_branch_is_not_migrated_again(self):
        w = Workspace(self.tmp)
        w.to_verified()
        result = w.run("intent", "checkout", "PAY-1")
        self.assertNotIn("migration", result)


DFD = ("%% covers: AC-1\nflowchart LR\n    officer[Branch officer]\n    p1((1. Submit request))\n"
       "    d1[(D1 Tasks)]\n    officer -->|request| p1\n    p1 -->|new task| d1\n"
       "    d1 -- open tasks --> p2((\"2. Review\"))\n    p2 -->|decision| officer\n")
STATUS_SYNC = textwrap.dedent("""\
    [sources]
    tracker = "jira"
    jira_reopen_status = "In Progress"

    [sources.jira_status]
    order = ["Backlog", "Requirement Analysis", "Ready for Dev", "In Progress", "CODE REVIEW", "Done"]
    map = { gathered = "Requirement Analysis", verified = "Ready for Dev", solution-approved = "In Progress", in-review = "CODE REVIEW" }
    """)


class DataFlowDiagramTests(TempCase):
    """v2.6: data flow diagrams, checked by plan check and published as the current diagram of each flow."""

    def test_the_dfd_shapes_and_rules(self):
        from factoryctl import dfd
        self.assertEqual(dfd.problems("design/dataflow-task.mmd", DFD), [])
        bad = ("flowchart LR\n  a[A] --> p1((Submit))\n  p1 -->|x| d1[(D1 T)]\n  a -->|y| d1\n  d1 --- a\n"
               "  q{choice} -->|z| p1\n  a & d1 -->|w| p1\n  p1 -->|v| ghost\n")
        found = "\n".join(dfd.problems("f", bad))
        for part in ("f line 2: the flow from a to p1 has no label", "f line 5: write each data flow as a -->|data| b",
                     "f line 6: q has a shape a data flow diagram doesn't use", "f line 7: write one data flow per line",
                     "f: ghost has no shape", "f: the process p1 needs its number",
                     "f line 4: the flow from a (external entity) to d1 (data store) doesn't pass through a process"):
            self.assertIn(part, found)
        self.assertIn("so it is a Mermaid flowchart", dfd.problems("f", "sequenceDiagram\n  A->>B: x\n")[0])
        self.assertIn("has no process", dfd.problems("f", "flowchart LR\n  a[A]\n")[0])

    def test_arrows_are_read_without_a_regex(self):
        """v2.6.1: arrows are matched as strings, so the lint can't be read as an HTML comment filter (#64)."""
        from factoryctl import dfd
        head = "flowchart LR\n  a[A]\n  p1((1. Step))\n"
        for ok in ("a -->|data| p1", "a --> |data| p1", "a -- data --> p1", "a --  more data  --> p1"):
            self.assertEqual(dfd.problems("f", head + "  " + ok + "\n"), [], ok)
        for arrow in ("--!>", "--!>|x|", "-- x --!>"):
            found = dfd.problems("f", head + f"  a {arrow} p1\n")
            self.assertEqual(len(found), 1, arrow)
            self.assertIn("f line 4: can't read '" + arrow, found[0])
        for arrow in ("<-->", "-.->", "-.-", "==>", "===", "---", "~~~", "--o", "--x", "<--"):
            found = dfd.problems("f", head + f"  a {arrow} p1\n")
            self.assertIn(f"write each data flow as a -->|data| b, not {arrow!r}", found[0], arrow)
        self.assertIn("a data flow needs a node at each end", dfd.problems("f", head + "  a -->|data p1\n")[0])
        self.assertIn("has no label", dfd.problems("f", head + "  a --> p1\n")[0])
        self.assertIn("can't read", dfd.problems("f", head + "  a -- da>ta --> p1\n")[0])

    def test_plan_check_reads_a_data_flow_diagram(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.plan()
        w.write("design/dataflow-task.mmd", DFD.replace("p1((1. Submit request))", "p1(Submit request)"))
        w.write("solution.md", "# Solution\n\n" + DIAGRAMS + "| design/dataflow-task.mmd | Data flow | two steps | AC-1 |\n")
        error = w.run("plan", "check", "PAY-1", ok=False)["error"]
        self.assertIn("design/dataflow-task.mmd line 4: p1 has a shape a data flow diagram doesn't use", error)
        w.write("design/dataflow-task.mmd", DFD)
        w.run("plan", "check", "PAY-1")
        w.write("solution.md", "# Solution\n\n" + DIAGRAMS + "| design/dataflow-task.mmd | DFD | two steps | AC-1 |\n")
        self.assertIn("the types are sequence, activity, state, data flow", w.run("plan", "check", "PAY-1", ok=False)["error"])

    def test_the_current_data_flow_diagram_of_each_flow_is_on_the_architecture_page(self):
        w = Workspace(self.tmp)
        record = TechnicalRecordTests()
        record.deliver(w, "PAY-1", {"dataflow-task.mmd": DFD})
        record.publish(w, "PAY-1")
        record.deliver(w, "PAY-2", {"dataflow-task.mmd": DFD.replace("new task", "task v2")})
        record.publish(w, "PAY-2")
        architecture = record.page(w, "architecture.md")
        section = architecture[architecture.index("## Data flow diagrams"):architecture.index("## Architecture decisions")]
        self.assertIn("### task", section)
        self.assertIn("task v2", section)
        self.assertNotIn("|new task|", section)  # one current diagram per flow
        self.assertIn("|new task|", record.page(w, "intents/PAY-1.md"))
        self.assertIn("## Data flow diagrams", record.page(w, "intents/PAY-2.md"))


class StatusSyncTests(TempCase):
    """v2.6, ADR-0013: Status Sync moves a Jira Source Issue's status forward to the status mapped to its state."""

    def verified(self, w: Workspace, iid: str = "PAY-1") -> dict:
        created = w.run("intent", "new", iid, "--kind", "story", "--title", "Retry payment")  # a Jira key
        w.write("source.md", "story", iid)
        w.write("intent.md", intent_md(iid, acs=("AC-1", "AC-2")), iid)
        w.write("readiness.md", READY, iid)
        return created

    def test_the_map_is_checked(self):
        w = Workspace(self.tmp, knowledge=STATUS_SYNC.replace("verified = \"Ready for Dev\"", "verified = \"Backlog\"")
                      .replace("in-review = \"CODE REVIEW\"", "in-review = \"Testing\", escalated = \"Blocked\""))
        error = w.run("config", "check", ok=False)["error"]
        self.assertIn("sources.jira_status.map.verified = 'Backlog' comes before gathered's status", error)
        self.assertIn("sources.jira_status.map.in-review = 'Testing' is not a status in sources.jira_status.order", error)
        self.assertIn("sources.jira_status.map.escalated: escalated can't be mapped", error)
        w = Workspace(self.tmp / "ok", knowledge=STATUS_SYNC)
        w.run("config", "check")

    def test_each_state_change_moves_the_issue_forward_once(self):
        w = Workspace(self.tmp, knowledge=STATUS_SYNC)
        created = self.verified(w)
        self.assertIn("jira: PAY-1 should be 'Requirement Analysis'", created["jira"])
        move = w.run("jira", "plan", "PAY-1", "--current", "Backlog")
        self.assertEqual((move["action"], move["steps"]), ("move", ["Requirement Analysis"]))
        self.assertIn("Moved Backlog → Requirement Analysis", move["comment"])
        w.run("jira", "synced", "PAY-1", "--status", "Requirement Analysis")
        self.assertNotIn("jira", w.run("intent", "attachments", "PAY-1"))
        self.assertIn("should be 'Ready for Dev'", w.run("intent", "advance", "PAY-1", "verified")["jira"])
        self.assertIn("! PAY-1: Jira PAY-1 should be 'Ready for Dev'", w.run("status")["message"])
        self.assertEqual(w.run("jira", "plan", "PAY-1", "--current", "Requirement Analysis")["steps"], ["Ready for Dev"])
        w.run("jira", "synced", "PAY-1", "--status", "Requirement Analysis")  # the transition failed: still pending
        self.assertIn("was 'Requirement Analysis' at the last sync", w.run("status", "PAY-1")["message"])
        self.assertEqual(w.run("jira", "plan", "PAY-1", "--current", "Backlog")["steps"],
                         ["Requirement Analysis", "Ready for Dev"])  # every status in turn, never skipping one
        ahead = w.run("jira", "plan", "PAY-1", "--current", "CODE REVIEW")
        self.assertEqual(ahead["action"], "ahead")  # someone moved it on: nothing moves back
        w.run("jira", "synced", "PAY-1", "--status", "CODE REVIEW")
        self.assertNotIn("Jira", w.run("status")["message"])  # told once
        self.assertEqual(w.run("jira", "plan", "PAY-1", "--current", "Cancelled")["action"], "unknown")
        self.assertEqual(w.run("jira", "plan", "PAY-1", "--current", "CODE REVIEW")["action"], "none")  # it set it

    def test_off_and_markdown_issues_are_never_synced(self):
        w = Workspace(self.tmp)
        self.assertNotIn("jira", self.verified(w))
        self.assertEqual(w.run("jira", "plan", "PAY-1", "--current", "Backlog")["action"], "none")
        w = Workspace(self.tmp / "md", knowledge=STATUS_SYNC)
        w.to_verified()  # a markdown Source Issue
        self.assertEqual(w.run("jira", "plan", "PAY-1", "--current", "Backlog")["action"], "none")
        w.run("jira", "synced", "PAY-1", "--status", "Backlog", ok=False)

    def test_a_split_story_follows_its_least_advanced_child(self):
        w = Workspace(self.tmp, knowledge=STATUS_SYNC)
        self.verified(w)
        w.write("intent.md", intent_md(acs=("AC-1", "AC-2", "AC-3")))
        w.run("intent", "advance", "PAY-1", "verified")
        w.run("jira", "synced", "PAY-1", "--status", "Ready for Dev")
        w.run("intent", "set", "PAY-1", "--complexity", "complicated", "--rule", "multiple-outcomes")
        w.breakdown([("PAY-1.1", "AC-1, AC-2", "–"), ("PAY-1.2", "AC-3", "PAY-1.1")])
        w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved")
        none = w.run("jira", "plan", "PAY-1.1", "--current", "Ready for Dev")
        self.assertEqual((none["action"], none["target"]), ("none", "Requirement Analysis"))  # where it put it

        def at(iid: str, state: str) -> None:
            path = w.trail(iid) / "state.json"
            path.write_text(json.dumps({**json.loads(path.read_text()), "state": state}))
        at("PAY-1.1", "building")
        at("PAY-1.2", "verified")
        self.assertEqual(w.run("jira", "plan", "PAY-1.1", "--current", "Ready for Dev")["action"], "none")
        at("PAY-1.2", "solution-approved")
        self.assertEqual(w.run("jira", "plan", "PAY-1.2", "--current", "Ready for Dev")["steps"], ["In Progress"])


class IntentBranchTests(TempCase):
    """v2.4 (ADR-0012): each Intent's trail lives on its own branch of the workspace."""

    BRANCH = "feature/PAY-1-retry-payment"

    def new(self, w: Workspace, iid: str = "PAY-1", ok: bool = True) -> dict:
        return w.run("intent", "new", iid, "--kind", "story", "--title", "Retry payment", "--source", str(w.source), ok=ok)

    def test_intent_new_starts_the_intent_branch_and_commits_there(self):
        w = Workspace(self.tmp)
        state = self.new(w)
        self.assertEqual(state["workspace_branch"], self.BRANCH)
        self.assertEqual(gitutil.current_branch(w.ws), self.BRANCH)
        self.assertIn("PAY-1: created (gathered)", git(w.ws, "log", "--format=%s", "-1", self.BRANCH))
        self.assertNotIn("PAY-1", git(w.ws, "log", "--format=%s", "main"))

    def test_another_intent_is_refused_until_checked_out(self):
        w = Workspace(self.tmp)
        w.to_verified()
        self.new(w, "PAY-2")
        self.assertEqual(gitutil.current_branch(w.ws), "feature/PAY-2-retry-payment")
        self.assertFalse(w.trail("PAY-1").exists())  # not merged, so not read here
        listed = w.run("status")
        self.assertEqual([e["id"] for e in listed["in_progress"]], ["PAY-1"])
        self.assertIn("In progress on other Intent Branches", listed["message"])
        error = self.new(w, "PAY-1", ok=False)["error"]
        self.assertIn(f"already under way on its Intent Branch '{self.BRANCH}'", error)
        self.assertIn("intent checkout PAY-1", error)
        result = w.run("intent", "checkout", "PAY-1")
        self.assertFalse(result["created"])
        self.assertEqual(gitutil.current_branch(w.ws), self.BRANCH)
        self.assertEqual(w.run("status", "PAY-1")["state"], "verified")

    def test_recording_off_the_intent_branch_is_refused_before_anything_happens(self):
        w = Workspace(self.tmp)
        w.to_verified()
        git(w.ws, "switch", "--quiet", "-c", "elsewhere")
        error = w.run("intent", "set", "PAY-1", "--complexity", "simple", ok=False)["error"]
        self.assertIn(f"not on PAY-1's Intent Branch '{self.BRANCH}'", error)
        self.assertIsNone(json.loads((w.trail() / "state.json").read_text())["complexity"])

    def test_dirty_trail_blocks_switching(self):
        w = Workspace(self.tmp)
        self.new(w)
        w.write("intent.md", "draft")
        error = self.new(w, "PAY-2", ok=False)["error"]
        self.assertIn("uncommitted changes to Intent Trails", error)
        self.assertEqual(gitutil.current_branch(w.ws), self.BRANCH)

    def test_an_intent_from_before_v2_4_gets_its_branch_at_checkout(self):
        w = Workspace(self.tmp)
        w.to_verified()
        git(w.ws, "switch", "--quiet", "main")  # as v2.3 did: the trail on the Base Branch, no workspace_branch
        git(w.ws, "merge", "--quiet", "--ff-only", self.BRANCH)
        git(w.ws, "branch", "--quiet", "-D", self.BRANCH)
        state_file = w.trail() / "state.json"
        state = json.loads(state_file.read_text())
        state.pop("workspace_branch")
        state_file.write_text(json.dumps(state))
        git(w.ws, "commit", "--quiet", "-am", "PAY-1 before v2.4")
        error = w.run("intent", "set", "PAY-1", "--complexity", "simple", ok=False)["error"]
        self.assertIn("started before Intent Branches", error)
        result = w.run("intent", "checkout", "PAY-1")
        self.assertTrue(result["created"])
        self.assertEqual(gitutil.current_branch(w.ws), self.BRANCH)
        self.assertEqual(w.run("status", "PAY-1")["workspace_branch"], self.BRANCH)
        w.run("intent", "set", "PAY-1", "--complexity", "simple")

    def test_handover_in_a_worktree_and_one_branch_per_worktree(self):
        w = Workspace(self.tmp)
        w.to_verified()
        tree = self.tmp / "second"
        error = w.run("intent", "checkout", "PAY-1", "--worktree", str(tree), ok=False)["error"]
        self.assertIn("is open in the worktree", error)
        self.new(w, "PAY-2")
        result = w.run("intent", "checkout", "PAY-1", "--worktree", str(tree))
        self.assertEqual(Path(result["root"]), tree.resolve())
        self.assertEqual(gitutil.current_branch(tree), self.BRANCH)
        self.assertTrue((tree / "pay-api" / "src" / "app.py").exists())  # its own submodules
        listed = w.run("status")["in_progress"]
        self.assertEqual(Path(listed[0]["worktree"]), tree.resolve())

    def test_up_to_date_gate_check_and_base_sha_after_rebase(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.change("src/app.py", "def run():\n    return 2\n")
        other = other_clone(self.tmp, w.remotes["pay-api"])
        (other / "go.mod").write_text("module pay\n\ngo 1.22\n")
        git(other, "commit", "--quiet", "-am", "teammate's change")
        git(other, "push", "--quiet", "origin", "main")
        record = w.run("gate", "run", "PAY-1")
        self.assertFalse(record["checks"]["up-to-date"]["passed"])
        self.assertIn("1 commit behind origin/main", record["checks"]["up-to-date"]["problems"][0])
        api = w.ws / "pay-api"
        git(api, "rebase", "--quiet", "origin/main")
        record = w.run("gate", "run", "PAY-1")
        self.assertTrue(record["passed"], record["checks"])  # go.mod is the teammate's, not this Intent's change
        self.assertEqual(w.run("status", "PAY-1")["repos"]["pay-api"]["base_sha"],
                         git(api, "rev-parse", "origin/main").strip())

    def _published(self, w: Workspace) -> None:
        AcceptAndPublishTests._to_in_review(None, w)
        w.run("verdict", "PAY-1", "accept")
        w.run("pr", "open", "PAY-1")
        api = w.ws / "pay-api"
        git(api, "switch", "--quiet", "main")
        git(api, "merge", "--quiet", "--no-ff", "-m", "merge", self.BRANCH)
        w.run("pr", "status", "PAY-1")
        w.write("delivery.md", "# Delivery Record PAY-1\n")

    def test_publish_and_the_workspace_pr_need_the_base_branch_and_no_unmerged_ledger(self):
        w = Workspace(self.tmp)
        self._published(w)
        w.run("pr", "workspace", "PAY-1", ok=False)  # not published yet
        git(w.ws, "switch", "--quiet", "main")
        (w.ws / "README.md").write_text("a teammate's merge\n")
        git(w.ws, "commit", "--quiet", "-am", "teammate merged")
        git(w.ws, "switch", "--quiet", self.BRANCH)
        error = w.run("publish", "plan", "PAY-1", ok=False)["error"]
        self.assertIn(f"doesn't contain main", error)
        git(w.ws, "rebase", "--quiet", "main")
        # another Intent published to PAY on its branch, not merged yet
        git(w.ws, "switch", "--quiet", "-c", "feature/PAY-9-other", "main")
        ledger = w.ws / ".software-factory" / "technical-record" / "PAY.json"
        ledger.parent.mkdir(parents=True)
        ledger.write_text("{}")
        git(w.ws, "add", str(ledger))
        git(w.ws, "commit", "--quiet", "-m", "PAY-9: Technical Record of PAY planned")
        git(w.ws, "switch", "--quiet", self.BRANCH)
        error = w.run("publish", "plan", "PAY-1", ok=False)["error"]
        self.assertIn("feature/PAY-9-other", error)
        git(w.ws, "branch", "--quiet", "-D", "feature/PAY-9-other")
        self.assertEqual(w.run("publish", "local", "PAY-1")["state"], "published")
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "published files")
        result = w.run("pr", "workspace", "PAY-1")
        self.assertEqual(result["pr"], f"local branch {self.BRANCH} in the workspace (merge into main)")

    def test_a_rebase_that_drops_the_ledger_sets_the_target_back_to_pending(self):
        w = Workspace(self.tmp)
        self._published(w)
        w.run("publish", "local", "PAY-1")
        ledger = w.ws / ".software-factory" / "technical-record" / "PAY.json"
        data = json.loads(ledger.read_text())
        data["current"]["changelog"] = {}  # as if the rebase kept the Base Branch's ledger
        ledger.write_text(json.dumps(data))
        git(w.ws, "commit", "--quiet", "-am", "rebased on the Base Branch's ledger")
        record = w.run("publish", "plan", "PAY-1")
        self.assertEqual(record["targets"]["local:PAY"]["status"], "pending")
        error = w.run("pr", "workspace", "PAY-1", ok=False)["error"]
        self.assertIn("local:PAY", error)
        w.run("publish", "local", "PAY-1")
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "published files")
        w.run("pr", "workspace", "PAY-1")

    def test_child_intents_start_once_the_parents_branch_merges(self):
        w = Workspace(self.tmp)
        w.to_split()
        w.breakdown([("PAY-1.1", "AC-1, AC-2", "–"), ("PAY-1.2", "AC-3", "PAY-1.1")])
        w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved as proposed")
        w.write("intent.md", "child", "PAY-1.1")
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "children's intent.md")
        self.assertIn("merge into main", w.run("pr", "workspace", "PAY-1")["pr"])
        error = w.run("intent", "checkout", "PAY-1.1", ok=False)["error"]
        self.assertIn("starts once PAY-1's breakdown is on the Base Branch", error)
        git(w.ws, "switch", "--quiet", "main")
        git(w.ws, "merge", "--quiet", "--no-ff", "-m", "merge PAY-1", self.BRANCH)
        result = w.run("intent", "checkout", "PAY-1.1")
        self.assertEqual(result["branch"], "feature/PAY-1.1-part-pay-1-1")
        self.assertEqual(w.run("status", "PAY-1.1")["workspace_branch"], "feature/PAY-1.1-part-pay-1-1")


class UnitTests(unittest.TestCase):
    def test_er_diagrams_are_read_as_entities_and_their_attributes(self):
        from factoryctl import erd, mapping
        text = ('---\ntitle: PAY\n---\n%% the tables\nerDiagram\n  direction LR\n'
                '  PAYMENT ||--o{ REFUND : "refunded by"\n  CAR one or more to zero or one PERSON : drives\n'
                '  PAYMENT {\n    bigint id PK "the payment"\n    varchar(20) ref UK,FK "null: until booked"\n  }\n'
                '  LEDGER["Ledger entry"] { text entry }\n  AUDIT {}\n  style PAYMENT fill:#fff\n')
        self.assertEqual(erd.parse(text), {"PAYMENT": ["id", "ref"], "REFUND": [], "CAR": [], "PERSON": [],
                                           "LEDGER": ["entry"], "AUDIT": []})
        self.assertIsNone(erd.parse("flowchart LR\n  a --> b\n"))
        self.assertEqual(erd.columns({"Payment": ["ID"]}), {"payment": {"id"}})
        table = "Notes.\n\n| Field | Column | Rule | AC |\n|---|---|---|---|\n| `a` | `T.a` | x \\| y | AC-1 |\n| `b` | `T.b` |\n"
        self.assertEqual(mapping.rows(table), [{"field": "a", "column": "T.a", "rule": "x \\| y", "ac": "AC-1"},
                                               {"field": "b", "column": "T.b", "rule": "", "ac": ""}])
        self.assertEqual(mapping.render(table, with_ac=False),
                         "| Field | Column | Rule |\n|---|---|---|\n| `a` | `T.a` | x \\| y |\n| `b` | `T.b` | |")
        self.assertIsNone(mapping.rows("| Name | Column |\n|---|---|\n"))

    def test_globs(self):
        self.assertTrue(glob_to_regex("src/**").match("src/a/b.py"))
        self.assertTrue(glob_to_regex("**/*.py").match("a.py"))
        self.assertFalse(glob_to_regex("src/*.py").match("src/a/b.py"))

    def test_openapi_paths_are_sliced_from_yaml_and_json(self):
        spec = openapi.parse(SPEC_V2 + "  # trailing comment\n", "openapi.yaml")
        self.assertEqual(list(spec.paths), ["/payments", "/payments/{id}"])
        self.assertEqual(spec.paths["/payments"].methods["get"], "get:\n  summary: list")
        self.assertEqual(spec.paths["/payments/{id}"].text, "'/payments/{id}':\n  get:\n    summary: one")
        self.assertIsNone(openapi.parse("openapi: 3.0.0\npaths: {'/a': {}}\n", "x.yaml").paths)  # flow style
        self.assertIsNone(openapi.parse("syntax = 'proto3';", "api.proto").paths)
        doc = openapi.parse(json.dumps({"paths": {"/a": {"get": {"summary": "x"}, "parameters": []}}}), "a.json")
        self.assertEqual(list(doc.paths["/a"].methods), ["get"])
        changes = openapi.diff(openapi.parse(SPEC_V1, "a.yaml"), spec)
        self.assertEqual([(c.method, c.path, c.kind) for c in changes],
                         [("get", "/payments", "added"), ("get", "/payments/{id}", "added")])
        self.assertEqual(openapi.slugs(["/a-b", "/a/b", "/"])["/"], "root")
        self.assertNotEqual(openapi.slugs(["/a-b", "/a/b"])["/a-b"], openapi.slugs(["/a-b", "/a/b"])["/a/b"])

    def test_markdown_becomes_the_html_the_atlassian_mcp_takes(self):
        out = mdhtml.render("> [!WARNING] Removed by `PAY-2`.\n\n## A <b>\n\n- one [x](tr:PAY|er)\n  - two\n\n"
                            "| a | b |\n|---|---|\n| 1 \\| 2 | snake_case_name |\n\n:::expand Spec\n```yaml\na: 1\n```\n:::\n",
                            link=lambda href, label: f"[{href}]{label}")
        self.assertIn('<div data-type="panel-warning"><p>Removed by <code>PAY-2</code>.</p></div>', out)
        self.assertIn("<h2>A &lt;b&gt;</h2>", out)
        self.assertIn("<ul><li><p>one [tr:PAY|er]x</p><ul><li><p>two</p></li></ul></li></ul>", out)
        self.assertIn("<td><p>1 | 2</p></td><td><p>snake_case_name</p></td>", out)
        self.assertIn('<details><summary>Spec</summary><pre><code class="language-yaml">a: 1</code></pre></details>', out)
        # v2.7.1: a Technical Record link stays whole in a table cell, and a list right after a line is a list
        row = f"| 2026-12-02 | {techrecord.link('PAY', 'intent:PAY-1', 'PAY-1')} | Retry | [PR](https://x/1) |"
        out = mdhtml.render(f"| Date | Intent | Delivery | Pull requests |\n|---|---|---|---|\n{row}\n",
                            link=lambda href, label: f"[{href}]{label}")
        self.assertIn("<td><p>[tr:PAY/intent:PAY-1]PAY-1</p></td><td><p>Retry</p></td><td><p>[https://x/1]PR</p></td>", out)
        self.assertEqual([m.groups() for m in techrecord.LINK_RE.finditer("[a](tr:PAY/api:x:/p) [b](tr:PAY|er)")],
                         [("PAY", "api:x:/p"), ("PAY", "er")])  # the form before v2.7.1 is still read
        self.assertEqual(mdhtml.render("**Rejected.**\n- one\n- two\n"),
                         "<p><strong>Rejected.</strong></p><ul><li><p>one</p></li><li><p>two</p></li></ul>")
        self.assertEqual(mdhtml.render("Steps:\n1. one\n2. two\n"),
                         "<p>Steps:</p><ol start=\"1\"><li><p>one</p></li><li><p>two</p></li></ol>")
        self.assertEqual(mdhtml.render("A line that wraps at\n12. and goes on\n"), "<p>A line that wraps at 12. and goes on</p>")

    def test_status_counts_open_questions_per_role(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        w = Workspace(Path(tmp.name))
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", "--source", str(w.source))
        w.write("source.md", "story")
        w.write("readiness.md", READY.replace("| 7 | Business rules & validation | OK |", "| 7 | Business rules & validation | GAP-BLOCKER |"))
        w.write("questions.md", "# Open questions\n\n## For PO\n\n1. **[BLOCKER · DoR 7]** a?\n   (a) x\n2. b?\n\n## For BA\n\n## For QA\n\n1. c?\n")
        w.run("intent", "advance", "PAY-1", "needs-enrichment")
        self.assertEqual(w.run("status", "PAY-1")["waiting_on"], "answers from PO (2), QA (1), see questions.md")

    def test_status_names_a_wait_for_every_state(self):
        from factoryctl.trail import STATES, WAITING, waiting_on
        self.assertEqual(set(WAITING), set(STATES))
        for state in STATES:
            self.assertTrue(waiting_on(None, {"state": state}), state)

    def test_readiness_needs_a_table(self):
        self.assertTrue(readiness_problems("no table"))
        self.assertEqual(readiness_problems(READY), [])


REOPEN = ("--by", "Audit, Somchai", "--reason", "the synchronous callback breaks TG-12",
          "--decision", "solution.md: Approach")


def history(n: int = 1, what: str = "revised") -> str:
    """A '## Change history' section with the row for Reopen n."""
    return ("\n## Change history\n\n| Reopen | Date | Reported by | Reason | What changed in this file |\n"
            f"|---|---|---|---|---|\n| {n} | 2026-12-02 | Audit, Somchai | breaks TG-12 | {what} |\n")


class ReopenTests(TempCase):
    """Reopen (ADR-0007): a merged or published Intent goes back to design when a technical decision proves wrong."""

    def to_published(self, w: Workspace, design: dict[str, str] | None = None, defer: bool = False) -> None:
        w.to_building()
        w.change("src/app.py", "def run():\n    return 2\n")
        if defer:  # a lens found something outside this Intent, offered to the PO as Deferred Work
            fid = w.run("finding", "add", "PAY-1", "--severity", "advisory", "--source", "code-review",
                        "--text", "no metric on retries")["id"]
            w.run("finding", "triage", "PAY-1", fid, "--verdict", "real", "--route", "defer", "--group", "metrics",
                  "--title", "Count payment retries", "--app", "PAY", "--ac", "retries are counted",
                  "--evidence", "pay-api/src/app.py:1")
        w.run("gate", "run", "PAY-1")
        w.write("review.md", "# Review Pack\n")
        w.run("intent", "advance", "PAY-1", "in-review")
        w.run("verdict", "PAY-1", "accept")
        w.run("pr", "open", "PAY-1")
        api = w.ws / "pay-api"
        git(api, "switch", "--quiet", "main")
        git(api, "merge", "--quiet", "--no-ff", "-m", "merge", "feature/PAY-1-retry-payment")
        git(api, "push", "--quiet", "origin", "main")
        w.run("pr", "status", "PAY-1")
        w.write("delivery.md", "# Delivery Record PAY-1\n")
        for name, text in (design or {}).items():
            w.write(f"design/{name}", text)
        self.assertEqual(w.run("publish", "local", "PAY-1")["state"], "published")

    def test_reopen_sends_a_published_intent_back_to_design_and_keeps_the_delivery(self):
        w = Workspace(self.tmp)
        self.to_published(w)
        state = w.run("intent", "reopen", "PAY-1", *REOPEN)
        self.assertEqual(state["state"], "analysed")
        reopen = state["reopens"][0]
        self.assertEqual((reopen["n"], reopen["reported_by"], reopen["reason"], reopen["decision"]),
                         (1, "Audit, Somchai", "the synchronous callback breaks TG-12", "solution.md: Approach"))
        self.assertEqual(reopen["reopened_by"], git(w.ws, "config", "user.name").strip())
        delivery = state["deliveries"][0]
        self.assertEqual(delivery["verdict"]["result"], "accept")
        self.assertIn("merged into main", delivery["repos"]["pay-api"]["pr"])
        self.assertTrue(delivery["published_at"])
        self.assertEqual(delivery["last_gate_round"], 1)
        for key in ("plan_fingerprint", "content_fingerprint", "verdict", "last_review", "review_depth"):
            self.assertFalse(state.get(key), key)
        self.assertEqual((state["repos"], state["review_rounds"], state["repair_rounds"], state["rejections"]), ({}, 0, 0, 0))
        targets = json.loads((w.trail() / "publish.json").read_text())["targets"]
        self.assertEqual({t["status"] for t in targets.values()}, {"pending"})
        self.assertEqual(git(w.ws, "log", "-1", "--format=%s").strip(), "PAY-1: reopen 1 (published → analysed)")

    def test_reopen_is_refused_before_merge_for_a_parent_and_without_its_reasons(self):
        w = Workspace(self.tmp)
        w.to_building()
        self.assertIn("only a merged or published Intent", w.run("intent", "reopen", "PAY-1", *REOPEN, ok=False)["error"])
        self.assertIn("needs --reason, --decision",
                      w.run("intent", "reopen", "PAY-1", "--by", "UAT", ok=False)["error"])
        state_file = w.trail() / "state.json"
        state = json.loads(state_file.read_text())
        state["state"] = "merged"
        state_file.write_text(json.dumps(state))
        self.assertEqual(w.run("intent", "reopen", "PAY-1", *REOPEN)["state"], "analysed")  # merged, not yet published

    def test_reopening_a_child_reopens_its_published_parent(self):
        w = Workspace(self.tmp)
        w.to_split()
        w.breakdown([("PAY-1.1", "AC-1, AC-2", ""), ("PAY-1.2", "AC-3", "PAY-1.1")])
        w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved")
        sha = git(w.ws / "pay-api", "rev-parse", "HEAD").strip()
        for iid in ("PAY-1.1", "PAY-1.2"):
            w.child(iid)
            state_file = w.trail(iid) / "state.json"
            state = json.loads(state_file.read_text())  # as if the child had run the whole loop
            state.update(state="merged", repos={"pay-api": {"branch": "main", "base_branch": "main", "base_sha": sha}})
            state_file.write_text(json.dumps(state))
            w.write("delivery.md", f"# Delivery Record {iid}\n", iid)
            w.run("publish", "local", iid)
        self.assertEqual(w.run("status", "PAY-1")["state"], "published")
        w.merge()  # PAY-1.2's branch, with the parent's rollup
        self.assertIn("reopen the Child Intent", w.run("intent", "reopen", "PAY-1", *REOPEN, ok=False)["error"])
        w.run("intent", "reopen", "PAY-1.1", *REOPEN)
        self.assertEqual(w.run("status", "PAY-1")["state"], "broken-down")

    def redesign(self, w: Workspace, n: int = 1) -> None:
        """Design after Reopen n: re-read the code, revise the solution, review and approve it again."""
        self.reopen_section(w, n)
        w.plan(tasks=[task(1, status="done"), task(2, status="done" if n > 1 else "todo")]
               + ([task(3)] if n > 1 else []))
        w.write("impact.md", w.impact() + history(n))
        design = w.trail() / "design"
        listed = "".join(f"| design/{p.name} | sequence |\n" for p in sorted(design.glob("*.mmd"))) if design.is_dir() else ""
        diagrams = f"\n## Diagrams\n\n| File | Type |\n|---|---|\n{listed}" if listed else ""
        w.write("solution.md", f"solution, revised for reopen {n}\n{diagrams}" + history(n))
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.review("pass")
        (w.trail() / "tech-review.md").write_text((w.trail() / "tech-review.md").read_text() + history(n))
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")

    def test_a_reopened_cycle_builds_on_its_own_branch(self):
        w = Workspace(self.tmp)
        self.to_published(w)
        w.run("intent", "reopen", "PAY-1", *REOPEN)
        self.redesign(w)
        self.assertEqual(w.run("branch", "create", "PAY-1")["branch"], "feature/PAY-1-retry-payment-r1")
        w.change("src/app.py", "def run():\n    return 3\n")
        result = w.run("gate", "run", "PAY-1")
        self.assertTrue(result["passed"], result["checks"])
        self.assertEqual(result["round"], 2)  # gate rounds go on counting, so round 1 stays on file

    def test_the_dev_approves_a_reopened_solution_even_without_confirm_solution(self):
        w = Workspace(self.tmp)
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace("max_review_rounds = 2", "max_review_rounds = 2\nconfirm_solution = false"))
        self.to_published(w)  # its first solution was approved by design alone
        w.run("intent", "reopen", "PAY-1", *REOPEN)
        self.reopen_section(w)
        w.plan(tasks=[task(1, status="done"), task(2)])
        w.write("solution.md", "solution, revised for reopen 1\n" + history())
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.review("pass")
        (w.trail() / "tech-review.md").write_text((w.trail() / "tech-review.md").read_text() + history())
        self.assertEqual(w.run("status", "PAY-1")["waiting_on"], "DEV approval of solution.md")
        self.assertIn("reopened", w.run("intent", "advance", "PAY-1", "solution-approved", ok=False)["error"])
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")

    def test_each_document_changed_after_a_reopen_records_it_in_its_change_history(self):
        w = Workspace(self.tmp)
        self.to_published(w)
        w.run("intent", "reopen", "PAY-1", *REOPEN)
        w.write("solution.md", "solution, revised\n")
        w.write("design/decisions.md", "# Decisions\n\nCall back asynchronously.\n")
        error = w.run("intent", "advance", "PAY-1", "solution-proposed", ok=False)["error"]
        for name in ("solution.md", "design/decisions.md"):
            self.assertIn(f"{name} changed after Reopen 1 but has no row for it under '## Change history'", error)
        self.assertNotIn("readiness.md", error)  # unchanged since the reopen: nothing to record
        w.write("solution.md", "solution, revised\n" + history(what="async callback"))
        w.write("design/decisions.md", "# Decisions\n\nCall back asynchronously.\n" + history(n=2))
        self.reopen_section(w)
        w.plan(tasks=[task(1, status="done"), task(2)])
        self.assertIn("design/decisions.md", w.run("intent", "advance", "PAY-1", "solution-proposed", ok=False)["error"])
        w.write("design/decisions.md", "# Decisions\n\nCall back asynchronously.\n" + history())
        w.run("intent", "advance", "PAY-1", "solution-proposed")

    def test_republishing_replaces_the_items_and_adds_a_reopen_line_to_the_change_log(self):
        w = Workspace(self.tmp)
        self.to_published(w, {"sequence-retry.mmd": "sequenceDiagram\n  A->>B: sync callback\n"})
        w.run("intent", "reopen", "PAY-1", *REOPEN)
        w.write("design/sequence-retry.mmd", "sequenceDiagram\n  A-->>B: async callback\n")
        self.redesign(w)
        w.run("branch", "create", "PAY-1")
        w.change("src/app.py", "def run():\n    return 3\n")
        w.run("gate", "run", "PAY-1")
        w.write("review.md", "# Review Pack, reopen 1\n" + history())
        w.run("intent", "advance", "PAY-1", "in-review")
        w.run("verdict", "PAY-1", "accept")
        w.run("pr", "open", "PAY-1")
        api = w.ws / "pay-api"
        git(api, "switch", "--quiet", "main")
        git(api, "merge", "--quiet", "--no-ff", "-m", "merge", "feature/PAY-1-retry-payment-r1")
        git(api, "push", "--quiet", "origin", "main")
        w.run("pr", "status", "PAY-1")
        w.write("delivery.md", "# Delivery Record PAY-1, reopen 1\n")
        self.assertIn("delivery.md changed after Reopen 1", w.run("publish", "local", "PAY-1", ok=False)["error"])
        w.write("delivery.md", "# Delivery Record PAY-1, reopen 1\n" + history())
        self.assertEqual(w.run("publish", "local", "PAY-1")["state"], "published")
        intent = (w.ws / "published" / "PAY" / "intents" / "PAY-1.md").read_text()
        self.assertIn("async callback", intent)
        self.assertNotIn("A->>B: sync callback", intent)  # the Intent's page shows its current design
        self.assertIn("**Reopen 1**", intent)
        self.assertIn("the synchronous callback breaks TG-12", intent)
        architecture = (w.ws / "published" / "PAY" / "architecture.md").read_text()
        log = [ln for ln in architecture.splitlines() if "| [PAY-1](intents/PAY-1.md) |" in ln]
        self.assertEqual(len(log), 2, log)
        self.assertIn("feature/PAY-1-retry-payment merged", log[0])
        self.assertIn("Retry payment (reopen 1: the synchronous callback breaks TG-12) | feature/PAY-1-retry-payment-r1 merged",
                      log[1])
        w.run("intent", "reopen", "PAY-1", *REOPEN)
        self.redesign(w, n=2)
        self.assertEqual(w.run("branch", "create", "PAY-1")["branch"], "feature/PAY-1-retry-payment-r2")

    def test_an_intent_waits_while_the_one_it_depends_on_is_reopened(self):
        w = Workspace(self.tmp)
        w.to_split()
        w.breakdown([("PAY-1.1", "AC-1, AC-2", ""), ("PAY-1.2", "AC-3", "PAY-1.1")])
        w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved")
        w.child("PAY-1.1")
        state_file = w.trail("PAY-1.1") / "state.json"
        state = json.loads(state_file.read_text())  # as if PAY-1.1 had merged
        state.update(state="merged", repos={"pay-api": {"branch": "main", "base_branch": "main",
                                                        "base_sha": git(w.ws / "pay-api", "rev-parse", "HEAD").strip()}})
        state_file.write_text(json.dumps(state))
        w.child("PAY-1.2")
        w.write("intent.md", intent_md("PAY-1.2", parent="PAY-1"), "PAY-1.2")
        w.write("readiness.md", READY, "PAY-1.2")
        w.run("intent", "advance", "PAY-1.2", "verified")
        w.to_approved("PAY-1.2")
        w.run("intent", "reopen", "PAY-1.1", *REOPEN)  # on a new branch, from PAY-1.1 as it merged
        self.assertEqual(gitutil.current_branch(w.ws), "feature/PAY-1.1-part-pay-1-1-r1")
        w.run("intent", "checkout", "PAY-1.2")
        self.assertIn("PAY-1.1 (reopened on feature/PAY-1.1-part-pay-1-1-r1)",
                      w.run("branch", "create", "PAY-1.2", ok=False)["error"])

    def test_config_accepts_a_reopen_status_for_jira(self):
        w = Workspace(self.tmp, knowledge='[sources]\njira_reopen_status = "In Progress"')
        w.run("config", "check")
        w = Workspace(self.tmp / "bad", knowledge="[sources]\njira_reopen_status = 3")
        self.assertIn("sources.jira_reopen_status", w.run("config", "check", ok=False)["error"])

    def test_status_and_findings_show_the_cycle(self):
        w = Workspace(self.tmp)
        self.to_published(w, defer=True)
        self.assertIn("Count payment retries", (w.trail() / "delivery.md").read_text())
        w.run("intent", "reopen", "PAY-1", *REOPEN)
        self.assertEqual(w.run("status", "PAY-1")["waiting_on"],
                         "design (reopen 1: the synchronous callback breaks TG-12)")
        self.redesign(w)
        w.run("branch", "create", "PAY-1")
        added = w.run("finding", "add", "PAY-1", "--severity", "advisory", "--source", "code-review", "--text", "a nit")
        cycles = {f["id"]: f["cycle"] for f in w.run("finding", "list", "PAY-1")["findings"]}
        self.assertEqual(cycles, {"F-001": 0, added["id"]: 1})
        w.change("src/app.py", "def run():\n    return 3\n")
        w.run("gate", "run", "PAY-1")
        w.write("review.md", "# Review Pack, reopen 1\n" + history())
        w.run("intent", "advance", "PAY-1", "in-review")
        w.run("verdict", "PAY-1", "accept")
        w.run("pr", "open", "PAY-1")
        api = w.ws / "pay-api"
        git(api, "switch", "--quiet", "main")
        git(api, "merge", "--quiet", "--no-ff", "-m", "merge", "feature/PAY-1-retry-payment-r1")
        w.run("pr", "status", "PAY-1")
        w.write("delivery.md", "# Delivery Record PAY-1, reopen 1\n" + history())
        w.run("publish", "plan", "PAY-1")
        record = (w.trail() / "delivery.md").read_text()
        self.assertNotIn("Count payment retries", record)  # offered with the first delivery already
        self.assertIn("None.", record)

    def test_a_change_history_table_is_not_read_as_breakdown_or_readiness_rows(self):
        w = Workspace(self.tmp)
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", "--source", str(w.source))
        w.write("source.md", "story")
        w.write("intent.md", intent_md(acs=("AC-1", "AC-2", "AC-3")))
        w.write("readiness.md", READY + history(what="GAP-BLOCKER wording fixed"))
        w.run("intent", "advance", "PAY-1", "verified")
        w.run("intent", "set", "PAY-1", "--complexity", "complicated", "--rule", "multiple-outcomes")
        w.breakdown([("PAY-1.1", "AC-1, AC-2", ""), ("PAY-1.2", "AC-3", "PAY-1.1")])
        (w.trail() / "breakdown.md").write_text((w.trail() / "breakdown.md").read_text() + history())
        w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved")

    def reopen_section(self, w: Workspace, n: int = 1) -> None:
        """What /factory writes after intent reopen: the Reopen section of intent.md, and its row."""
        text = (w.trail() / "intent.md").read_text()
        w.write("intent.md", text + f"\n## Reopen {n}\n\nWhat is wrong: the synchronous callback breaks TG-12.\n" + history(n))

    def test_design_cannot_move_on_without_the_reopen_section_and_new_work(self):
        w = Workspace(self.tmp)
        self.to_published(w)
        w.plan(tasks=[task(1, status="done")])  # as build left it
        w.run("intent", "reopen", "PAY-1", *REOPEN)
        error = w.run("intent", "advance", "PAY-1", "solution-proposed", ok=False)["error"]
        self.assertIn("intent.md has no '## Reopen 1' section", error)
        self.assertIn("plan.json has no Development Task still 'todo'", error)
        self.reopen_section(w)
        w.plan(tasks=[task(1, status="done"), task(2)])
        w.write("solution.md", "solution, revised\n" + history())
        w.run("intent", "advance", "PAY-1", "solution-proposed")

    def test_a_second_reopen_from_merged_has_no_publish_date(self):
        w = Workspace(self.tmp)
        self.to_published(w)
        w.run("intent", "reopen", "PAY-1", *REOPEN)
        state_file = w.trail() / "state.json"
        state = json.loads(state_file.read_text())
        state["state"] = "merged"  # as if the corrected cycle had merged and not yet published
        state_file.write_text(json.dumps(state))
        deliveries = w.run("intent", "reopen", "PAY-1", *REOPEN)["deliveries"]
        self.assertTrue(deliveries[0]["published_at"])
        self.assertIsNone(deliveries[1]["published_at"])

    def test_republishing_leaves_what_this_cycle_did_not_change_and_publishes_no_change_history(self):
        w = Workspace(self.tmp)
        self.to_published(w, {"component-PAY.mmd": "flowchart LR\n  api --> bank\n",
                              "decisions.md": "# Decisions\n\nDerive on read.\n"})
        ledger_file = w.ws / ".software-factory" / "technical-record" / "PAY.json"
        ledger = json.loads(ledger_file.read_text())  # as if PAY-2 had changed the component diagram since
        ledger["current"]["component"].update(intent="PAY-2", text="flowchart LR\n  api --> ledger %% PAY-2, merged later")
        ledger_file.write_text(json.dumps(ledger))
        w.run("intent", "reopen", "PAY-1", *REOPEN)
        w.write("design/decisions.md", "# Decisions\n\nStore it.\n" + history())
        state_file = w.trail() / "state.json"
        state = json.loads(state_file.read_text())  # as if the corrected cycle had run to merge
        state.update(state="merged", repos={"pay-api": {"branch": "b-r1", "base_branch": "main", "base_sha": "x",
                                                        "pr": "b-r1 merged into main in pay-api"}})
        state_file.write_text(json.dumps(state))
        w.write("delivery.md", "# Delivery Record PAY-1, reopen 1\n" + history())
        w.run("publish", "local", "PAY-1")
        text = (w.ws / "published" / "PAY" / "architecture.md").read_text()
        self.assertIn("PAY-2, merged later", text)  # the diagram this cycle didn't touch isn't overwritten
        self.assertIn("Store it.", text)
        self.assertNotIn("Change history", text)
        self.assertNotIn("Change history", (w.ws / "published" / "PAY" / "intents" / "PAY-1.md").read_text())
        self.assertNotIn("Change history", (w.ws / "stories" / "PAY-1.delivery.md").read_text())


class HousekeepingTests(TempCase):
    """v2.7, ADR-0014: Housekeeping archives older published Intents and deletes merged Intent Branches here."""

    def published(self, keep: int = 0) -> Workspace:
        """PAY-1 published, its Intent Branch merged into main, and the workspace on main."""
        w = Workspace(self.tmp)
        ReopenTests.to_published(self, w)
        w.merge()
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text() + f"\n[housekeeping]\nkeep_published = {keep}\n")
        return w

    def test_a_dry_run_lists_and_changes_nothing(self):
        w = self.published()
        result = w.run("housekeeping")
        self.assertFalse(result["applied"])
        self.assertEqual([g["group"] for g in result["archive"]["archive"]], ["PAY-1"])
        local = {(b["where"], b["branch"]) for b in result["branches"] if b["local"]}
        self.assertEqual(local, {("workspace", "feature/PAY-1-retry-payment"), ("pay-api", "feature/PAY-1-retry-payment")})
        self.assertIn("dry run: nothing changed", result["message"])
        self.assertTrue((w.trail() / "state.json").exists())
        self.assertTrue(gitutil.branch_exists(w.ws, "feature/PAY-1-retry-payment"))
        self.assertEqual(git(w.ws, "branch", "--list", "chore/*").strip(), "")

    def test_apply_archives_on_its_own_branch_and_deletes_merged_local_branches(self):
        w = self.published()
        main_before = git(w.ws, "rev-parse", "main").strip()
        result = w.run("housekeeping", "--apply")
        branch = result["archived"]["branch"]
        self.assertTrue(branch.startswith("chore/housekeeping-"))
        self.assertIn("merge into main", result["archived"]["pr"])
        self.assertEqual(git(w.ws, "rev-parse", "main").strip(), main_before)  # the checkout never switched
        self.assertEqual(gitutil.current_branch(w.ws), "main")
        self.assertEqual(git(w.ws, "log", "-1", "--format=%s", branch).strip(), "chore: housekeeping")
        moved = git(w.ws, "diff", "--name-status", "-M", "main", branch)
        self.assertIn(".software-factory/intents/_archive/PAY-1/state.json", moved)
        self.assertTrue(all(line.startswith("R100") for line in moved.splitlines()), moved)  # moved, not changed
        self.assertFalse(gitutil.branch_exists(w.ws, "feature/PAY-1-retry-payment"))
        self.assertFalse(gitutil.branch_exists(w.ws / "pay-api", "feature/PAY-1-retry-payment"))
        log = (w.ws / ".software-factory" / "cache" / "housekeeping.log").read_text()
        self.assertIn("deleted local branch\tpay-api\tfeature/PAY-1-retry-payment\t", log)
        # until its branch merges, a new run waits for it
        again = w.run("housekeeping")
        self.assertIn(f"{branch} isn't merged into main yet", again["archive"]["blocked"])
        self.assertIn("isn't merged into main yet", again["message"])

    def test_after_the_merge_status_hides_it_and_every_lookup_finds_it(self):
        w = self.published()
        (w.trail() / "attachments").mkdir()
        (w.trail() / "attachments" / "brs.xlsx").write_bytes(b"xlsx")
        branch = w.run("housekeeping", "--apply")["archived"]["branch"]
        git(w.ws, "merge", "--quiet", branch)
        archive = w.ws / ".software-factory" / "intents" / "_archive" / "PAY-1"
        self.assertTrue((archive / "state.json").exists())
        status = w.run("status")
        self.assertEqual(status["intents"], [])
        self.assertIn("1 archived by Housekeeping (status --all lists them)", status["message"])
        self.assertIn("(archived)", w.run("status", "--all")["message"])
        self.assertEqual(w.run("status", "PAY-1")["state"], "published")
        # git moved the trail; the attachments, out of git, follow on the next run
        result = w.run("housekeeping")
        self.assertEqual([m["id"] for m in result["attachments"]], ["PAY-1"])
        result = w.run("housekeeping", "--apply")
        self.assertTrue((archive / "attachments" / "brs.xlsx").exists())
        self.assertFalse((w.ws / ".software-factory" / "intents" / "PAY-1").exists())
        self.assertIn((branch, True), {(b["branch"], b["local"]) for b in result["branches"]})  # its own, merged
        self.assertFalse(gitutil.branch_exists(w.ws, branch))
        self.assertNotIn("archived", result)

    def test_reopen_brings_an_archived_intent_back_first(self):
        w = self.published()
        git(w.ws, "merge", "--quiet", w.run("housekeeping", "--apply")["archived"]["branch"])
        state = w.run("intent", "reopen", "PAY-1", *REOPEN)
        self.assertEqual(state["state"], "analysed")
        self.assertTrue((w.trail() / "state.json").exists())
        self.assertFalse((w.ws / ".software-factory" / "intents" / "_archive" / "PAY-1").exists())
        subjects = git(w.ws, "log", "-3", "--format=%s").splitlines()
        self.assertIn("PAY-1: back from the archive (PAY-1)", subjects)
        self.assertEqual(gitutil.current_branch(w.ws), "feature/PAY-1-retry-payment-r1")
        self.assertEqual(git(w.ws, "status", "--porcelain", "--", ".software-factory/intents").strip(), "")

    def test_branches_it_cannot_delete_are_skipped_with_the_reason(self):
        w = self.published(keep=5)
        git(w.ws, "switch", "--quiet", "feature/PAY-1-retry-payment")
        api = w.ws / "pay-api"
        git(api, "switch", "--quiet", "feature/PAY-1-retry-payment")
        git(api, "switch", "--quiet", "main")
        (api / "late.txt").write_text("late\n")
        git(api, "switch", "--quiet", "feature/PAY-1-retry-payment")
        git(api, "add", "-A")
        git(api, "commit", "--quiet", "-m", "after the merge")
        git(api, "switch", "--quiet", "main")
        result = w.run("housekeeping", "--apply")
        reasons = {b["where"]: b["reason"] for b in result["branches"]}
        self.assertIn("checked out in workspace", reasons["workspace"])
        self.assertIn("isn't merged into main", reasons["pay-api"])
        self.assertTrue(gitutil.branch_exists(api, "feature/PAY-1-retry-payment"))
        self.assertEqual(result["archive"]["kept"], ["PAY-1"])
        self.assertNotIn("archived", result)

    def test_groups_move_together_and_only_once_all_are_published(self):
        from factoryctl import housekeeping

        def st(iid, state, at="", parent=None, children=()):
            return {"id": iid, "state": state, "parent": parent, "children": list(children),
                    "history": [{"to": "published", "at": at}] if at else []}
        states = {s["id"]: s for s in (
            st("A-1", "published", "2026-12-01", children=("A-1.1", "A-1.2")),
            st("A-1.1", "published", "2026-12-01", "A-1"), st("A-1.2", "published", "2026-12-09", "A-1"),
            st("B-1", "published", "2026-12-05"), st("C-1", "published", "2026-12-02"),
            st("D-1", "broken-down", children=("D-1.1", "D-1.2")),
            st("D-1.1", "published", "2026-11-01", "D-1"), st("D-1.2", "in-review", parent="D-1"))}
        self.assertEqual(housekeeping.groups(states)["A-1"], ["A-1", "A-1.1", "A-1.2"])
        w = Workspace(self.tmp)
        cfg = cfgmod.load(w.ws)
        cfg.data["housekeeping"]["keep_published"] = 1
        with mock.patch.object(housekeeping, "_states_at", return_value=(states, set())):
            plan = housekeeping._archive_plan(cfg, "main")
        self.assertEqual(plan["kept"], ["A-1"])  # newest by its last child: 2026-12-09
        self.assertEqual([g["group"] for g in plan["archive"]], ["B-1", "C-1"])
        self.assertEqual(plan["waiting"], [{"group": "D-1", "ids": ["D-1", "D-1.1", "D-1.2"],
                                            "waiting_on": ["D-1 (broken-down)", "D-1.2 (in-review)"]}])

    def test_keep_published_and_the_gitignore_line(self):
        with self.assertRaisesRegex(ConfigError, "housekeeping.keep_published must be 0 or more"):
            cfgmod.validate({"housekeeping": {"keep_published": -1}})
        w = Workspace(self.tmp)
        self.assertIn(".software-factory/intents/_archive/*/attachments/", (w.ws / ".gitignore").read_text())



BUG_READY = READY + textwrap.dedent("""\

    | # | Item | Status | Evidence |
    |---|---|---|---|
    | B1 | Tested story | OK | blocks PAY-1 |
    | B2 | Reproduce steps | OK | x |
    | B3 | Expected result | OK | x |
    | B4 | Evidence | OK | screenshot |
    """)
BUG_SOLUTION = "# Solution\n\n## Root cause\n\nThe list is read unsorted at pay-api/src/app.py:2.\n"
BUG_SYNC = STATUS_SYNC + textwrap.dedent("""\

    [sources.jira_status.Bug]
    order = ["Open", "Analysis", "Fixing", "CODE REVIEW", "Done"]
    map = { verified = "Analysis", solution-approved = "Fixing", in-review = "CODE REVIEW" }
    """)


class BugTests(TempCase):
    """v2.8, ADR-0015: a Bug is a Source Issue of its own kind, fixed as an Intent of its own."""

    def bug(self, w: Workspace, iid: str = "QAM-1") -> dict:
        return w.run("intent", "new", iid, "--issue-type", "Bug", "--title", "Task IDs not newest first")

    def verified(self, w: Workspace, iid: str = "QAM-1") -> None:
        self.bug(w, iid)
        w.write("source.md", "bug", iid)
        w.write("intent.md", intent_md(iid), iid)
        w.write("readiness.md", BUG_READY, iid)
        w.run("intent", "advance", iid, "verified")

    def analysed(self, w: Workspace, iid: str = "QAM-1") -> None:
        self.verified(w, iid)
        w.run("intent", "set", iid, "--complexity", "simple")
        w.write("impact.md", w.impact(), iid)
        w.run("intent", "advance", iid, "analysed")

    def test_the_issue_type_decides_the_kind_and_other_types_are_refused(self):
        w = Workspace(self.tmp)
        created = self.bug(w)
        self.assertEqual((created["kind"], created["issue_type"]), ("bug", "Bug"))
        merged = w.merge()
        self.assertTrue(merged)
        self.assertEqual(w.run("intent", "new", "VR-2", "--issue-type", "task", "--title", "T")["kind"], "jira-task")
        w.merge()
        error = w.run("intent", "new", "VR-3", "--issue-type", "Sub-task", "--title", "T", ok=False)["error"]
        self.assertIn("a Jira 'Sub-task' isn't a Source Issue in this workspace", error)
        self.assertIn("add it to [sources] jira_issue_types", error)
        error = w.run("intent", "new", "VR-3", "--issue-type", "Bug", "--kind", "story", "--title", "T", ok=False)["error"]
        self.assertIn("--kind story doesn't match a Jira 'Bug'", error)
        error = w.run("intent", "new", "VR-3", "--title", "T", ok=False)["error"]
        self.assertIn("give --issue-type", error)

    def test_a_workspace_adds_its_own_issue_types(self):
        w = Workspace(self.tmp, knowledge='[sources]\njira_issue_types = { Defect = "bug" }\n')
        self.assertEqual(w.run("intent", "new", "QAM-1", "--issue-type", "Defect", "--title", "T")["kind"], "bug")
        w.merge()
        self.assertEqual(w.run("intent", "new", "VR-2", "--issue-type", "Story", "--title", "T")["kind"], "story")
        w = Workspace(self.tmp / "own", knowledge='[sources]\njira_issue_types = { bug = "story" }\n')
        self.assertEqual(w.run("intent", "new", "QAM-1", "--issue-type", "Bug", "--title", "T")["kind"], "story")
        w = Workspace(self.tmp / "bad", knowledge='[sources]\njira_issue_types = { Defect = "defect" }\n')
        self.assertIn("sources.jira_issue_types.Defect = 'defect' must be one of", w.run("config", "check", ok=False)["error"])

    def test_a_markdown_bug_says_so_in_its_front_matter(self):
        w = Workspace(self.tmp)
        path = w.ws / "stories" / "BUG-1.md"
        path.write_text("---\nstory_key: BUG-1\nissue_type: bug\ntested: [PAY-1]\n---\n## Problem\n")
        self.assertEqual(w.run("intent", "new", "BUG-1", "--title", "T", "--source", str(path))["kind"], "bug")
        w.merge()
        self.assertEqual(w.run("intent", "new", "PAY-1", "--title", "T", "--source", str(w.source))["kind"], "story")
        w.merge()
        path.write_text("---\nstory_key: BUG-2\nissue_type: epic\n---\n")
        error = w.run("intent", "new", "BUG-2", "--title", "T", "--source", str(path), ok=False)["error"]
        self.assertIn("issue_type 'epic' must be story or bug", error)

    def test_a_bug_is_checked_against_the_bug_items(self):
        w = Workspace(self.tmp)
        self.bug(w)
        w.write("source.md", "bug", "QAM-1")
        w.write("intent.md", intent_md("QAM-1"), "QAM-1")
        w.write("readiness.md", READY, "QAM-1")
        error = w.run("intent", "advance", "QAM-1", "verified", ok=False)["error"]
        for item in ("B1 Tested story", "B2 Reproduce steps", "B3 Expected result", "B4 Evidence"):
            self.assertIn(f"'{item}' has no status", error)
        w.write("readiness.md", BUG_READY.replace("| B2 | Reproduce steps | OK", "| B2 | Reproduce steps | ASSUMED"), "QAM-1")
        self.assertIn("'B2 Reproduce steps' may not be ASSUMED", w.run("intent", "advance", "QAM-1", "verified", ok=False)["error"])
        w.write("readiness.md", BUG_READY, "QAM-1")
        w.write("intent.md", intent_md("QAM-1", rows="| EC-1 | a list | it is shown | AC-1 holds | AC-1 | assumed |\n"),
                "QAM-1")
        error = w.run("intent", "advance", "QAM-1", "verified", ok=False)["error"]
        self.assertIn("a Bug's first Edge-Case Matrix row reproduces it, as the Bug gives it: EC-1 has Origin 'assumed'", error)
        w.write("intent.md", intent_md("QAM-1", rows="| EC-1 | a list | it is shown | AC-1 holds | AC-1 | assumed |\n"
                                                      "| EC-2 | steps | followed | AC-1 holds | AC-1 | source |\n"), "QAM-1")
        self.assertIn("first Edge-Case Matrix row reproduces it", w.run("intent", "advance", "QAM-1", "verified", ok=False)["error"])
        w.write("readiness.md", BUG_READY.replace("| B1 | Tested story | OK", "| B1 | Tested story | N/A"), "QAM-1")
        w.write("intent.md", intent_md("QAM-1"), "QAM-1")
        self.assertIn("'B1 Tested story' may not be N/A for a Bug", w.run("intent", "advance", "QAM-1", "verified", ok=False)["error"])
        w.write("readiness.md", BUG_READY, "QAM-1")
        w.run("intent", "advance", "QAM-1", "verified")

    def test_a_story_needs_no_bug_items(self):
        w = Workspace(self.tmp)
        w.to_verified()  # READY has no B rows
        self.assertEqual(w.run("status", "PAY-1")["state"], "verified")

    def test_a_complicated_bug_is_new_work(self):
        w = Workspace(self.tmp)
        self.verified(w)
        error = w.run("intent", "set", "QAM-1", "--complexity", "complicated", "--rule", "new-integration", ok=False)["error"]
        self.assertIn("a fix that fires new-integration is new work", error)
        self.assertEqual(w.run("status", "QAM-1")["state"], "verified")

    def test_a_bug_design_names_the_root_cause_and_reproduces_it_first(self):
        w = Workspace(self.tmp)
        self.analysed(w)
        w.write("solution.md", "# Solution\n", "QAM-1")
        w.plan("QAM-1")
        error = w.run("intent", "advance", "QAM-1", "solution-proposed", ok=False)["error"]
        self.assertIn("solution.md needs a '## Root cause' section", error)
        self.assertIn("a Bug's first Development Task is the regression test", error)
        w.write("solution.md", "# Solution\n\n## Root cause\n\nThe list is unsorted.\n", "QAM-1")
        w.plan("QAM-1", tasks=[task(1, reproduces=["EC-9"])])
        error = w.run("intent", "advance", "QAM-1", "solution-proposed", ok=False)["error"]
        self.assertIn("'## Root cause' must cite the code at fault as repo/path:line", error)
        self.assertIn("Development Task DT-1 reproduces EC-9, which is not an Edge-Case Matrix row", error)
        w.write("solution.md", BUG_SOLUTION, "QAM-1")
        w.plan("QAM-1", tasks=[task(1, reproduces=[{"row": "EC-1"}])])  # a clear refusal, not a crash
        error = w.run("intent", "advance", "QAM-1", "solution-proposed", ok=False)["error"]
        self.assertIn("give it reproduces, a list of the EC-n rows", error)
        w.write("intent.md", intent_md("QAM-1", acs=("AC-1", "AC-2")), "QAM-1")
        w.plan("QAM-1", tasks=[task(1, reproduces=["EC-2"], serves=("AC-1", "AC-2"))])
        error = w.run("intent", "advance", "QAM-1", "solution-proposed", ok=False)["error"]
        self.assertIn("Development Task DT-1 must reproduce EC-1, the first Edge-Case Matrix row", error)
        w.write("intent.md", intent_md("QAM-1"), "QAM-1")
        w.plan("QAM-1", tasks=[task(1, reproduces=["EC-1"])])
        self.assertEqual(w.run("intent", "advance", "QAM-1", "solution-proposed")["state"], "solution-proposed")

    def test_a_bug_follows_its_own_workflow(self):
        w = Workspace(self.tmp, knowledge=BUG_SYNC)
        created = self.bug(w)
        self.assertNotIn("jira", created)  # nothing is mapped to gathered in the Bug workflow
        w.write("source.md", "bug", "QAM-1")
        w.write("intent.md", intent_md("QAM-1"), "QAM-1")
        w.write("readiness.md", BUG_READY, "QAM-1")
        self.assertIn("jira: QAM-1 should be 'Analysis'", w.run("intent", "advance", "QAM-1", "verified")["jira"])
        self.assertEqual(w.run("jira", "plan", "QAM-1", "--current", "Open")["steps"], ["Analysis"])
        unknown = w.run("jira", "plan", "QAM-1", "--current", "Reject")
        self.assertEqual(unknown["action"], "unknown")
        self.assertIn("[sources.jira_status.Bug]", unknown["reason"])
        w.merge()
        w.run("intent", "new", "VR-2", "--issue-type", "Story", "--title", "T")  # the main workflow
        self.assertEqual(w.run("jira", "plan", "VR-2", "--current", "Backlog")["steps"], ["Requirement Analysis"])

    def test_a_workflow_for_an_issue_type_the_workspace_doesnt_take_is_refused(self):
        w = Workspace(self.tmp, knowledge=BUG_SYNC.replace("[sources.jira_status.Bug]", "[sources.jira_status.Spike]"))
        error = w.run("config", "check", ok=False)["error"]
        self.assertIn("sources.jira_status.Spike: 'Spike' is not an issue type in [sources] jira_issue_types", error)
        only_bugs = "[sources]\ntracker = \"jira\"\n" + BUG_SYNC[BUG_SYNC.index("\n[sources.jira_status.Bug]"):]
        w = Workspace(self.tmp / "bugs", knowledge=only_bugs)  # Status Sync only for Bugs
        w.run("config", "check")
        self.bug(w)
        w.write("source.md", "bug", "QAM-1")
        w.write("intent.md", intent_md("QAM-1"), "QAM-1")
        w.write("readiness.md", BUG_READY, "QAM-1")
        self.assertIn("jira: QAM-1 should be 'Analysis'", w.run("intent", "advance", "QAM-1", "verified")["jira"])

    def test_a_bug_publishes_its_root_cause(self):
        w = Workspace(self.tmp)
        path = w.ws / "stories" / "BUG-1.md"
        path.write_text("---\nstory_key: BUG-1\nissue_type: bug\ntested: [PAY-1]\n---\n## Problem\n")
        w.run("intent", "new", "BUG-1", "--title", "Task IDs not newest first", "--source", str(path))
        state_file = w.trail("BUG-1") / "state.json"
        state = json.loads(state_file.read_text())
        sha = git(w.ws / "pay-api", "rev-parse", "HEAD").strip()
        state.update(state="merged", repos={"pay-api": {"branch": "feature/BUG-1", "base_branch": "main", "base_sha": sha,
                                                         "pr": "feature/BUG-1 merged into main"}})
        state_file.write_text(json.dumps(state))
        w.write("intent.md", "# BUG-1\n\n## Goal\n\nList Task IDs newest first.\n", "BUG-1")
        w.write("solution.md", BUG_SOLUTION, "BUG-1")
        w.write("delivery.md", "# Delivery Record BUG-1\n", "BUG-1")
        error = w.run("publish", "local", "BUG-1", ok=False)["error"]
        self.assertIn("a Bug's Delivery Record needs a '## Root cause' section", error)
        w.write("delivery.md", "# Delivery Record BUG-1\n\n## Root cause\n\nUnsorted read.\n", "BUG-1")
        self.assertEqual(w.run("publish", "local", "BUG-1")["state"], "published")
        record = w.ws / "published" / "PAY"
        page = (record / "intents" / "BUG-1.md").read_text()
        for part in ("# BUG-1 · Bug · Task IDs not newest first", "(Bug)", "## Root cause",
                     "The list is read unsorted at pay-api/src/app.py:2."):
            self.assertIn(part, page)
        self.assertIn("BUG-1 · Bug · Task IDs not newest first", (record / "intents" / "index.md").read_text())


if __name__ == "__main__":
    unittest.main()
