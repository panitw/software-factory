"""Unit tests for the factoryctl helper. Real git repos in temp folders; no AI, no network."""
from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills" / "factory"))

from factoryctl import config as cfgmod  # noqa: E402
from factoryctl.cli import main  # noqa: E402
from factoryctl import e2e, gates, gitutil, mdhtml, openapi, publish, review, techrecord, trail, util  # noqa: E402
from factoryctl.trail import Trail, readiness_problems  # noqa: E402
from factoryctl.util import ConfigError, glob_to_regex, url_path  # noqa: E402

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


EPIC = "PAY-E1"
# A Jira Source Issue's parent Epic, as the AI read it (v2.18): every Source Issue has one.
JIRA_EPIC = ("--epic", EPIC, "--epic-type", "Epic", "--epic-title", "Payments")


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
        self.source.write_text("---\nstory_key: PAY-1\nepic: PAY-E1\n---\n# Retry payment\n")
        git(self.ws, "add", "-A")
        git(self.ws, "commit", "--quiet", "-m", "Factory Workspace with App repos")

    auto_review = True  # record a complete Code Review before each gate run (v2.27); the review tests turn it off

    def reviewed(self, iid: str = "PAY-1") -> None:
        """What build does before the gate: decide the depth unless this pass has one, then record every lens."""
        t = Trail(cfgmod.load(self.ws), iid)
        if t.load()["state"] != "building":
            return
        if any("run review depth" in p for p in review.problems(t.load())):
            review.depth(t)
        record = t.load()["review_depth"]
        for fix, lenses in ((False, record["lenses"]), (True, record.get("fix", {}).get("lenses", {}))):
            for lens, entry in lenses.items():
                review.checked(t, lens, "Checked:\n" + "".join(f"- {f}\n" for f in entry["missing"]), fix)

    def run(self, *args: str, ok: bool = True) -> dict:
        if args[:2] == ("gate", "run") and self.auto_review:
            self.reviewed(args[2])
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
        """Where the trail is (v2.18, in its Epic's folder), or where a new one in the fixture's Epic goes."""
        intents = self.ws / ".software-factory" / "intents"
        for path in (intents / iid, *sorted(intents.glob(f"*/{iid}")), *sorted(intents.glob(f"_archive/*/{iid}"))):
            if (path / "state.json").exists():
                return path
        return intents / EPIC / iid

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

    def breakdown(self, rows: list[tuple[str, ...]]) -> None:
        """Rows of (child, ACs, depends on[, Tasks[, Min size[, ~Lines]]]); by default 4 tasks, ok, ~200 (v2.17)."""
        table = ""
        for r in rows:
            cid, acs, deps, tasks, size, lines = (*r, *("4", "ok", "~200")[len(r) - 3:])
            table += f"| {cid} | Part {cid} | PAY: pay-api | {acs} | {tasks} | {lines} | {size} | {deps} |\n"
        self.write("breakdown.md", "# Breakdown\n\n| Child | Title | Apps and repos | Acceptance criteria | Tasks | ~Lines "
                   "| Min size | Depends on |\n|---|---|---|---|---|---|---|---|\n" + table)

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


# After a commit git may start `git maintenance` in the background, which can still write to .git while a test's folder
# is being deleted ("Directory not empty"). The tests' repos live for seconds: no maintenance for them.
os.environ["GIT_CONFIG_PARAMETERS"] = "'maintenance.auto=false'"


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
        self.assertEqual(w.run("status")["language"], "en")  # v2.10: /factory talks to the DEV in it from the start
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('name = "pay"', 'name = "pay"\nlanguage = "th"'))
        self.assertEqual(w.run("status")["language"], "th")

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

    def test_a_tech_gov_skill_from_a_repo_is_installed_by_init(self):
        w = Workspace(self.tmp, knowledge='[knowledge]\ntech_gov = [{ kind = "skill", name = "corp-standards", '
                                          'source = "corp/skills" }]')
        check = w.run("preflight")["agent_checks"][0]
        self.assertEqual("run /factory init to install the 'corp-standards' skill from corp/skills", check["fix"])
        self.assertIn("run /factory init to install", " ".join(w.run("config", "check")["notes"]))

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
        link = "https://example.atlassian.net/wiki/spaces/PAY/pages/123456789/Technical+spec"
        data = cfgmod.validate({"publish": {"target": "confluence", "mermaid_extension": "x"},
                                "apps": [{"name": "PAY", "confluence_root": link, "confluence_space": "PAY"}]})
        self.assertEqual(cfgmod.Config(Path("."), data).root_page("PAY"), "123456789")
        self.assertEqual(cfgmod.Config(Path("."), data).space("PAY"), "PAY")

    def test_each_app_has_a_confluence_space_of_its_own(self):
        # v2.16 (ADR-0019): the SDS of an App is in its own space
        with self.assertRaisesRegex(ConfigError, "needs confluence_space"):
            cfgmod.validate({"publish": {"target": "confluence"}, "apps": [{"name": "PAY", "confluence_root": "1"}]})
        with self.assertRaisesRegex(ConfigError, "knowledge.existing_apps = 'confluence'"):
            cfgmod.validate({"knowledge": {"existing_apps": "confluence"}, "apps": [{"name": "PAY"}]})
        with self.assertRaisesRegex(ConfigError, "'PAY' and 'OPS' have the same confluence_space"):
            cfgmod.validate({"apps": [{"name": "PAY", "confluence_space": "PAY"}, {"name": "OPS", "confluence_space": "pay"}]})
        with self.assertRaisesRegex(ConfigError, "in space 'OPS', not in its confluence_space 'PAY'"):
            cfgmod.validate({"apps": [{"name": "PAY", "confluence_space": "PAY",
                                       "confluence_root": "https://x.atlassian.net/wiki/spaces/OPS/pages/1/Root"}]})
        with self.assertRaisesRegex(ConfigError, "space key"):
            cfgmod.validate({"apps": [{"name": "PAY", "confluence_space": "PAY space"}]})
        data = cfgmod.validate({"apps": [{"name": "PAY"}]})  # a local SDS needs no space
        self.assertEqual(data["apps"][0]["confluence_space"], "")
        self.assertEqual(data["sources"]["jira_squad_field"], "customfield_10001")  # Jira's Team field
        with self.assertRaisesRegex(ConfigError, "page link or ID"):
            cfgmod.validate({"apps": [{"name": "PAY", "confluence_root": "https://example.com/wiki/spaces/PAY"}]})

    def test_the_old_app_page_id_is_refused_with_what_replaced_it(self):
        with self.assertRaisesRegex(ConfigError, "replaced by confluence_root"):
            cfgmod.validate({"apps": [{"name": "PAY", "confluence_page_id": "123"}]})

    def test_mermaid_macro_on_confluence_needs_the_apps_extension(self):
        app = {"name": "PAY", "confluence_root": "1", "confluence_space": "PAY"}
        for publish in ({"target": "confluence"}, {"target": "confluence", "mermaid_extension": " "}):
            with self.assertRaisesRegex(ConfigError, "mermaid_extension"):
                cfgmod.validate({"publish": publish, "apps": [dict(app)]})
        cfgmod.validate({"publish": {"target": "confluence", "diagrams": "image"}, "apps": [dict(app)]})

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
        self.edit_config(w, 'prefix = "pay-"', 'prefix = "pay-"\nconfluence_space = "PAY"')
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
        self.assertIn("in space PAY", result["agent_checks"][-1]["check"])  # v2.16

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
        self.assertEqual(app["confluence_space"], "")

    def test_add_app_records_the_apps_own_space(self):
        # v2.16 (ADR-0019): one App, one space; an App already configured is given its space in place
        w = Workspace(self.tmp)
        ui = str(make_remote(self.tmp, "web-ui", {"a": "a"}))
        w.run("workspace", "add-app", "WEB", "--repos", ui, "--space", "WEB")
        self.assertEqual(next(a for a in cfgmod.load(w.ws).apps if a["name"] == "WEB")["confluence_space"], "WEB")
        self.assertIn("already holds the SDS of App WEB",
                      w.run("workspace", "add-app", "PAY", "--space", "web", ok=False)["error"])
        self.assertIn("not in PAY", w.run("workspace", "add-app", "PAY", "--space", "PAY", "--root",
                                          "https://x.atlassian.net/wiki/spaces/OPS/pages/7/Root", ok=False)["error"])
        self.assertIn("space key", w.run("workspace", "add-app", "PAY", "--space", "P Y", ok=False)["error"])
        result = w.run("workspace", "add-app", "PAY", "--space", "PAY", "--root", "4242")
        self.assertEqual(result["message"].splitlines()[0], "updated App PAY")
        pay = next(a for a in cfgmod.load(w.ws).apps if a["name"] == "PAY")
        self.assertEqual((pay["confluence_space"], pay["confluence_root"]), ("PAY", "4242"))
        w.run("workspace", "add-app", "PAY", "--space", "PAYX")  # again: the line is replaced, not added
        text = (w.ws / ".software-factory" / "factory.toml").read_text()
        self.assertEqual(text.count("confluence_space = "), 2)
        self.assertIn('confluence_space = "PAYX"', text)

    def test_a_workspace_from_before_v2_16_can_give_its_apps_their_spaces(self):
        # every other command refuses an App on Confluence without its space; add-app and sds are how it gets one
        w = Workspace(self.tmp, knowledge='[sources]\natlassian_site = "example.atlassian.net"\n\n[publish]\ntarget = "confluence"\nmermaid_extension = "app-1/env-1/static/mermaid-diagram"')
        self.assertIn("needs confluence_space", w.run("status", ok=False)["error"])
        self.assertEqual(w.run("sds", "scaffold", "PAY")["pages"][0]["key"], "root")
        w.run("sds", "page", "PAY", "root", "--page-id", "100")
        self.assertIn("needs confluence_space", w.run("status", ok=False)["error"])
        self.assertEqual(w.run("workspace", "add-app", "PAY", "--space", "PAY")["message"].splitlines()[0],
                         "updated App PAY")
        pay = next(a for a in cfgmod.load(w.ws).apps if a["name"] == "PAY")
        self.assertEqual((pay["confluence_space"], pay["confluence_root"]), ("PAY", "100"))
        with self.assertRaisesRegex(ConfigError, "needs confluence_space"):
            cfgmod.validate({"publish": {"target": "confluence"}, "apps": [{"name": "PAY"}]})
        self.assertEqual(cfgmod.validate({"publish": {"target": "confluence", "diagrams": "image"},
                                          "apps": [{"name": "PAY"}]},
                                         setup=True)["apps"][0]["confluence_space"], "")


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
        self.assertEqual(result["current"], ["pay-api"])  # v2.22: a repo already up to date is named too
        self.assertIn("up to date on its Base Branch: pay-api", result["message"])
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
        w.run("intent", "new", "PAY-1", "--kind", "jira-task", "--title", "T", *JIRA_EPIC)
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

    def test_breakdown_refuses_a_child_too_small_for_its_own_loop(self):
        # v2.17 (ADR-0020): a Child Intent must be worth its own loop, about three Development Tasks or more
        w = Workspace(self.tmp)
        w.to_split()
        w.breakdown([("PAY-1.1", "AC-1, AC-2", "–", "5"), ("PAY-1.2", "AC-3", "PAY-1.1", "2")])
        error = w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "ok", ok=False)["error"]
        self.assertIn("PAY-1.2 has 2 Development Tasks, below the minimum of 3", error)
        self.assertNotIn("PAY-1.1 has", error)
        for tasks, size, part in (("9+2", "ok", "PAY-1.2: Tasks '9+2' is not a whole number"),
                                  ("", "ok", "PAY-1.2: Tasks '' is not a whole number"),
                                  ("1", "release", "PAY-1.2: Min size 'release' needs a reason"),
                                  ("1", "DEV:", "PAY-1.2: Min size 'DEV:' needs a reason"),
                                  ("1", "small", "PAY-1.2: Min size 'small' is not one of"),
                                  ("1", "integration", "PAY-1.2: Min size 'integration' needs new-integration"),
                                  ("1", "data-store", "PAY-1.2: Min size 'data-store' needs new-data-store")):
            w.breakdown([("PAY-1.1", "AC-1, AC-2", "–", "5"), ("PAY-1.2", "AC-3", "PAY-1.1", tasks, size)])
            self.assertIn(part, w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "ok",
                                      ok=False)["error"])
        w.breakdown([("PAY-1.1", "AC-1, AC-2", "–", "5"), ("PAY-1.2", "AC-3", "PAY-1.1", "2", "release: before the audit")])
        w.run("intent", "set", "PAY-1", "--complexity", "complicated", "--rule", "new-integration")
        w.breakdown([("PAY-1.1", "AC-1, AC-2", "–", "5"), ("PAY-1.2", "AC-3", "PAY-1.1", "1", "**integration**", "~40")])
        state = w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved as proposed")
        self.assertEqual([(r["tasks"], r["lines"], r["min_size"]) for r in state["breakdown"]],
                         [(5, "~200", "ok"), (1, "~40", "integration")])

    def test_a_dev_reason_lets_a_small_child_through(self):
        w = Workspace(self.tmp)
        w.to_split()
        w.breakdown([("PAY-1.1", "AC-1, AC-2", "–", "3"), ("PAY-1.2", "AC-3", "–", "2", "DEV: the audit reviews it alone")])
        state = w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "DEV split PAY-1.2 out")
        self.assertEqual(state["breakdown"][1]["min_size"], "DEV: the audit reviews it alone")

    def test_a_breakdown_from_before_v2_17_needs_the_size_columns(self):
        w = Workspace(self.tmp)
        w.to_split()
        w.write("breakdown.md", "# Breakdown\n\n| Child | Title | Apps and repos | Acceptance criteria | Depends on |\n"
                "|---|---|---|---|---|\n| PAY-1.1 | A | PAY | AC-1, AC-2 | – |\n| PAY-1.2 | B | PAY | AC-3 | – |\n")
        error = w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "ok", ok=False)["error"]
        self.assertIn("missing columns: ['tasks', 'min size']", error)
        self.assertIn("v2.17", error)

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
            w.run("publish", "plan", iid)
            head = git(w.ws, "rev-parse", "HEAD")
            w.run("publish", "plan", iid)  # walkthrough (PAY-6.1): planning again writes the same ledger
            self.assertEqual(git(w.ws, "rev-parse", "HEAD"), head)
            self.assertEqual(w.run("publish", "local", iid)["state"], "published")
            record = (w.ws / "published" / "PAY" / "7" / "PAY-1.md").read_text()  # PAY-1 stands in for its SR
            self.assertIn("- **Objective** — Retry once.", record)  # the parent's Goal, not its title
            if iid == "PAY-1.1":
                self.assertIn("Not published yet: PAY-1.2 · Part PAY-1.2.", record)
            else:
                self.assertNotIn("Not published yet", record)
            parent_page = (w.ws / "published" / "PAY" / "7" / "PAY-1" / "PAY-1.md").read_text()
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
ER_PAY = 'erDiagram\n  %% table PAYMENT T "A payment"\n  PAYMENT {\n    bigint id PK "the payment"\n    numeric amount "in THB"\n  }\n'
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
        w.write("design/er-PAY.mmd", "---\ntitle: PAY\n---\n%% the App's tables\nerDiagram\n  %% table PAYMENT T \"A payment\"\n"
                "  PAYMENT {\n    bigint id PK\n  }\n")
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
        # v2.16: and its kind of table and what it holds, for the Data Dictionary (4.4)
        self.assertIn("add a line '%% table <NAME> <TYPE>", w.run("plan", "check", "PAY-1", ok=False)["error"])
        text = (w.trail() / "design" / "er-PAY.mmd").read_text()
        w.write("design/er-PAY.mmd", text.replace("erDiagram\n", 'erDiagram\n  %% table PAYMENT T "A payment"\n'
                                                  '  %% table REFUND T "A refund"\n  %% table LEDGER L "An entry"\n'))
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
        ledger = w.ws / ".software-factory" / "sds" / "PAY.json"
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
        w.run("proof", "run", "PAY-1")
        w.run("intent", "advance", "PAY-1", "in-review")

    def test_publish_commits_only_what_the_workspace_holds(self):
        w = Workspace(self.tmp)
        from factoryctl import commits
        cfg = cfgmod.load(w.ws)
        (w.ws / ".gitignore").write_text((w.ws / ".gitignore").read_text() + "drafts/\n")
        kept, ignored, outside = w.ws / "published" / "a.md", w.ws / "drafts" / "b.md", self.tmp / "c.md"
        self.assertEqual(commits.committable(cfg, [kept, ignored, outside]), [kept])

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
        w.run("proof", "run", "PAY-1")
        w.run("intent", "advance", "PAY-1", "in-review")
        w.run("pr", "open", "PAY-1", ok=False)  # no accept yet
        self.assertIn("--note is for an accept", w.run("verdict", "PAY-1", "reject", "--note", "x", ok=False)["error"])
        accepted = w.run("verdict", "PAY-1", "accept", "--note", "QA confirmed EC-1's assumed timeout")  # v2.15
        self.assertEqual(accepted["verdict"]["note"], "QA confirmed EC-1's assumed timeout")
        self.assertIn("with what was confirmed", accepted["message"])
        self.assertEqual(w.run("status", "PAY-1")["waiting_on"], "pr open (accepted)")
        opened = w.run("pr", "open", "PAY-1")
        prs = opened["prs"]
        self.assertEqual(list(prs), ["pay-api"])
        self.assertTrue(opened["message"].startswith("to merge (no pull request opened"))  # walkthrough (PAY-5)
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
        intent = (record / "7" / "PAY-1" / "PAY-1.md").read_text()  # v2.16: under its change record
        for part in ("# PAY-1 · Retry payment", "sequenceDiagram", "Retry once", "merged into main"):
            self.assertIn(part, intent)
        architecture = (record / "4.2.md").read_text()
        self.assertIn("| Retry payment | [PAY-1](7/PAY-1/PAY-1.md) |", architecture)  # v2.19: an index of decisions
        self.assertNotIn("Retry once", architecture)  # its text is on the Intent's page
        self.assertIn("| [PAY-1](7/PAY-1.md) | Retry payment | — | — | Function / Process, API / Integration | 4.2 | "
                      "Pending Review |", (record / "7.md").read_text())
        self.assertIn("people write its overview here", (record / "index.md").read_text())
        self.assertTrue((w.ws / "stories" / "PAY-1.delivery.md").exists())
        # v2.15: Publish commits the pages and the Delivery Record it wrote, so they merge with the workspace PR
        self.assertEqual(git(w.ws, "status", "--porcelain", "--", "published", "stories"), "")
        committed = git(w.ws, "log", "--name-only", "--format=", "-3")
        for rel in ("published/PAY/7/PAY-1/PAY-1.md", "published/PAY/index.md", "stories/PAY-1.delivery.md"):
            self.assertIn(rel, committed)

    def test_jira_targets_are_marked_by_the_agent(self):
        w = Workspace(self.tmp)
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", *JIRA_EPIC)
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

    def test_the_intent_page_shows_which_tests_cover_each_row(self):
        w = Workspace(self.tmp)
        self.deliver(w, "PAY-1")
        w.write("intent.md", intent_md())
        w.write("coverage.json", json.dumps({"EC-1": [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_run"}]}))
        git(w.ws, "add", "-A", ".software-factory/intents")
        git(w.ws, "commit", "--quiet", "-m", "PAY-1: coverage")
        self.publish(w, "PAY-1")
        page = self.page(w, "7/PAY-1/PAY-1.md")
        self.assertIn("## Test coverage\n\n| EC | Case | Level | Priority | Unit | API | UI |", page)  # v2.12
        self.assertIn("| EC-1 | Given a payment, when it is retried, then AC-1 holds | — | — | "
                      "pay-api · tests/test_app.py · test_run | — | — |", page)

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
        architecture = self.page(w, "4.2.md")
        self.assertTrue(architecture.startswith("# 4.2 Application Architecture\n\n> [!INFO] Generated by the Software Factory"))
        self.assertIn("paid --> refunded", architecture)
        self.assertNotIn("new --> paid", architecture)  # the current state diagram of Payment
        self.assertIn("api --> ledger", architecture)
        self.assertNotIn("api --> bank", architecture)  # one current component diagram per App
        self.assertIn("Last changed by [PAY-2 · Change PAY-2](7/PAY-2/PAY-2.md)", architecture)
        self.assertNotIn("sequenceDiagram", architecture)  # flows stay on their Intent's page
        # v2.19: a row per decision, linking to the Intent's page, which has the decision's text
        self.assertIn("| Decision | Intent | Date |\n|---|---|---|\n| D-1 Compute, don't store | [PAY-1](7/PAY-1/PAY-1.md) |",
                      architecture)
        self.assertNotIn("# Decisions", architecture)
        self.assertNotIn("Why.", architecture)
        self.assertIn("Why.", self.page(w, "7/PAY-1/PAY-1.md"))
        self.assertIn("PAYMENT {}", self.page(w, "4.3.md"))  # PAY-2 didn't change the ER diagram
        self.assertEqual(self.page(w, "index.md"), "# PAY\n\nOur own overview.\n")  # the root belongs to people
        first = self.page(w, "7/PAY-1/PAY-1.md")
        for part in ("The goal of PAY-1.", "A->>B: v1", "### What changed", "- added the bank", "### D-1 Compute"):
            self.assertIn(part, first)
        self.assertIn("A->>B: refund", self.page(w, "7/PAY-2/PAY-2.md"))
        listing = self.page(w, "7.md")  # v2.16: a row per Service Request, oldest first
        self.assertLess(listing.index("| [PAY-1](7/PAY-1.md) | Change PAY-1 |"),
                        listing.index("| [PAY-2](7/PAY-2.md) | Change PAY-2 |"))

    def test_api_pages_follow_the_merged_spec(self):
        w = Workspace(self.tmp)
        self.with_spec(w)
        before = self.merge_spec(w, SPEC_V2)
        self.deliver(w, "PAY-1", {"api/pay-api/openapi.yaml": SPEC_V2,
                                  "sequence-create.mmd": "sequenceDiagram\n  A->>B: create\n"},
                     solution="# Solution\n\n" + API_DIAGRAMS + "| design/sequence-create.mmd | sequence | x | AC-1 | "
                     "pay-api POST /payments |\n", base_sha=before)
        self.publish(w, "PAY-1")
        service = self.page(w, "4.6/pay-api.md")  # v2.21: a table of the methods, each with a page of its own
        self.assertIn("| No | API Spec / Swagger | Description | Link | Remark |\n|---|---|---|---|---|\n"
                      "| 1 | [POST /payments](pay-api/post-payments.md) | create | | |\n"
                      "| 2 | [GET /payments](pay-api/get-payments.md) | list | | |\n"
                      "| 3 | [GET /payments/{id}](pay-api/get-payments-id.md) | one | | |\n", service)
        self.assertNotIn("schemas: {}", service)  # no longer the whole spec file
        index = self.page(w, "4.6.md")  # the index: every method, no detail
        self.assertIn("## [Micro Service pay-api](4.6/pay-api.md)", index)
        self.assertIn("| 1 | [POST /payments](4.6/pay-api/post-payments.md) | create | | |", index)
        post = self.page(w, "4.6/pay-api/post-payments.md")
        self.assertTrue(post.startswith("# pay-api POST /payments\n"))
        self.assertIn("`POST /payments` of [Micro Service pay-api](../pay-api.md), from `api/openapi.yaml` in pay-api "
                      "at `origin/main`", post)
        self.assertIn("**create**\n\n## Parameters\n\nNo parameters.\n\n## Request body\n\nNo request body.\n\n"
                      "## Responses\n\nNo responses are described.\n\n## Sequence diagram", post)
        self.assertIn("A->>B: create", post)
        self.assertIn(":::expand The method\n```yaml\npost:\n  summary: create\n```\n:::", post)
        self.assertNotIn("summary: list", post)
        self.assertIn("## Sequence diagram\n\nNo sequence diagram yet.", self.page(w, "4.6/pay-api/get-payments.md"))
        intent = self.page(w, "7/PAY-1/PAY-1.md")
        self.assertIn("### GET /payments (pay-api, added)", intent)
        self.assertIn("### GET /payments/{id} (pay-api, added)", intent)
        self.assertNotIn("POST /payments (pay-api, ", intent)  # unchanged by this Intent
        self.assertIn("Current: [pay-api GET /payments](../../4.6/pay-api/get-payments.md)", intent)
        self.assertIn("### POST /payments (pay-api)", intent)  # its sequence diagram, tied to the method
        self.assertIn("Current: [pay-api POST /payments](../../4.6/pay-api/post-payments.md)", intent)
        self.merge_spec(w, SPEC_V1)  # PAY-2 removes GET /payments and /payments/{id}
        self.deliver(w, "PAY-2")
        self.publish(w, "PAY-2")
        gone = self.page(w, "4.6/pay-api/get-payments-id.md")
        self.assertTrue(gone.startswith("# [DELETED] pay-api GET /payments/{id}\n"))
        self.assertIn("was removed from the spec of [pay-api](../pay-api.md) by [PAY-2 · Change PAY-2]", gone)
        self.assertTrue(self.page(w, "4.6/pay-api/get-payments.md").startswith("# [DELETED] pay-api GET /payments\n"))
        self.assertIn("## Removed API methods\n\n- [GET /payments](pay-api/get-payments.md) · removed by PAY-2",
                      self.page(w, "4.6/pay-api.md"))
        self.assertTrue(self.page(w, "4.6/pay-api/post-payments.md").startswith("# pay-api POST /payments\n"))
        self.merge_spec(w, SPEC_V2)  # PAY-3 brings them back: the same pages, no longer deleted
        self.deliver(w, "PAY-3")
        self.publish(w, "PAY-3")
        self.assertTrue(self.page(w, "4.6/pay-api/get-payments-id.md").startswith("# pay-api GET /payments/{id}\n"))
        self.assertNotIn("## Removed API methods", self.page(w, "4.6/pay-api.md"))

    def test_confluence_pages_are_written_one_at_a_time(self):
        w = Workspace(self.tmp, knowledge='[sources]\natlassian_site = "example.atlassian.net"\n\n[publish]\n'
                      'target = "confluence"\nmermaid_extension = "app-1/env-1/static/mermaid-diagram"')
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('prefix = "pay-"', 'prefix = "pay-"\nconfluence_root = "100"\n'
                                                                  'confluence_space = "PAY"'))
        self.with_spec(w)
        self.deliver(w, "PAY-1", {"component-PAY.mmd": "flowchart LR\n  api --> bank\n",
                                  "changes.md": "## component-PAY.mmd\n\n- added the bank\n"})
        planned = w.run("publish", "plan", "PAY-1")
        self.assertEqual([p["key"] for p in planned["pages"]["PAY"]],  # v2.16: the template's tree, parents first
                         ["4-implementation", "architecture", "rfc:PAY-1", "er", "dictionary", "apis", "api:pay-api",
                          "api:pay-api:POST:/payments", "intents", "tests", "sr:PAY-1", "intent:PAY-1"])
        self.assertEqual({p["key"]: p["title"] for p in planned["pages"]["PAY"]}["sr:PAY-1"], "[PAY-1] – Change PAY-1")
        self.assertIn("no Service Request was found", planned["targets"]["confluence:PAY"]["note"])
        self.assertIn("not written yet", w.run("publish", "mark", "PAY-1", "confluence:PAY", "ok", ok=False)["error"])
        ids, order = {}, []
        while True:
            step = w.run("publish", "next", "PAY-1", "PAY")
            if step["done"]:
                break
            order.append(step["key"])
            self.assertEqual(step["page_id"], ids.get(step["key"]))  # a page written again is updated in place
            self.assertEqual(step["space"], "PAY")
            four = ids.get("4-implementation")
            parent = {"4-implementation": "100", "architecture": four, "rfc:PAY-1": ids.get("architecture"),
                      "er": four, "dictionary": four, "apis": four, "intents": "100", "tests": ids.get("intents"),
                      "sr:PAY-1": ids.get("intents"), "api:pay-api": ids.get("apis"),
                      "api:pay-api:POST:/payments": ids.get("api:pay-api"), "intent:PAY-1": ids.get("sr:PAY-1")}[step["key"]]
            self.assertEqual(step["parent_id"], parent)
            if step["key"] == "4-implementation":  # people's: kept as it is when the space has it
                self.assertEqual(step["adopt"], "keep")
            elif step["key"] not in ids:  # found by title under the parent: adopted only with the banner
                self.assertEqual((step["adopt"], step["banner"]), ("ask", "Generated by the Software Factory"))
            intent_link = f'href="https://example.atlassian.net/wiki/pages/viewpage.action?pageId={ids.get("intent:PAY-1")}"'
            if step["key"] == "architecture" and "intent:PAY-1" not in ids:
                self.assertIn('data-extension-key="app-1/env-1/static/mermaid-diagram"', step["html"])
                self.assertIn("&quot;index&quot;:0", step["html"])
                self.assertIn('<code class="language-mermaid">flowchart LR', step["html"])
                self.assertIn('<div data-type="panel-info">', step["html"])
                self.assertNotIn("<a href", step["html"])  # the Intent's page has no page ID yet
            elif step["key"] in ids:  # written again, now that every page it links to exists
                self.assertNotIn("pageId=None", step["html"])
                if step["key"] in ("architecture", "rfc:PAY-1", "sr:PAY-1"):
                    self.assertIn(intent_link, step["html"])
            ids.setdefault(step["key"], str(200 + len(ids)))
            recorded = w.run("publish", "page", "PAY-1", "PAY", step["key"], "--page-id", ids[step["key"]], "--next")
            following = w.run("publish", "next", "PAY-1", "PAY")
            self.assertEqual(recorded["next_page"], {k: following[k] for k in recorded["next_page"]})  # v2.30
        self.assertEqual(order, ["4-implementation", "architecture", "rfc:PAY-1", "er", "dictionary", "apis",
                                 "api:pay-api", "api:pay-api:POST:/payments", "intents", "tests", "sr:PAY-1", "intent:PAY-1",
                                 "architecture", "rfc:PAY-1", "apis", "api:pay-api", "intents", "sr:PAY-1"])
        self.assertIn("already the page of", w.run("publish", "page", "PAY-1", "PAY", "er", "--page-id",
                                                    ids["architecture"], ok=False)["error"])
        w.run("publish", "mark", "PAY-1", "confluence:PAY", "ok")
        self.assertEqual(self.publish(w, "PAY-1")["state"], "published")  # the delivery record
        self.deliver(w, "PAY-2", {"decisions.md": "# Decisions\n\nKeep it simple.\n"})
        actions = {p["key"]: p["action"] for p in w.run("publish", "plan", "PAY-2")["pages"]["PAY"]}
        self.assertEqual(actions["architecture"], "write")
        self.assertEqual(actions["er"], "unchanged")
        self.assertEqual(actions["api:pay-api:POST:/payments"], "unchanged")
        step = w.run("publish", "next", "PAY-2", "PAY")
        self.assertEqual((step["key"], step["page_id"]), ("architecture", ids["architecture"]))
        self.assertIn(f'href="https://example.atlassian.net/wiki/pages/viewpage.action?pageId={ids["intent:PAY-1"]}"',
                      step["html"])

    def on_confluence(self) -> Workspace:
        w = Workspace(self.tmp, knowledge='[sources]\natlassian_site = "example.atlassian.net"\n\n[publish]\n'
                      'target = "confluence"\nmermaid_extension = "app-1/env-1/static/mermaid-diagram"')
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('prefix = "pay-"', 'prefix = "pay-"\nconfluence_root = "100"\n'
                                                                  'confluence_space = "PAY"'))
        self.with_spec(w)
        self.deliver(w, "PAY-1", {"component-PAY.mmd": "flowchart LR\n  api --> bank\n",
                                  "changes.md": "## component-PAY.mmd\n\n- added the bank\n"})
        w.run("publish", "plan", "PAY-1")
        return w

    def test_confluence_pages_are_written_in_batches(self):  # v2.31 (ADR-0035)
        w = self.on_confluence()
        ids: dict[str, str] = {}
        sent: dict[str, str] = {}  # what Confluence holds of each page
        batches = []
        given = w.run("publish", "pages", "PAY-1", "PAY")
        self.assertNotIn("recorded", given)
        self.assertEqual((given["pages"][0]["key"], given["pages"][0]["adopt"]), ("4-implementation", "keep"))
        while not given["done"]:
            batches.append([p["key"] for p in given["pages"]])
            for page in given["pages"]:
                self.assertIn(page["parent_id"], {"100", *ids.values()})
                self.assertEqual(page["page_id"], ids.get(page["key"]))
                self.assertTrue(page["html"])  # Confluence's MCP refuses a page without a body
                ids.setdefault(page["key"], str(200 + len(ids)))
                sent[page["key"]] = page["html"]
            # recorded last first: a page keeps the links it was handed out without, whatever was recorded before it
            given = w.run("publish", "pages", "PAY-1", "PAY", *[f"{k}={ids[k]}" for k in reversed(batches[-1])])
            self.assertEqual(set(given["recorded"]), set(batches[-1]))
        self.assertEqual(batches[:4], [["4-implementation", "intents"],
                                       ["architecture", "er", "dictionary", "apis", "tests", "sr:PAY-1"],
                                       ["rfc:PAY-1", "api:pay-api", "intent:PAY-1"],
                                       ["api:pay-api:POST:/payments"]])
        self.assertEqual(len(batches), 5)  # the last one: the pages written before a page they link to
        for key, html in sent.items():  # every page ends as it would be written now, with all its links
            self.assertEqual(html, w.run("publish", "body", "PAY-1", "PAY", key)["html"], key)
        w.run("publish", "mark", "PAY-1", "confluence:PAY", "ok")

    def test_a_page_recorded_after_one_it_links_to_still_gets_its_link(self):
        w = self.on_confluence()
        first = w.run("publish", "pages", "PAY-1", "PAY", "4-implementation=200", "intents=201")
        late = next(p for p in first["pages"] if p["key"] == "architecture")
        w.run("publish", "pages", "PAY-1", "PAY", "er=203", "dictionary=204", "apis=205", "tests=206", "sr:PAY-1=207")
        w.run("publish", "pages", "PAY-1", "PAY", "intent:PAY-1=209", "api:pay-api=210", "rfc:PAY-1=208")
        self.assertNotIn("pageId=209", late["html"])
        w.run("publish", "page", "PAY-1", "PAY", "architecture", "--page-id", "202")  # handed out before 209 was written
        again = w.run("publish", "pages", "PAY-1", "PAY", "api:pay-api:POST:/payments=211")["pages"]
        self.assertIn("pageId=209", next(p for p in again if p["key"] == "architecture")["html"])

    def test_a_batch_is_recorded_whole_or_not_at_all(self):
        w = self.on_confluence()
        for written, error in ((["4-implementation=200", "nope=201"], "no page 'nope' in the Publish plan"),
                               (["4-implementation=200", "intents=200"], "a page holds one part of the SDS"),
                               (["4-implementation=200", "intents=draft"], "must be a Confluence page ID"),
                               (["4-implementation=200", "4-implementation=201"], "is given twice"),
                               (["4-implementation"], "is '<key>=<page id>'")):
            self.assertIn(error, w.run("publish", "pages", "PAY-1", "PAY", *written, ok=False)["error"])
        self.assertEqual(w.run("publish", "next", "PAY-1", "PAY")["key"], "4-implementation")
        w.run("publish", "pages", "PAY-1", "PAY", "4-implementation=200")
        self.assertIn("already the page of", w.run("publish", "pages", "PAY-1", "PAY", "intents=200", ok=False)["error"])

    def test_a_page_waits_for_the_earlier_pages_it_links_to(self):
        cfg = mock.Mock(root_page=lambda app: "100")
        ledger = {"pages": {"confluence": {"apis": {"id": "1"}}}}

        def page(key: str, parent: str = "", *links: str) -> techrecord.Page:
            return techrecord.Page(key, key, parent, " ".join(techrecord.link("PAY", k, k) for k in links), "")
        pending = [page("both", "", "method", "sr"), page("method", "apis"), page("intent", "", "apis", "method"),
                   page("sr", "", "intent"), page("child", "sr")]

        def keys() -> list[str]:
            can_write = publish.ready(cfg, "PAY", pending, lambda app: ledger)
            return [p.key for p in pending if can_write(p)]
        # "both" links to later pages, so it is written twice anyway; "intent" is written once if it waits for "method"
        self.assertEqual(keys(), ["both", "method"])
        for key in ("both", "method"):
            ledger["pages"]["confluence"][key] = {"id": key}
        pending = pending[2:]
        self.assertEqual(keys(), ["intent"])
        ledger["pages"]["confluence"]["intent"] = {"id": "2"}
        pending = pending[1:]
        self.assertEqual(keys(), ["sr"])

    def test_a_batch_stays_small_enough_to_read_at_once(self):
        def page(key: str) -> techrecord.Page:
            return techrecord.Page(key, key, "", "", "")
        sizes = {"huge": publish.BATCH_CHARS * 2, "small": 100, "big": publish.BATCH_CHARS, "last": 100, "waits": 1}
        pages = [page(k) for k in sizes]

        def keys(pending: list) -> list[str]:
            return [p.key for p, _ in publish.batch(pending, lambda p: {"html": "x" * sizes[p.key]},
                                                    lambda p: p.key != "waits")]
        self.assertEqual(keys(pages), ["huge"])  # never split, so given alone
        self.assertEqual(keys(pages[1:]), ["small", "last"])
        with self.assertRaisesRegex(util.FactoryError, "has no page yet"):
            keys(pages[4:])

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
        architecture = self.page(w, "4.2.md")
        self.assertIn("api --> bank\n  api --> ledger", architecture)
        self.assertIn("Merged at Publish with the change PAY-1 made", architecture)
        self.assertIn("As this Intent's design left it", self.page(w, "7/PAY-2/PAY-2.md"))
        current = json.loads((w.ws / ".software-factory" / "sds" / "PAY.json").read_text())["current"]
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
        (w.ws / ".software-factory" / "sds" / "PAY.json").unlink()  # as in a workspace from before v2.1
        self.deliver(w, "PAY-2", {"decisions.md": "# Decisions\n\nRefund in full.\n"})
        self.publish(w, "PAY-2")
        architecture = self.page(w, "4.2.md")
        self.assertIn("| Change PAY-1 | [PAY-1](7/PAY-1/PAY-1.md) |", architecture)
        self.assertIn("| Change PAY-2 | [PAY-2](7/PAY-2/PAY-2.md) |", architecture)
        history = self.page(w, "7.md")  # v2.16: the change log is page 7's table, a row per Service Request
        self.assertIn("| [PAY-1](7/PAY-1.md) | Change PAY-1 |", history)
        self.assertIn("| [PAY-2](7/PAY-2.md) | Change PAY-2 |", history)

    def test_an_intent_that_spans_apps_has_a_page_in_each(self):
        w = Workspace(self.tmp)
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('[repos.pay-deploy]\napp = "PAY"', '[repos.pay-deploy]\napp = "OPS"')
                       .replace('[[apps]]\nname = "PAY"', '[[apps]]\nname = "OPS"\nprefix = "ops-"\n\n[[apps]]\nname = "PAY"'))
        self.deliver(w, "PAY-1", repos=("pay-api", "pay-deploy"))
        self.publish(w, "PAY-1")
        pay = self.page(w, "7/PAY-1/PAY-1.md")
        self.assertTrue(pay.startswith("# PAY-1 · Change PAY-1\n"))  # v2.16: the same title in each App's space
        self.assertIn("- Apps: [OPS](../../../OPS/7/PAY-1/PAY-1.md), PAY", pay)
        ops = (w.ws / "published" / "OPS" / "7" / "PAY-1" / "PAY-1.md").read_text()
        self.assertTrue(ops.startswith("# PAY-1 · Change PAY-1\n"))
        self.assertIn("- Apps: OPS, [PAY](../../../PAY/7/PAY-1/PAY-1.md)", ops)
        self.assertIn("| [PAY-1](7/PAY-1.md) | Change PAY-1 |", (w.ws / "published" / "OPS" / "7.md").read_text())

    def test_a_field_mapping_is_the_current_one_of_its_method(self):
        w = Workspace(self.tmp)
        self.with_spec(w, SPEC_V2)
        listed = "# Solution\n\n" + MAPPINGS + "| mapping-create.md | pay-api POST /payments | AC-1 |\n"
        self.deliver(w, "PAY-1", {"mapping-create.md": MAPPING}, solution=listed)
        self.publish(w, "PAY-1")
        payments = self.page(w, "4.6/pay-api/post-payments.md")
        self.assertIn("## Field mapping\n\n| Field | Column | Rule |\n|---|---|---|\n"
                      "| `request.body.amount` | `PAYMENT.amount` | more than 0 |\n| `response.body.id` | `PAYMENT.id` | |\n",
                      payments)
        self.assertNotIn("AC-1", payments)  # acceptance criteria belong to the Intent, not to the method
        self.assertIn("Last changed by [PAY-1 · Change PAY-1](../../7/PAY-1/PAY-1.md)", payments)
        self.assertIn("## Field mapping\n\nNo field mapping yet.", self.page(w, "4.6/pay-api/get-payments.md"))
        intent = self.page(w, "7/PAY-1/PAY-1.md")
        self.assertIn("## Field mappings\n\n### POST /payments (pay-api)\n\nThe 1 of the method's 2 fields this Intent "
                      "changed, with the acceptance criteria each serves:\n\n| Field | Column | Rule | AC |\n|---|---|---|---|\n"
                      "| `request.body.amount` | `PAYMENT.amount` | more than 0 | AC-1 |\n", intent)
        self.assertNotIn("response.body.id", intent)  # v2.19: the whole method is on its own page
        self.assertIn("Whole method: [pay-api POST /payments](../../4.6/pay-api/post-payments.md)", intent)
        self.deliver(w, "PAY-2", {"mapping-create.md": MAPPING.replace("more than 0", "at least 1")}, solution=listed)
        self.publish(w, "PAY-2")
        payments = self.page(w, "4.6/pay-api/post-payments.md")
        self.assertIn("at least 1", payments)
        self.assertNotIn("more than 0", payments)
        self.assertIn("Last changed by [PAY-2 · Change PAY-2]", payments)
        self.merge_spec(w, "openapi: 3.0.0\npaths:\n  /orders:\n    get:\n      summary: list\n")
        self.deliver(w, "PAY-3")
        self.publish(w, "PAY-3")
        gone = self.page(w, "4.6/pay-api/post-payments.md")
        self.assertTrue(gone.startswith("# [DELETED] pay-api POST /payments\n"))
        self.assertIn("## Last field mapping\n\n| Field | Column | Rule |", gone)
        self.assertIn("at least 1", gone)

    def test_a_field_mapping_of_a_repo_without_a_spec_stays_on_the_intent_page(self):
        w = Workspace(self.tmp)
        self.deliver(w, "PAY-1", {"mapping-create.md": MAPPING},
                     solution="# Solution\n\n" + MAPPINGS + "| mapping-create.md | pay-api POST /payments | AC-1 |\n")
        self.publish(w, "PAY-1")
        intent = self.page(w, "7/PAY-1/PAY-1.md")
        self.assertIn("### POST /payments (pay-api)\n\nThe 1 of the method's 2 fields this Intent changed", intent)
        self.assertIn("| `request.body.amount` | `PAYMENT.amount` | more than 0 | AC-1 |", intent)
        self.assertNotIn("response.body.id", intent)
        self.assertIn("Whole method: `.software-factory/intents/", intent)
        self.assertIn("/PAY-1/design/mapping-create.md` in the Factory Workspace (pay-api has no `api_spec`", intent)
        current = json.loads((w.ws / ".software-factory" / "sds" / "PAY.json").read_text())["current"]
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
        payments = self.page(w, "4.6/pay-api/post-payments.md")
        self.assertIn("at least 1", payments)
        self.assertIn("Merged at Publish with the change PAY-1 made", payments)
        merged = self.page(w, "7/PAY-2/PAY-2.md")  # v2.19: the merged rows this Intent's ACs name, no design copy
        self.assertIn("The 2 of the method's 3 fields this Intent changed", merged)
        self.assertIn("| `request.body.amount` | `PAYMENT.amount` | at least 1 | AC-1 |", merged)
        self.assertIn("Merged at Publish with the change PAY-1 made, and approved by the DEV.", merged)
        self.assertNotIn("As this Intent's design left it", merged)
        current = json.loads((w.ws / ".software-factory" / "sds" / "PAY.json").read_text())["current"]
        read = {"PAY": {"component": None, "er": None,
                        "mappings": {"pay-api POST /payments": current["mappings"]["pay-api POST /payments"]["digest"]}}}
        self.deliver(w, "PAY-3", {"mapping-create.md": MAPPING}, solution=listed, read=read)
        self.publish(w, "PAY-3")  # designed from the current mapping: nothing to merge
        self.deliver(w, "PAY-4", {"mapping-create.md": MAPPING + extra}, solution=listed,
                     read={"PAY": {"component": None, "er": None}})
        self.publish(w, "PAY-4")  # designed before the factory recorded the mappings it read


ER_TABLES = ('erDiagram\n  %% table PAYMENT T "A payment a customer makes"\n  %% table STATUS R "The states of a payment"\n'
          '  PAYMENT {\n    bigint id PK "the payment"\n    varchar(20) status FK "values: NEW|PAID; its state"\n'
          '    decimal(12,2) fee "null: until it is priced"\n  }\n  STATUS {\n    varchar(20) code PK "the state"\n  }\n'
          '  STATUS ||--o{ PAYMENT : of\n')


class SDSTests(TempCase):
    """v2.16 (ADR-0019): the SDS in the Template Application Structure, per Service Request."""

    deliver = TechnicalRecordTests.deliver
    publish = TechnicalRecordTests.publish
    page = TechnicalRecordTests.page

    def sr(self, w: Workspace, iid: str, sr: str = "SR-1042", title: str = "Retry failed payments",
           squad: str = "SQ-PAY-Lyra", approach: str = "Retry a failed payment once, after a delay.") -> None:
        """Give a delivered Intent its Service Request, as intake records it, and a solution summary."""
        front = f"---\nid: {iid}\nsr: {sr}\nsr_title: {title}\nsr_url: https://example.com/service-requests/1042\n" \
                f"squad: {squad}\n---\n" if sr else ""
        w.write("intent.md", f"{front}# {iid}\n\n## Goal\n\nCustomers get their money through when a bank times out.\n", iid)
        w.write("solution.md", f"# Solution\n\n## Approach\n\n{approach}\n", iid)
        state_file = w.trail(iid) / "state.json"
        state = json.loads(state_file.read_text())
        state["solution_approved"] = {"by": "Dana Dev", "at": "2026-12-01T09:00:00+07:00"}
        state["verdict"] = {"result": "accept", "by": "Quinn QA", "at": "2026-12-03T10:00:00+07:00", "note": ""}
        state_file.write_text(json.dumps(state))
        git(w.ws, "add", "-A", ".software-factory/intents")
        git(w.ws, "commit", "--quiet", "-m", f"{iid}: its Service Request")

    def test_a_service_request_has_a_change_record_and_an_rfc(self):
        w = Workspace(self.tmp)
        self.deliver(w, "PAY-1", {"component-PAY.mmd": "flowchart LR\n  api --> bank\n", "er-PAY.mmd": ER_TABLES,
                                  "changes.md": "## component-PAY.mmd\n\n- added the bank\n\n## er-PAY.mmd\n\n"
                                                "- added PAYMENT\n"})
        self.sr(w, "PAY-1")
        self.assertEqual(w.run("status", "PAY-1")["service_request"],
                         {"id": "SR-1042", "title": "Retry failed payments", "squad": "SQ-PAY-Lyra", "found": True})
        self.publish(w, "PAY-1")
        self.deliver(w, "PAY-2", {"sequence-refund.mmd": "sequenceDiagram\n  A->>B: refund\n",
                                  "state-payment.mmd": "stateDiagram-v2\n  new --> paid\n"})
        self.sr(w, "PAY-2", squad="SQ-PAY-Vega", approach="Refund through the bank's API.")
        self.publish(w, "PAY-2")
        record = self.page(w, "7/SR-1042.md")
        self.assertTrue(record.startswith("# [SR-1042] – Retry failed payments\n\n> [!INFO] Generated"))
        for part in ("| **SR No.** | [SR-1042](https://example.com/service-requests/1042) |",
                     "| **Change Title** | Retry failed payments |", "| **PRD Deployment Date** | — |",
                     "| **Squad / Team** | SQ-PAY-Lyra, SQ-PAY-Vega |", "### 1. Key Changes",
                     "- [PAY-1 · Change PAY-1](SR-1042/PAY-1.md)",
                     "  - **Objective** — Customers get their money through when a bank times out.",
                     "  - **Change Description** — Retry a failed payment once, after a delay.",
                     "  - **Change Description** — Refund through the bank's API.",
                     "### 2. As-Is / To-Be", "`component-PAY.mmd`:\n\n- added the bank", "### 3. Impacted Areas",
                     "| **Function / Process** | PAY-1: Change PAY-1; PAY-2: Change PAY-2 |",
                     "| **Application / Component** | added the bank |", "| **API / Integration** | Sequence diagrams changed |",
                     "| **Data / Database** | added PAYMENT |", "### 4. Traceability",
                     "| **Change / Release** | — |", "| **SDS Updated** | 4.2, 4.3, 4.4 |",
                     "- PAY-1, first delivery, published", "### 5. Review & approval", "**Reviewed by:** —",
                     "**Status:** Pending Review"):
            self.assertIn(part, record)
        self.assertNotIn("No Service Request was found", record)
        history = self.page(w, "7.md")
        self.assertTrue(history.startswith("# 7. Change History & Traceability\n"))
        self.assertIn("**Status:** Pending Review / Approved / Live / Cancelled", history)  # the template's text
        self.assertIn("| SR No. | Change Title | PRD Deployment Date | Squad / Team | Impacted Areas | "
                      "SDS Sections Updated | Status |", history)
        self.assertIn("| [SR-1042](7/SR-1042.md) | Retry failed payments | — | SQ-PAY-Lyra, SQ-PAY-Vega | "
                      "Function / Process, Application / Component, API / Integration, Data / Database | 4.2, 4.3, 4.4 | "
                      "Pending Review |", history)
        self.assertNotIn("<link to the change record>", history)  # the template's example row isn't kept
        intent = self.page(w, "7/SR-1042/PAY-2.md")
        self.assertTrue(intent.startswith("# PAY-2 · Change PAY-2\n"))
        self.assertIn("- Service Request: [[SR-1042] – Retry failed payments](../SR-1042.md)", intent)
        rfc = self.page(w, "rfc/SR-1042.md")
        self.assertTrue(rfc.startswith("# RFC No. [SR-1042]\n"))
        for part in ("## Implementation", "api --> bank", "- [Sequence Diagram-RFC No. [SR-1042]](SR-1042-sequence.md)",
                     "- [ER Diagram-RFC No. [SR-1042]](SR-1042-er.md)",
                     "- [Flow Diagram-RFC No. [SR-1042]](SR-1042-flow.md)", "## List of approvers",
                     "| Solution approved (PAY-1) | Dana Dev | 01 Dec 2026 |", "| Verdict accepted (PAY-2) | Quinn QA | 03 Dec 2026 |",
                     "## Co-authors"):
            self.assertIn(part, rfc)
        self.assertIn("A->>B: refund", self.page(w, "rfc/SR-1042-sequence.md"))
        self.assertIn("new --> paid", self.page(w, "rfc/SR-1042-flow.md"))
        er = self.page(w, "rfc/SR-1042-er.md")
        self.assertIn("## ER diagram after the Service Request", er)
        self.assertIn("- added PAYMENT", er)
        self.assertIn("[RFC No. [SR-1042]](rfc/SR-1042.md) · Retry failed payments", self.page(w, "4.2.md"))
        dictionary = self.page(w, "4.4.md")
        self.assertTrue(dictionary.startswith("# 4.4 Data Dictionary/Data Catalogue\n"))
        for part in ("**Type:** M = Master, L = Log, T = Transaction, C = Config, R = Reference, I = Interface",
                     "| No | Table | Description | Type |", "| 1 | PAYMENT | A payment a customer makes | T |",
                     "| 2 | STATUS | The states of a payment | R |",
                     "| Entity Name | Attribute Name | Data type | Length | Description | Required | Additional (accept values) |",
                     "| PAYMENT | id | bigint |  | the payment | PK |  |",
                     "| PAYMENT | status | varchar | 20 | its state | Y | NEW, PAID |",
                     "| PAYMENT | fee | decimal | 12,2 | until it is priced |  |  |"):
            self.assertIn(part, dictionary)
        ledger = json.loads((w.ws / ".software-factory" / "sds" / "PAY.json").read_text())
        self.assertEqual(ledger["current"]["service_requests"]["SR-1042"]["intents"], ["PAY-1", "PAY-2"])

    def test_an_intent_without_a_service_request_stands_in_for_one(self):
        w = Workspace(self.tmp)
        self.deliver(w, "PAY-1")
        self.publish(w, "PAY-1")
        record = json.loads((w.trail() / "publish.json").read_text())
        self.assertIn("no Service Request was found for PAY-1", record["targets"]["local:PAY"]["note"])
        record = self.page(w, "7/PAY-1.md")
        self.assertTrue(record.startswith("# [PAY-1] – Change PAY-1\n"))
        self.assertIn("No Service Request was found for PAY-1", record)
        self.assertIn("| **Squad / Team** | — |", record)
        self.assertTrue((w.ws / "published" / "PAY" / "7" / "PAY-1" / "PAY-1.md").exists())

    def test_a_child_intent_takes_its_parents_service_request(self):
        # walkthrough (PAY-6.1): scope leaves the child's sr fields empty; status shows the one it is filed under
        w = Workspace(self.tmp)
        w.to_split()
        w.write("intent.md", intent_md(acs=("AC-1", "AC-2", "AC-3")).replace(
            "complexity:\n", "complexity:\nsr: SR-1042\nsr_title: Retry failed payments\nsquad: SQ-PAY-Lyra\n"))
        w.breakdown([("PAY-1.1", "AC-1, AC-2", "–"), ("PAY-1.2", "AC-3", "PAY-1.1")])
        w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved as proposed")
        w.write("intent.md", intent_md().replace("id: PAY-1\n", "id: PAY-1.1\n"), "PAY-1.1")
        self.assertEqual(w.run("status", "PAY-1.1")["service_request"],
                         {"id": "SR-1042", "title": "Retry failed payments", "squad": "SQ-PAY-Lyra", "found": True})
        w.write("intent.md", intent_md(), "PAY-1")  # no SR anywhere: the parent stands in for one
        self.assertEqual(w.run("status", "PAY-1.2")["service_request"],
                         {"id": "PAY-1", "title": "", "squad": "", "found": False})

    def test_the_change_record_summarises_without_breaking_its_markdown(self):
        # walkthrough (PAY-6.1): items of a What changed list, the notes on how it was drawn left out, cut at a word
        changes = ("- **Added:** the notes module, called by the server\n  for POST notes.\n"
                   "- **Drawn from the code:** PAY had no component diagram, so the rest is the App as it is.\n"
                   "- **Removed:** the old cache.\n")
        self.assertEqual(techrecord._flat(changes), "**Added:** the notes module, called by the server for POST "
                                                    "notes.; **Removed:** the old cache.")
        long = "A new module owns the notes database. " + "It validates and stores each note in one go " * 12
        clipped = techrecord._first_paragraph(long, 70)
        self.assertEqual(clipped, "A new module owns the notes database. …")
        words = techrecord._first_paragraph("word " * 100, 50)
        self.assertTrue(words.endswith("word …") and len(words) <= 50, words)

    def test_intake_records_only_a_service_request_number(self):
        w = Workspace(self.tmp)
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", "--source", str(w.source))
        w.write("source.md", "story")
        w.write("intent.md", intent_md().replace("complexity:\n", "complexity:\nsr: CHG-3001\n"))
        w.write("readiness.md", READY)
        self.assertIn("sr 'CHG-3001' is a Service Request number",
                      w.run("intent", "advance", "PAY-1", "verified", ok=False)["error"])
        w.write("intent.md", intent_md().replace("complexity:\n", "complexity:\nsr: SR-2051\nsquad: SQ-PAY-Lyra\n"))
        w.run("intent", "advance", "PAY-1", "verified")

    def test_an_er_diagram_names_each_tables_type(self):
        from factoryctl import erd
        self.assertEqual(erd.table_problems("er-PAY.mmd", ER_TABLES), [])
        bare = ER_TABLES.replace('  %% table STATUS R "The states of a payment"\n', "")
        self.assertIn("for STATUS", erd.table_problems("er-PAY.mmd", bare)[0])
        wrong = ER_TABLES.replace("%% table STATUS R", "%% table STATUS X")
        self.assertIn("the table type of STATUS is X", erd.table_problems("er-PAY.mmd", wrong)[0])
        unknown = ER_TABLES + '  %% table LEDGER L "gone"\n'
        self.assertIn("'%% table LEDGER' names no entity", erd.table_problems("er-PAY.mmd", unknown)[0])
        self.assertIn("needs its description", erd.table_problems("er-PAY.mmd", ER_TABLES.replace(
            ' "The states of a payment"', ""))[0])

    def test_review_and_release_are_recorded_on_a_branch_of_their_own(self):
        w = Workspace(self.tmp)
        self.deliver(w, "PAY-1")
        self.sr(w, "PAY-1", sr="SR-1")
        self.publish(w, "PAY-1")
        self.assertIn("no App's SDS", w.run("publish", "review", "SR-2", "--by", "Lee Lead", ok=False)["error"])
        result = w.run("publish", "review", "SR-1", "--by", "Lee Lead", "--date", "2026-12-10")
        self.assertEqual((result["branch"], result["apps"]), ("chore/sds-SR-1-review", ["PAY"]))
        self.assertEqual(gitutil.current_branch(w.ws), "main")  # the checkout stays where it was
        self.assertEqual(git(w.ws, "status", "--porcelain").strip(), "")
        page = git(w.ws, "show", "chore/sds-SR-1-review:published/PAY/7/SR-1.md")
        self.assertIn("**Reviewed by:** Lee Lead", page)
        self.assertIn("**Review Date:** 10 Dec 2026", page)
        self.assertIn("**Status:** Approved", page)
        self.assertIn("| Approved |", git(w.ws, "show", "chore/sds-SR-1-review:published/PAY/7.md"))
        self.assertIn("already exists", w.run("publish", "review", "SR-1", "--by", "Lee Lead", ok=False)["error"])
        self.deliver(w, "PAY-2")  # another Intent of the Service Request waits for the review to merge
        self.sr(w, "PAY-2", sr="SR-1")
        w.run("intent", "checkout", "PAY-2")
        self.assertIn("chore/sds-SR-1-review", w.run("publish", "plan", "PAY-2", ok=False)["error"])
        git(w.ws, "switch", "--quiet", "main")
        git(w.ws, "merge", "--quiet", "--no-ff", "-m", "merge the review", "chore/sds-SR-1-review")
        self.publish(w, "PAY-2")
        record = self.page(w, "7/SR-1.md")
        self.assertIn("**Reviewed by:** Lee Lead", record)  # kept
        self.assertIn("**Status:** Pending Review", record)  # a new Intent is reviewed again
        self.assertIn("is a Change Number", w.run("publish", "release", "SR-1", "--change", "SR-1",
                                                   "--date", "2027-01-15", ok=False)["error"])
        self.assertIn("YYYY-MM-DD", w.run("publish", "release", "SR-1", "--change", "CHG-3001", "--date", "15/1",
                                           ok=False)["error"])
        result = w.run("publish", "release", "SR-1", "--change", "CHG-3001", "--date", "2027-01-15")
        self.assertEqual(result["branch"], "chore/sds-SR-1-release-CHG-3001")
        git(w.ws, "merge", "--quiet", "--no-ff", "-m", "merge the release", result["branch"])
        record = self.page(w, "7/SR-1.md")
        for part in ("| **PRD Deployment Date** | 15 Jan 2027 |", "| **Change / Release** | CHG-3001 (15 Jan 2027) |",
                     "**Status:** Live"):
            self.assertIn(part, record)
        self.assertIn("| 15 Jan 2027 |", self.page(w, "7.md"))
        self.deliver(w, "PAY-3")  # merged into main, not published: the review waits for it
        self.sr(w, "PAY-3", sr="SR-1")
        branch = w.run("status", "PAY-3")["workspace_branch"]
        git(w.ws, "switch", "--quiet", "main")
        git(w.ws, "merge", "--quiet", "--no-ff", "-m", "merge PAY-3's trail", branch)
        error = w.run("publish", "release", "SR-1", "--change", "CHG-3002", "--date", "2027-02-01", ok=False)["error"]
        self.assertIn("SR-1: not published yet on main: PAY-3 (merged). Nothing was recorded: deliver it first", error)
        self.assertEqual(git(w.ws, "branch", "--list", "chore/sds-SR-1-release-CHG-3002"), "")

    def test_a_review_is_written_to_confluence_through_the_same_loop(self):
        w = Workspace(self.tmp, knowledge='[sources]\natlassian_site = "example.atlassian.net"\n\n[publish]\ntarget = "confluence"\nmermaid_extension = "app-1/env-1/static/mermaid-diagram"')
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('prefix = "pay-"', 'prefix = "pay-"\nconfluence_root = "100"\n'
                                                                  'confluence_space = "PAY"'))
        git(w.ws, "commit", "--quiet", "-am", "on Confluence")
        self.deliver(w, "PAY-1")
        self.sr(w, "PAY-1", sr="SR-1")
        w.run("intent", "checkout", "PAY-1")
        w.run("publish", "plan", "PAY-1")
        ids: dict[str, str] = {}
        while not (step := w.run("publish", "next", "PAY-1", "PAY"))["done"]:
            ids.setdefault(step["key"], str(300 + len(ids)))
            w.run("publish", "page", "PAY-1", "PAY", step["key"], "--page-id", ids[step["key"]])
        w.run("publish", "mark", "PAY-1", "confluence:PAY", "ok")
        w.run("publish", "mark", "PAY-1", "record:stories/PAY-1.delivery.md", "ok")
        w.merge()
        w.run("publish", "review", "SR-1", "--by", "Lee Lead")
        given = w.run("publish", "pages", "SR-1", "PAY")  # v2.31: both at once, updated in place
        self.assertEqual([(p["key"], p["page_id"]) for p in given["pages"]],
                         [("intents", ids["intents"]), ("sr:SR-1", ids["sr:SR-1"])])
        keys = []
        while not (step := w.run("publish", "next", "SR-1", "PAY"))["done"]:
            keys.append(step["key"])
            self.assertEqual(step["page_id"], ids[step["key"]])  # written before, updated in place
            self.assertIn("Approved", step["html"])
            recorded = w.run("publish", "page", "SR-1", "PAY", step["key"], "--page-id", step["page_id"], "--next")
            following = w.run("publish", "next", "SR-1", "PAY")
            self.assertEqual(recorded["next_page"], {k: following[k] for k in recorded["next_page"]})  # v2.30
        self.assertEqual(keys, ["intents", "sr:SR-1"])  # Test Coverage didn't change
        self.assertIn("merge the pull request of chore/sds-SR-1-review",
                      w.run("publish", "mark", "SR-1", "confluence:PAY", "ok")["next"])

    def test_a_technical_record_from_before_v2_16_moves_in_place(self):
        w = Workspace(self.tmp, knowledge='[sources]\natlassian_site = "example.atlassian.net"\n\n[publish]\ntarget = "confluence"\nmermaid_extension = "app-1/env-1/static/mermaid-diagram"')
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('prefix = "pay-"', 'prefix = "pay-"\nconfluence_root = "100"\n'
                                                                  'confluence_space = "PAY"'))
        git(w.ws, "commit", "--quiet", "-am", "on Confluence")
        self.deliver(w, "PAY-1")
        w.run("intent", "checkout", "PAY-1")
        w.run("publish", "plan", "PAY-1")  # then the ledger as a v2.15 Publish left it: every page written
        old = {"architecture": "201", "er": "202", "apis": "203", "intents": "204", "tests": "205", "intent:PAY-1": "206"}
        ledger = json.loads((w.ws / ".software-factory" / "sds" / "PAY.json").read_text())
        ledger.pop("layout")
        ledger["pages"]["confluence"] = {k: {"id": v, "title": f"PAY · {k}", "digest": "old"} for k, v in old.items()}
        legacy = w.ws / ".software-factory" / "technical-record" / "PAY.json"
        legacy.parent.mkdir()
        legacy.write_text(json.dumps(ledger))
        shutil.rmtree(w.ws / ".software-factory" / "sds")
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "as before v2.16")
        planned = w.run("publish", "plan", "PAY-1")
        self.assertFalse(legacy.exists())  # read from technical-record/, written to sds/
        self.assertTrue((w.ws / ".software-factory" / "sds" / "PAY.json").exists())
        self.assertEqual(git(w.ws, "status", "--porcelain", "--", ".software-factory/technical-record"), "")
        moves = {p["key"]: p for p in planned["moves"]["PAY"]}
        self.assertEqual(moves["architecture"]["renamed_from"], "PAY · architecture")
        self.assertTrue(moves["architecture"]["moved"])  # under 4. Implementation now
        self.assertTrue(moves["intent:PAY-1"]["moved"])  # under its change record
        self.assertNotIn("moved", moves["intents"])  # page 7 stays under the root
        step = w.run("publish", "next", "PAY-1", "PAY")
        self.assertEqual((step["key"], step["adopt"]), ("4-implementation", "keep"))
        w.run("publish", "page", "PAY-1", "PAY", "4-implementation", "--page-id", "190")
        step = w.run("publish", "next", "PAY-1", "PAY")
        self.assertEqual((step["key"], step["page_id"], step["parent_id"], step["title"], step.get("move")),
                         ("architecture", "201", "190", "4.2 Application Architecture", True))

    def test_a_change_number_is_the_service_desks_own(self):
        from factoryctl import intentbranch, sds
        for number in ("CHG-3001", "CHG0030001", "REL-7"):
            self.assertTrue(sds.CHN_RE.match(number), number)
            found = intentbranch.SDS_BRANCH_RE.match(f"chore/sds-SR-1-release-{number}")
            self.assertEqual((found["sr"], found["chn"]), ("SR-1", number))
        for number in ("SR-1", "chg-1", "CHG-", "3001", "CHG-1/../x"):
            self.assertFalse(sds.CHN_RE.match(number), number)

    def test_the_template_pages_a_space_lacks_are_created_once(self):
        w = Workspace(self.tmp)
        result = w.run("sds", "scaffold", "PAY", "--have", "1-overview,1-1-business-objective")
        keys = [p["key"] for p in result["pages"]]
        self.assertEqual(keys[0], "root")
        self.assertEqual(result["pages"][0]["title"], "Application Structure - PAY")
        self.assertNotIn("1-overview", keys)
        self.assertIn("4-implementation", keys)
        self.assertNotIn("4-2-application-architect", keys)
        self.assertFalse(any("[AAA-01]" in p["title"] or "[SR-000001]" in p["title"] for p in result["pages"]))
        self.assertEqual([p["key"] for p in result["pages"] if not p["html"].strip()], [])  # v2.31: no empty body
        history = next(p for p in result["pages"] if p["key"] == "7-change-history")
        self.assertTrue(history["publish"])
        self.assertIn("Live Document", history["html"])
        sla = next(p for p in result["pages"] if p["key"] == "6-sla")
        self.assertIn("SLA (Monthly)", sla["html"])
        self.assertIn("template doesn't have", w.run("sds", "scaffold", "PAY", "--have", "9-x", ok=False)["error"])
        w.run("sds", "page", "PAY", "root", "--page-id", "555")
        w.run("sds", "page", "PAY", "4-implementation", "--page-id", "556")
        self.assertEqual(cfgmod.load(w.ws).root_page("PAY"), "555")
        keys = [p["key"] for p in w.run("sds", "scaffold", "PAY")["pages"]]
        self.assertNotIn("root", keys)
        self.assertNotIn("4-implementation", keys)
        self.assertIn("isn't a page of the template", w.run("sds", "page", "PAY", "4.2", "--page-id", "1", ok=False)["error"])
        ledger = json.loads((w.ws / ".software-factory" / "sds" / "PAY.json").read_text())
        self.assertEqual(ledger["template"], {"root": "555", "4-implementation": "556"})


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
        self.assertEqual(self.log(w, ".software-factory/intents/PAY-E1/PAY-1")[:2], ["PAY-1: gathered → verified", "PAY-1: created (gathered)"])
        files = git(w.ws, "show", "--name-only", "--format=", "HEAD").split()
        self.assertEqual(sorted(files), sorted(f".software-factory/intents/PAY-E1/PAY-1/{n}" for n in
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
        self.assertIn(".software-factory/intents/PAY-E1/PAY-1/source.md matches secret pattern #1", warning)
        self.assertNotIn("BEGIN RSA", warning)
        self.assertEqual(self.log(w, ".software-factory/intents/PAY-E1/PAY-1"), ["PAY-1: created (gathered)"])
        w.write("source.md", "story\n[key removed]\n")
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", "impact")
        w.run("intent", "advance", "PAY-1", "analysed")
        self.assertEqual(self.log(w, ".software-factory/intents/PAY-E1/PAY-1")[:2], ["PAY-1: verified → analysed",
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
        self.assertEqual(self.log(w, ".software-factory/intents/PAY-E1/PAY-1")[0], "PAY-1: building → escalated")

    def test_init_stops_ignoring_trails_in_an_older_workspace(self):
        w = Workspace(self.tmp)
        old = ("node_modules/\n\n# Software Factory: Intent Trails and KB caches are "
               "local working state\n.software-factory/intents/\n.software-factory/cache/\n")
        (w.ws / ".gitignore").write_text(old)
        self.assertEqual(by_id(w.run("preflight", ok=False))["gitignore"]["status"], "fail")
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", "--source", str(w.source))
        self.assertIn("is gitignored by an older factory block", " ".join(
            w.run("intent", "new", "PAY-2", "--kind", "story", "--title", "x", "--source", str(w.source))["warnings"]))
        result = w.run("workspace", "init")  # v2.22: a .gitignore that was there is updated, not created
        self.assertEqual((result["created"], result["updated"]),
                         ([], [".gitignore (Intent Trails are now committed)", ".gitignore (9 lines added)"]))
        self.assertIn("updated: .gitignore (Intent Trails are now committed)", result["message"])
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
            self.assertIn(".software-factory/intents/PAY-E1/PAY-1/state.json has git conflict markers", error)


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
        self.assertEqual(git(w.ws, "log", "-1", "--format=%s", "--", ".software-factory/intents/PAY-E1/PAY-1"),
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
        w.run("proof", "run", "PAY-1")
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
        self.assertEqual(result["repos"]["pay-api"]["patch"], ".software-factory/intents/PAY-E1/PAY-1/review/fix-pay-api.patch")
        git(w.ws / "pay-api", "add", "-A")
        git(w.ws / "pay-api", "commit", "--quiet", "-m", "PAY-1: fix F-001")  # helper.py was reviewed untracked
        w.reviewed()  # the first fix's review, without which the next fix diff is refused (v2.27)
        w.change("src/app.py", "def run():\n    return 4\n")  # a second fix: only it is new
        w.run("diff", "PAY-1", "--since-review")
        patch = (w.trail() / "review" / "fix-pay-api.patch").read_text()
        self.assertIn("+    return 4", patch)
        self.assertNotIn("h = 1", patch)


class LensCheckedTests(TempCase):  # v2.27, ADR-0028
    def building(self) -> Workspace:
        w = Workspace(self.tmp)
        w.auto_review = False
        w.to_building()
        w.change("src/app.py", "def run():\n    return 2\n")
        w.change("src/gen.py", "g = 1\n")
        return w

    def record(self, w: Workspace, text: str, *extra: str, lens: str = "quick", ok: bool = True) -> dict:
        report = self.tmp / "report.md"
        report.write_text(text, encoding="utf-8")
        return w.run("review", "checked", "PAY-1", "--lens", lens, "--report", str(report), *extra, ok=ok)

    def gate(self, w: Workspace) -> str:
        return " ".join(w.run("gate", "run", "PAY-1")["checks"]["review"]["problems"])

    ALL = "Checked:\n- pay-api/src/app.py\n- pay-api/src/gen.py\n"

    def test_the_gate_needs_a_recorded_review(self):
        w = self.building()
        self.assertIn("no Code Review is recorded", self.gate(w))
        self.assertIn("run review depth first", self.record(w, self.ALL, ok=False)["error"])
        result = w.run("review", "depth", "PAY-1")
        self.assertEqual(list(result["lenses"]), ["quick"])
        self.assertIn("no report of the quick lens", self.gate(w))
        self.record(w, self.ALL)
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])

    def test_files_left_out_are_named_and_a_second_report_adds_to_the_first(self):
        w = self.building()
        w.run("review", "depth", "PAY-1")
        report = "- [advisory] pay-api/src/gen.py:1 — odd name (bug)\n\nChecked:\n- `pay-api/src/app.py`\n- pay-api/src/caller.py\n"
        result = self.record(w, report, ok=False)
        self.assertEqual(result["missing"], ["pay-api/src/gen.py"])  # a finding about it isn't a check of it
        self.assertIn("quick lens didn't account for pay-api/src/gen.py", self.gate(w))
        result = self.record(w, "Skipped:\n- pay-api/src/gen.py\n", ok=False)
        self.assertEqual(result["unexplained"], ["pay-api/src/gen.py"])
        result = self.record(w, "**Skipped:**\n\n- pay-api/src/gen.py (generated code)\n")
        self.assertEqual((result["missing"], result["skipped"]), ([], {"pay-api/src/gen.py": "generated code"}))
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])

    def test_every_lens_of_the_depth_is_needed(self):
        w = self.building()
        w.change("src/app.py", "x = 1\n" * 301)
        w.run("review", "depth", "PAY-1")
        self.assertIn("isn't a lens of this thorough review", self.record(w, self.ALL, ok=False)["error"])
        for lens in ("blind-hunter", "edge-case-hunter", "verification-gap"):
            self.record(w, self.ALL, lens=lens)
        self.assertEqual(self.gate(w), "no report of the intent-alignment lens is recorded")
        self.record(w, self.ALL, lens="intent-alignment")
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])

    def test_a_fix_diff_is_reviewed_before_the_next_one(self):
        w = self.building()
        w.run("review", "depth", "PAY-1")
        self.record(w, self.ALL)
        w.run("diff", "PAY-1", "--since-review")  # nothing changed: nothing to review
        self.assertIn("no fix diff", self.record(w, self.ALL, "--fix", ok=False)["error"])
        w.change("src/app.py", "def run():\n    return 3\n")
        w.run("diff", "PAY-1", "--since-review")
        self.assertIn("isn't reviewed yet", w.run("diff", "PAY-1", "--since-review", ok=False)["error"])
        self.assertIn("fix diff: no report of the quick lens", self.gate(w))
        self.record(w, "Checked:\n- pay-api/src/app.py\n", "--fix")
        w.run("diff", "PAY-1", "--since-review")
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])

    def test_a_review_from_before_a_reject_does_not_count(self):
        w = self.building()
        w.run("review", "depth", "PAY-1")
        self.record(w, self.ALL)
        state = json.loads((w.trail() / "state.json").read_text())
        state["review_depth"]["at"] = "2026-01-01T00:00:00+00:00"
        self.assertIn("since the solution was approved again", review.problems(state)[0])
        state["history"].append({"from": "in-review", "to": "building", "by": "dev", "at": "2026-01-02T00:00:00+00:00"})
        self.assertIn("since a reject Verdict", review.problems(state)[0])

    def test_a_review_from_before_v2_27_passes(self):
        w = self.building()
        w.run("review", "depth", "PAY-1")
        path = w.trail() / "state.json"
        state = json.loads(path.read_text())
        del state["review_depth"]["lenses"]
        path.write_text(json.dumps(state))
        w.change("src/app.py", "def run():\n    return 3\n")
        w.run("diff", "PAY-1", "--since-review")  # its fixes aren't held to it either
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])

    def test_an_empty_diff_needs_no_lens(self):
        w = Workspace(self.tmp)
        w.auto_review = False
        w.to_building()
        self.assertEqual(w.run("review", "depth", "PAY-1")["lenses"], {})
        self.assertEqual(self.gate(w), "")

    def test_names_that_start_alike_and_thai_names(self):
        files = ["a/x", "a/x y.py", "a/ชำระ เงิน.md"]
        read, skipped, _ = review.parse_report("Checked:\n- a/x y.py\n- a/ชำระ เงิน.md:12\n\nSkipped:\n- a/x — generated\n", files)
        self.assertEqual((read, skipped), ({"a/x y.py", "a/ชำระ เงิน.md"}, {"a/x": "generated"}))
        w = self.building()
        w.change("src/ชำระ.py", "a = 1\n")
        w.run("review", "depth", "PAY-1")
        self.assertIn("b/src/ชำระ.py", (w.trail() / "review" / "diff-pay-api.patch").read_text(encoding="utf-8"))

    def test_a_report_from_standard_input(self):
        w = self.building()
        w.run("review", "depth", "PAY-1")
        with mock.patch("sys.stdin", io.TextIOWrapper(io.BytesIO(self.ALL.encode()), encoding="cp1252")):
            self.assertEqual(w.run("review", "checked", "PAY-1", "--lens", "quick", "--report", "-")["missing"], [])

    def test_every_report_is_kept_and_listed(self):  # v2.29, ADR-0030
        w = self.building()
        w.run("review", "depth", "PAY-1")
        self.assertIn("No lens report", w.run("review", "reports", "PAY-1")["message"])
        first = "- [advisory] pay-api/src/gen.py:1 — odd name (bug)\n* **[Blocking]** pay-api/src/app.py:2 — x (AC-1)\n\nChecked:\n- pay-api/src/app.py\n"
        result = self.record(w, first, ok=False)
        self.assertEqual((result["file"], result["findings"], result["via"]), ("review/reports/01-quick.md", 2, "lens"))
        self.assertEqual((w.trail() / result["file"]).read_text(encoding="utf-8"), first)
        self.record(w, "No findings.\n\nChecked:\n- pay-api/src/gen.py", "--via", "relayed")
        w.change("src/app.py", "def run():\n    return 3\n")
        w.run("diff", "PAY-1", "--since-review")
        self.record(w, "Checked:\n- pay-api/src/app.py\n", "--fix", "--via", "inline")
        w.run("review", "depth", "PAY-1")  # starts the lenses again, and keeps what was reported
        listed = w.run("review", "reports", "PAY-1")
        self.assertEqual([(r["file"][15:], r["via"], r["findings"]) for r in listed["reports"]],
                         [("01-quick.md", "lens", 2), ("02-quick.md", "relayed", 0), ("03-quick-fix.md", "inline", 0)])
        self.assertRegex(listed["message"], r"03-quick-fix.md` \| quick \| fix \| \d{4}-\d\d-\d\d \d\d:\d\d \| reviewed by the main")
        self.assertIn("are for review checked", w.run("review", "depth", "PAY-1", "--via", "lens", ok=False)["error"])

    def test_a_report_file_and_its_findings(self):  # v2.30, ADR-0031
        w = self.building()
        path = Path(w.run("review", "depth", "PAY-1")["report_files"]["quick"])
        self.assertIn("cannot read the report", w.run("review", "checked", "PAY-1", "--lens", "quick", ok=False)["error"])
        path.write_text("- [blocking] pay-api/src/app.py:2 — runs `git push`\n  on every call (AC-1)\n"
                        "- **[advisory]** pay-api/src/gen.py:1 — odd name (bug)\n\n" + self.ALL, encoding="utf-8")
        result = w.run("review", "checked", "PAY-1", "--lens", "quick")
        self.assertEqual([(f["id"], f["severity"]) for f in result["added"]], [("F-001", "blocking"), ("F-002", "advisory")])
        self.assertFalse(path.exists())  # recorded once: a lens that is stopped later can't hand it over again
        found = w.run("finding", "list", "PAY-1")["findings"]
        self.assertEqual([(f["source"], f["text"]) for f in found],
                         [("code-review", "quick: pay-api/src/app.py:2 — runs `git push`\n  on every call (AC-1)"),
                          ("code-review", "quick: pay-api/src/gen.py:1 — odd name (bug)")])
        w.change("src/app.py", "def run():\n    return 3\n")
        fix = Path(w.run("diff", "PAY-1", "--since-review")["report_files"]["quick"])
        self.assertNotEqual(fix, path)
        fix.write_text("Checked:\n- pay-api/src/app.py\n", encoding="utf-8")
        self.assertEqual(w.run("review", "checked", "PAY-1", "--lens", "quick", "--fix")["added"], [])
        path.write_text("left by a lens that was stopped", encoding="utf-8")
        w.run("review", "depth", "PAY-1")
        self.assertFalse(path.exists())

    def test_each_role_gets_its_inputs_in_one_file(self):  # v2.30, ADR-0032
        w = self.building()
        w.change("src/app.py", "x = 1\n" * 301)
        given = w.run("review", "depth", "PAY-1")["input_files"]
        self.assertEqual(list(given), list(review.LENSES["thorough"]))
        text = {lens: Path(path).read_text(encoding="utf-8") for lens, path in given.items()}
        for lens in text:
            self.assertIn("diff-pay-api.patch =====", text[lens])
            self.assertIn(f"lenses/{lens}.md =====", text[lens])
        self.assertNotIn("intent.md =====", text["blind-hunter"])  # it judges from the code alone
        self.assertLess(text["edge-case-hunter"].index(".patch ====="), text["edge-case-hunter"].index("intent.md ====="))
        self.record(w, "- [blocking] pay-api/src/app.py:2 — odd (bug)\n\n" + self.ALL, lens="blind-hunter")
        fixer = Path(w.run("inputs", "PAY-1", "fixer")["file"]).read_text(encoding="utf-8")
        for name in ("implementing.md", "intent.md", "solution.md", "plan.json", "findings.json"):
            self.assertIn(f"{name} =====", fixer)
        self.assertIn("implementing.md", Path(w.run("inputs", "PAY-1", "implementer")["file"]).read_text(encoding="utf-8"))
        self.assertIn("tech-review.md", Path(w.run("inputs", "PAY-1", "technical-reviewer")["file"]).read_text(encoding="utf-8"))
        self.assertIn("no role", w.run("inputs", "PAY-1", "dev", ok=False)["error"])
        self.assertIn("--fix is for the quick lens", w.run("inputs", "PAY-1", "fixer", "--fix", ok=False)["error"])
        for lens in ("edge-case-hunter", "verification-gap", "intent-alignment"):
            self.record(w, self.ALL, lens=lens)
        w.change("src/big.py", "y = 1\n" * 12000)
        big = w.run("diff", "PAY-1", "--since-review")["input_files"]["quick"]
        self.assertIn("Not copied, open it yourself", Path(big).read_text(encoding="utf-8"))
        self.assertNotIn("inputs", git(w.ws, "status", "--porcelain", "-uall"))

    def test_findings_of_lenses_that_report_together(self):  # v2.30
        w = self.building()
        w.change("src/app.py", "x = 1\n" * 301)
        files = w.run("review", "depth", "PAY-1")["report_files"]
        for lens, path in files.items():
            Path(path).write_text(f"- [advisory] pay-api/src/gen.py:1 — {lens} one\n- [advisory] pay-api/src/gen.py:1 — two\n\n" + self.ALL)
        running = [subprocess.Popen([str(ROOT / "skills/factory/scripts/factoryctl"), "review", "checked", "PAY-1", "--lens", lens],
                                    cwd=w.ws, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for lens in files]
        self.assertEqual([p.wait(timeout=60) for p in running], [0] * 4)
        self.assertEqual([f["id"] for f in w.run("finding", "list", "PAY-1")["findings"]], [f"F-{n:03d}" for n in range(1, 9)])

    def test_several_findings_are_triaged_and_resolved_together(self):  # v2.30
        w = self.building()
        for text in ("a", "b", "c"):
            w.run("finding", "add", "PAY-1", "--severity", "advisory", "--source", "code-review", "--text", text)
        path = self.tmp / "triage.json"

        def triage(*entries: dict, ok: bool = True) -> dict:
            path.write_text(json.dumps(entries), encoding="utf-8")
            return w.run("finding", "triage", "PAY-1", "--file", str(path), ok=ok)

        real = {"verdict": "real", "route": "patch", "group": "g"}
        error = triage({"id": "F-001", **real}, {"id": "F-002", "verdict": "false"}, {"id": "F-009", **real}, ok=False)["error"]
        self.assertIn("F-002: a false Finding needs --note", error)
        self.assertIn("no Finding F-009", error)
        self.assertNotIn("verdict", w.run("finding", "list", "PAY-1")["findings"][0])  # all or none
        done = triage({"id": "F-001", **real}, {"id": "F-002", **real}, {"id": "F-003", "verdict": "false", "note": "app.py:2 checks it"})
        self.assertEqual([f["verdict"] for f in done["triaged"]], ["real", "real", "false"])
        triage({"id": "F-001", **real, "route": "bad-plan"}, {"id": "F-002", **real, "route": "bad-plan"})  # the whole group moves
        self.assertIn("one root cause has one route", triage({"id": "F-001", **real}, ok=False)["error"])
        self.assertIn("unknown rout", triage({"id": "F-001", "rout": "patch"}, ok=False)["error"])
        self.assertIn("more than once", triage({"id": "F-001", **real}, {"id": "F-001", **real}, ok=False)["error"])
        self.assertIn("not both", w.run("finding", "triage", "PAY-1", "F-001", "--file", str(path), ok=False)["error"])
        self.assertIn("needs a Finding", w.run("finding", "triage", "PAY-1", ok=False)["error"])
        self.assertIn("no Finding F-009", w.run("finding", "resolve", "PAY-1", "F-001", "F-009", ok=False)["error"])
        w.run("finding", "resolve", "PAY-1", "F-001", "F-002", "--note", "one cause")
        self.assertEqual([f["status"] for f in w.run("finding", "list", "PAY-1")["findings"]], ["resolved", "resolved", "open"])

    def test_an_empty_report_is_no_report(self):  # v2.29: a lens that was stopped
        w = self.building()
        w.run("review", "depth", "PAY-1")
        self.assertIn("has reviewed nothing", self.record(w, " \n", ok=False)["error"])
        self.assertFalse((w.trail() / "review" / "reports").exists())
        self.assertIn("no report of the quick lens", self.gate(w))

    def test_lenses_that_report_at_the_same_moment_are_all_recorded(self):  # v2.29
        w = self.building()
        w.change("src/app.py", "x = 1\n" * 301)
        w.run("review", "depth", "PAY-1")
        lenses = review.LENSES["thorough"]
        for _ in range(3):
            running = [subprocess.Popen([str(ROOT / "skills/factory/scripts/factoryctl"), "review", "checked", "PAY-1",
                                         "--lens", lens, "--report", "-"], cwd=w.ws, stdin=subprocess.PIPE,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for lens in lenses]
            for p in running:
                p.stdin.write(self.ALL.encode())
                p.stdin.close()
            self.assertEqual([p.wait(timeout=60) for p in running], [0] * 4)
        reports = w.run("review", "reports", "PAY-1")["reports"]
        self.assertEqual((len(reports), len({r["file"] for r in reports})), (12, 12))
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])
        self.assertNotIn("locks", git(w.ws, "status", "--porcelain", "-uall"))

    def test_the_review_record_changes_only_in_building(self):  # v2.29
        w = self.building()
        w.run("review", "depth", "PAY-1")
        self.record(w, self.ALL)
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])
        self.assertIn("only a reject Verdict", self.record(w, self.ALL, ok=False)["error"])
        self.assertIn("only a reject Verdict", w.run("review", "depth", "PAY-1", ok=False)["error"])
        self.assertIn("only a reject Verdict", w.run("diff", "PAY-1", "--since-review", ok=False)["error"])
        w.run("diff", "PAY-1")  # the Review Pack's line counts
        self.assertEqual(len(w.run("review", "reports", "PAY-1")["reports"]), 1)

    def test_the_lens_files_match_the_helper(self):
        lenses = ROOT / "skills" / "factory" / "references" / "lenses"
        self.assertEqual({p.stem for p in lenses.glob("*.md")} - {"README"}, {n for d in review.LENSES.values() for n in d})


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
                  "--title", "Mask card numbers in logs", "--app", "PAY", "--why", "Staff could read full card numbers in the logs", "--ac", "No log line holds a full card number",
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
            (("--route", "defer", "--group", "g"), "a deferred Finding needs --title, --app, --why, --ac and --evidence"),
            (("--route", "defer", "--group", "g", "--title", "t", "--app", "NOPE", "--why", "w", "--ac", "a", "--evidence", "pay-api/x.py:1"),
             "'NOPE' is not an App"),
            (("--route", "defer", "--group", "g", "--title", "t", "--app", "PAY", "--why", "src/app.py:2 returns 2 for a timeout",
              "--ac", "a", "--evidence", "pay-api/x.py:1"), "--why is for the PO"),  # v2.25
            (("--route", "defer", "--group", "g", "--title", "t", "--app", "PAY", "--why", "nothing is logged at server.py:46",
              "--ac", "a", "--evidence", "pay-api/x.py:1"), "without a file and line"),
            (("--route", "defer", "--group", "g", "--title", "t", "--app", "PAY", "--why", "w", "--ac", "a", "--evidence", "at 10:30"),
             "--evidence must be <repo>/<path>:<line> in a configured repo"),
            (("--route", "defer", "--group", "g", "--title", "t", "--app", "PAY", "--why", "w", "--ac", "a", "--evidence",
              "workspace/stack/up.py:1"), "or workspace/tests/<path>:<line> in the End-to-End Suite"),
        ):
            error = w.run("finding", "triage", "PAY-1", fid, "--verdict", "real", *args, ok=False)["error"]
            self.assertIn(part, error)
        suite = self.finding(w, "workspace/tests/api/retry.spec.ts:3 reads seeded rows")
        w.run("finding", "triage", "PAY-1", suite, "--verdict", "real", "--route", "defer", "--group", "seed", "--title",
              "t", "--app", "PAY", "--why", "w", "--ac", "a", "--evidence", "workspace/tests/api/retry.spec.ts:3")  # v2.12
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
              "--title", "t", "--app", "PAY", "--why", "w", "--ac", "a", "--evidence", "pay-api/src/app.py:2", "--note", "out of scope")
        f = w.run("finding", "triage", "PAY-1", fid, "--verdict", "real", "--route", "patch", "--group", "now")
        self.assertEqual((f["severity"], f.get("story"), f.get("triage_note")), ("blocking", None, None))

    def test_deferred_work_reaches_the_delivery_record(self):
        w = Workspace(self.tmp)
        w.to_building()
        fid = self.finding(w, "pay-api/src/app.py:9 logs the card number")
        w.run("finding", "triage", "PAY-1", fid, "--verdict", "real", "--route", "defer", "--group", "logging",
              "--title", "Mask card numbers in logs", "--app", "PAY", "--why", "Staff could read full card numbers in the logs", "--ac", "No log line holds a full card number",
              "--evidence", "pay-api/src/app.py:9")
        same = self.finding(w, "pay-api/src/client.py:4 logs the card number too")
        w.run("finding", "triage", "PAY-1", same, "--verdict", "real", "--route", "defer", "--group", "logging")  # the group's Story
        self.assertIn("group 'logging' already has its candidate Story", w.run(
            "finding", "triage", "PAY-1", same, "--verdict", "real", "--route", "defer", "--group", "logging",
            "--title", "t", "--app", "PAY", "--why", "w", "--ac", "a", "--evidence", "pay-api/src/client.py:4", ok=False)["error"])
        state_file = w.trail() / "state.json"
        state = json.loads(state_file.read_text())
        state["state"] = "merged"  # as if accepted and merged
        state_file.write_text(json.dumps(state))
        w.write("delivery.md", "# Delivery Record PAY-1\n\n## Verdict\n\naccepted\n")
        w.run("publish", "local", "PAY-1")
        record = (w.ws / "stories" / "PAY-1.delivery.md").read_text()
        self.assertEqual(record, (w.trail() / "delivery.md").read_text())  # the Jira comment gets the same text
        for part in ("## Deferred Work", "### Mask card numbers in logs", "App: PAY",
                     "Why: Staff could read full card numbers in the logs", "Suggested acceptance criterion: No log line",
                     "Evidence: pay-api/src/app.py:9", "The PO decides whether"):
            self.assertIn(part, record)
        for raw in ("logs the card number", f"({fid})", f"({same})"):  # v2.25: the lenses' words stay in findings.json
            self.assertNotIn(raw, record)
        path = w.trail() / "findings.json"  # deferred before v2.25: no why, so the Findings' text as before
        items = json.loads(path.read_text())
        next(i for i in items if i["id"] == fid)["story"].pop("why")
        path.write_text(json.dumps(items))
        w.run("publish", "plan", "PAY-1")
        old = (w.trail() / "delivery.md").read_text()
        self.assertIn(f"Why: pay-api/src/app.py:9 logs the card number ({fid})", old)
        self.assertIn(f"also pay-api/src/client.py:4 logs the card number too ({same})", old)
        self.assertEqual(record.count("### Mask card numbers in logs"), 1)  # one Story per root cause
        w.run("publish", "plan", "PAY-1")  # publishing again never repeats the section
        self.assertEqual((w.trail() / "delivery.md").read_text().count("## Deferred Work"), 1)

    def rejected(self, w: Workspace, reason: str = "the reference must be upper case") -> str:
        """PAY-1 rejected at Output Review, its reason triaged as a change of approved content; the Finding's id."""
        w.to_building()
        w.change("src/app.py", "def run():\n    return 2\n")
        w.run("gate", "run", "PAY-1")
        w.write("review.md", "# Review Pack\n")
        w.run("proof", "run", "PAY-1")
        w.run("intent", "advance", "PAY-1", "in-review")
        w.run("verdict", "PAY-1", "reject", "--reason", reason)
        fid = [f for f in w.run("finding", "list", "PAY-1")["findings"] if f["source"] == "output-review"][0]["id"]
        w.run("finding", "triage", "PAY-1", fid, "--verdict", "real", "--route", "intent-gap", "--group", "reference")
        return fid

    DECIDED = "### What was decided\n\nAC-1 becomes: the reference is in upper case. The rest stays as approved.\n"

    def test_a_clear_reject_goes_to_design_without_a_question(self):  # v2.25, ADR-0027
        w = Workspace(self.tmp)
        fid = self.rejected(w)
        cmd = ("finding", "escalate", "PAY-1", "--group", "reference", "--ask", "reference in upper case", "--decided")
        self.assertIn("### What was decided", w.run(*cmd, ok=False)["error"])
        w.escalation("intent-gap", roles=self.DECIDED + "\n### For PO\n\n1. Really?\n")
        self.assertIn("asks PO a question", w.run(*cmd, ok=False)["error"])
        (w.trail() / "escalations.md").unlink()
        w.escalation("intent-gap", roles=self.DECIDED)
        self.assertIn("needs a '### For <role>'", w.run(*cmd[:-1], ok=False)["error"])  # a question still needs one
        self.assertEqual(w.run(*cmd)["state"], "escalated")
        self.assertEqual(w.run("status", "PAY-1")["waiting_on"],
                         "design, which the reject decided: reference in upper case (escalations.md, round 1)")
        w.run("intent", "advance", "PAY-1", "solution-proposed", ok=False)  # still the DEV's step
        self.assertIn("--note", w.run("intent", "advance", "PAY-1", "building", "--by", "dev", ok=False)["error"])
        state = w.run("intent", "advance", "PAY-1", "solution-proposed", "--by", "dev")
        self.assertEqual((state["state"], state["history"][-1]["note"]),
                         ("solution-proposed", "the reference must be upper case"))
        self.assertRegex((w.trail() / "escalations.md").read_text(),
                         r"\*\*Answer\*\* \(Dev Example, [\d-]+\): the reference must be upper case\n$")
        found = next(f for f in w.run("finding", "list", "PAY-1")["findings"] if f["id"] == fid)
        self.assertEqual((found["status"], found["resolution"]),
                         ("resolved", "DEV: the reference must be upper case (the reject at Output Review)"))

    def test_only_a_reject_decides_an_escalation(self):  # v2.25
        w = Workspace(self.tmp)
        self.rejected(w)
        gap = self.finding(w, "src/app.py:2 and an empty reference?")
        w.run("finding", "triage", "PAY-1", gap, "--verdict", "real", "--route", "intent-gap", "--group", "empty")
        w.escalation("intent-gap", roles=self.DECIDED)
        cmd = ("finding", "escalate", "PAY-1", "--group", "reference", "--ask", "upper case", "--decided")
        self.assertIn("empty also needs the DEV", w.run(*cmd, ok=False)["error"])
        self.assertIn(f"{gap} came from elsewhere", w.run(*cmd, "--group", "empty", ok=False)["error"])

    def test_a_dev_reject_reason_is_never_triaged_false(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.change("src/app.py", "def run():\n    return 2\n")
        w.run("gate", "run", "PAY-1")
        w.write("review.md", "# Review Pack\n")
        w.run("proof", "run", "PAY-1")
        w.run("intent", "advance", "PAY-1", "in-review")
        w.run("verdict", "PAY-1", "reject", "--reason", "the reference must be upper case")
        fid = [f for f in w.run("finding", "list", "PAY-1")["findings"] if f["source"] == "output-review"][0]["id"]
        error = w.run("finding", "triage", "PAY-1", fid, "--verdict", "false", "--note", "already upper case", ok=False)["error"]
        self.assertIn("a reject reason is the DEV's decision", error)

    def test_the_jira_comment_fits_jira(self):  # v2.25
        w = Workspace(self.tmp)
        w.to_building()
        path = w.trail() / "state.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "state": "merged"}))
        w.write("delivery.md", "# Delivery Record PAY-1\n\n## Intent\n\nGOAL\n\n## Development Tasks\n\n- DT-1 TASK\n\n"
                "## Test coverage\n\n" + "| EC-1 | row |\n" * 3000 + "\n## Size: estimated and actual\n\nSIZE\n\n"
                "## Change history\n\n| Reopen | Date |\n|---|---|\n")
        w.run("publish", "plan", "PAY-1")
        self.assertIn("no jira: target", w.run("publish", "comment", "PAY-1", ok=False)["error"])  # a markdown Story
        path.write_text(json.dumps({**json.loads(path.read_text()), "source_type": "jira", "source": "PAY-1"}))
        w.run("publish", "plan", "PAY-1")
        kept = (w.trail() / "delivery.md").read_text()
        before = ControllerTests.everything(self, w)
        result = w.run("publish", "comment", "PAY-1")
        self.assertEqual(ControllerTests.everything(self, w), before)  # v2.31.1: a controller may read it
        self.assertLessEqual({"target", "body", "left_out"}, set(result))
        self.assertEqual((result["target"], result["left_out"]), ("jira:PAY-1", ["Test coverage"]))
        self.assertLessEqual(result["chars"], 30000)
        self.assertEqual(result["chars"], len(result["body"]))
        for part in ("GOAL", "DT-1 TASK", "## Test coverage\n\nLeft out", "delivery.md", "## Deferred Work"):
            self.assertIn(part, result["body"])
        for part in ("EC-1", "SIZE", "## Size", "Change history", "<!--"):
            self.assertNotIn(part, result["body"])
        self.assertEqual((w.trail() / "delivery.md").read_text(), kept)  # the record itself stays whole
        shorter = w.run("publish", "comment", "PAY-1", "--max", str(result["chars"] - 1), ok=False)["error"]
        self.assertIn("Shorten what you wrote", shorter)
        self.assertIn("--max must be", w.run("publish", "comment", "PAY-1", "--max", "40000", ok=False)["error"])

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



INBOUND = "openapi: 3.0.0\npaths:\n  /payments:\n    post:\n      summary: create\n"
TEST_SPEC = "openapi: 3.0.0\npaths:\n  /test/payments:\n    get:\n      summary: list for tests\n"
RICH_SPEC = """openapi: 3.0.3
paths:
  /payments/{id}/refunds:
    parameters:
      - name: id
        in: path
        required: true
        description: The payment
        schema: { type: string, format: uuid }
    post:
      summary: Refund a payment
      description: >-
        Refunds part or all
        of a payment.
      deprecated: true
      parameters:
        - $ref: '#/components/parameters/RequestId'
      requestBody:
        required: true
        content:
          application/json:
            schema:
              $ref: "#/components/schemas/Refund"
      responses:
        '201':
          description: Refunded
          content:
            application/json:
              schema: {$ref: '#/components/schemas/Refund'}
        "204": {description: Nothing}
        '404':
          $ref: '#/components/responses/NotFound'
        '409':
          description: Already refunded
          content:
            application/json:
              schema: {$ref: '#/components/schemas/Error'}
components:
  parameters:
    RequestId:
      name: X-Request-Id
      in: header
      description: Traces the call
      schema:
        type: string
        minLength: 1
        maxLength: 64
  schemas:
    Refund:
      type: object
      required: [amount]
      properties:
        amount:
          type: integer
          minimum: 1
          description: In satang
        at:
          allOf:
            - $ref: '#/components/schemas/When'
          description: When it is refunded
        reason:
          type: string
          enum:
            - DUPLICATE
            - FRAUD
          description: 'Why'
        lines:
          type: array
          items:
            $ref: '#/components/schemas/Line'
    Line:
      type: object  # an order line
      required:
      - sku
      properties:
        sku: {type: string}
        parent:
          $ref: '#/components/schemas/Line'
    When:
      type: string
      format: date-time
      pattern: '^\\d{4}-'
    Error:
      type: object
      required: [code]
      properties:
        code:
          type: string
          pattern: "^[A-Z_]+$"
        detail:
          type: string
          description: |
            The business code's meaning:

            | Code | Meaning |
            |---|---|
            | PAY-404 | no such payment |
  responses:
    NotFound:
      description: Not found
      content:
        application/json:
          schema:
            $ref: '#/components/schemas/Error'
"""


def with_specs(w: Workspace, files: dict[str, str]) -> None:
    """Give pay-api several api_spec files (v2.21), with its api-spec gate, and merge them on its main."""
    cfg = w.ws / ".software-factory" / "factory.toml"
    value = "[" + ", ".join(f'"{f}"' for f in files) + "]"
    cfg.write_text(cfg.read_text().replace('mode = "write"', f'mode = "write"\napi_spec = {value}', 1)
                   .replace('{ kind = "lint", run = ', f'{{ kind = "api-spec", run = {toml_list(PASS)} }},\n  '
                            '{ kind = "lint", run = ', 1))
    for rel, text in files.items():
        w.change(rel, text)
    git(w.ws / "pay-api", "push", "--quiet", "origin", "HEAD:main")


class ApiSpecFilesTests(TempCase):
    """v2.21: a repo's api_spec may be several files, and add-app proposes them."""

    deliver = TechnicalRecordTests.deliver
    publish = TechnicalRecordTests.publish
    merge_spec = TechnicalRecordTests.merge_spec
    page = TechnicalRecordTests.page

    def config_error(self, w: Workspace, value: str) -> str:
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('mode = "write"', f'mode = "write"\napi_spec = {value}', 1))
        return w.run("config", "check", ok=False)["error"]

    def test_api_spec_is_a_path_or_a_list_of_paths_with_names_of_their_own(self):
        w = Workspace(self.tmp)
        with_specs(w, {"api/inbound/inbound-v1.yaml": INBOUND, "api/inbound/test-v1.yaml": TEST_SPEC})
        w.run("config", "check")
        cfg = cfgmod.load(w.ws)
        self.assertEqual(cfg.api_specs("pay-api"), ["api/inbound/inbound-v1.yaml", "api/inbound/test-v1.yaml"])
        self.assertEqual(cfg.api_spec_named("pay-api", "test-v1.yaml"), "api/inbound/test-v1.yaml")
        self.assertEqual(cfg.api_specs("pay-deploy"), [])
        self.assertIn("has two files named v1.yaml (api/in/v1.yaml, api/out/v1.yaml)",
                      self.config_error(Workspace(self.tmp / "a"), '["api/in/v1.yaml", "api/out/v1.yaml"]'))
        self.assertIn("api_spec must be a relative path inside the repo, or a list of them",
                      self.config_error(Workspace(self.tmp / "b"), "[]"))
        self.assertIn("names a file twice", self.config_error(Workspace(self.tmp / "c"), '["a.yaml", "a.yaml"]'))
        self.assertIn("or a list of them", self.config_error(Workspace(self.tmp / "d"), '["../x.yaml"]'))

    def test_add_app_proposes_the_openapi_files_and_records_the_ones_chosen(self):
        w = Workspace(self.tmp)
        web = make_remote(self.tmp, "web-api", {"api/inbound.yaml": INBOUND, "api/test.yaml": TEST_SPEC,
                                                "docs/swagger.json": '{\n  "swagger": "2.0", "paths": {}\n}\n',
                                                "k8s/app.yaml": "replicas: 1\n", "package.json": '{"name": "x"}\n'})
        ui = make_remote(self.tmp, "web-ui", {"openapi.yaml": INBOUND})
        added = w.run("workspace", "add-app", "WEB", "--repos", f"{web},{ui}", "--write", "web-api")
        self.assertEqual(added["api_spec_candidates"],  # write repos only, and only OpenAPI or Swagger files
                         {"web-api": ["api/inbound.yaml", "api/test.yaml", "docs/swagger.json"]})
        self.assertIn("web-api: OpenAPI files, and no api_spec:\n  api/inbound.yaml", added["message"])
        self.assertIn("--api-spec web-api=<file>, once per file", added["message"])
        # a repo already configured is given its files in place, in the order given
        chosen = w.run("workspace", "add-app", "WEB", "--api-spec", "web-api=api/inbound.yaml",
                       "--api-spec", "web-api=api/test.yaml")
        self.assertEqual(chosen["submodules_added"], [])
        self.assertEqual(chosen["api_spec_candidates"], {"web-api": ["docs/swagger.json"]})
        self.assertIn("add it with --gate REPO KIND '<argv as JSON>': web-api needs test, lint, api-spec", chosen["next"])
        self.assertEqual(cfgmod.load(w.ws).api_specs("web-api"), ["api/inbound.yaml", "api/test.yaml"])
        w.run("workspace", "add-app", "WEB", "--api-spec", "web-api=api/inbound.yaml")  # replaces the list
        self.assertEqual(cfgmod.load(w.ws).repos["web-api"]["api_spec"], "api/inbound.yaml")
        listed = w.run("workspace", "add-app", "WEB", "--list")  # no GitHub: only the files, for an App configured
        self.assertEqual(listed["api_spec_candidates"], {"web-api": ["api/test.yaml", "docs/swagger.json"]})
        self.assertIn("web-api: OpenAPI files not in its api_spec", listed["message"])
        # the files are those of the Base Branch, not of the branch the clone has checked out
        clone = w.ws / "web-api"
        git(clone, "checkout", "--quiet", "-b", "feature/extra")
        (clone / "api" / "extra.yaml").write_text(INBOUND)
        git(clone, "add", "-A")
        git(clone, "commit", "--quiet", "-m", "extra")
        (clone / "api" / "draft.yaml").write_text(INBOUND)
        self.assertEqual(w.run("workspace", "add-app", "WEB", "--list")["api_spec_candidates"],
                         {"web-api": ["api/test.yaml", "docs/swagger.json"]})
        git(clone, "checkout", "--quiet", "-")
        for bad, why in ((["web-api=api/none.yaml"], "no such file web-api/api/none.yaml"),
                         (["pay-api=src/app.py"], "pay-api, which is not a repo of App WEB"),
                         (["web-api"], "--api-spec is REPO=PATH")):
            args = [a for b in bad for a in ("--api-spec", b)]
            self.assertIn(why, w.run("workspace", "add-app", "WEB", *args, ok=False)["error"])

    def test_a_new_repo_gets_its_api_spec_and_a_gate_to_fill_in(self):
        w = Workspace(self.tmp)
        web = make_remote(self.tmp, "web-api", {"api/inbound.yaml": INBOUND, "api/test.yaml": TEST_SPEC})
        added = w.run("workspace", "add-app", "WEB", "--repos", str(web), "--write", "web-api",
                      "--api-spec", "web-api=api/inbound.yaml", "--api-spec", "web-api=api/test.yaml")
        self.assertEqual(added["api_spec_candidates"], {})
        text = (w.ws / ".software-factory" / "factory.toml").read_text()
        self.assertIn('[repos.web-api]\napp = "WEB"\nmode = "write"\napi_spec = ["api/inbound.yaml", "api/test.yaml"]\n'
                      'gates = [\n', text)
        self.assertIn('# { kind = "api-spec", run = [...] },   # the repo\'s own validator for api/inbound.yaml, '
                      'api/test.yaml', text)
        cfg = cfgmod.load(w.ws)
        self.assertEqual(cfg.api_specs("web-api"), ["api/inbound.yaml", "api/test.yaml"])
        # a file that isn't in the repo it names: nothing is written, and a second run adds the repo
        other = make_remote(self.tmp, "web-jobs", {"a": "a"})
        error = w.run("workspace", "add-app", "WEB", "--repos", str(other), "--write", "web-jobs",
                      "--api-spec", "web-jobs=api.yaml", ok=False)["error"]
        self.assertIn("web-jobs is cloned now: run add-app again with the right --api-spec", error)
        self.assertNotIn("web-jobs", cfgmod.load(w.ws).repos)
        w.run("workspace", "add-app", "WEB", "--repos", str(other), "--write", "web-jobs")
        self.assertIn("web-jobs", cfgmod.load(w.ws).repos)

    def test_set_repo_value_replaces_an_array_over_several_lines(self):
        w = Workspace(self.tmp)
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('mode = "read"', 'mode = "read"\napi_spec = [\n  "a.yaml",\n  "b.yaml",\n]', 1))
        from factoryctl import workspace
        workspace.set_repo_value(w.ws, "pay-deploy", "api_spec", '"k8s/app.yaml"')
        text = cfg.read_text()
        self.assertTrue(text.endswith('[repos.pay-deploy]\napp = "PAY"\nmode = "read"\napi_spec = "k8s/app.yaml"\n'), text)

    def designed(self, w: Workspace, files: dict[str, str], paths: tuple[str, ...]) -> list[str]:
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", w.impact())
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "solution")
        w.plan(paths=paths)
        for rel, text in files.items():
            w.write(f"design/api/pay-api/{rel}", text)
        result = w.run("plan", "check", "PAY-1", ok=False)
        return [result.get("error", "")]

    def test_plan_check_takes_a_copy_of_any_of_the_files_and_needs_them_all_in_paths(self):
        w = Workspace(self.tmp)
        with_specs(w, {"api/inbound-v1.yaml": INBOUND, "api/test-v1.json": '{"openapi": "3.0.3", "paths": {}}\n'})
        error = self.designed(w, {"test-v1.json": '{"openapi": "3.0.3",\n "paths": {,}}\n', "other.yaml": "x: 1\n"},
                              ("src/**", "api/inbound-v1.yaml"))[0]
        self.assertIn("design/api/pay-api/other.yaml must be named inbound-v1.yaml or test-v1.json, the file name of "
                      "one of its api_spec files 'api/inbound-v1.yaml', 'api/test-v1.json'", error)
        self.assertIn("plan paths for pay-api must include its api_spec 'api/test-v1.json'", error)
        self.assertNotIn("include its api_spec 'api/inbound-v1.yaml'", error)
        self.assertIn("design/api/pay-api/test-v1.json is not valid JSON", error)
        (w.trail() / "design/api/pay-api/other.yaml").unlink()
        w.write("design/api/pay-api/test-v1.json", '{"openapi": "3.0.3", "paths": {"/t": {"get": {}}}}\n')
        w.plan(paths=("src/**", "api/**"))
        self.assertEqual(w.run("plan", "check", "PAY-1")["specs_checked_at_gate"], [])

    def test_a_method_may_be_in_any_spec_file_of_its_repo(self):
        w = Workspace(self.tmp)
        with_specs(w, {"api/inbound.yaml": INBOUND, "api/test.yaml": TEST_SPEC})
        w.to_verified()
        from factoryctl.trail import Trail, _method_problems
        t = Trail(cfgmod.load(w.ws), "PAY-1")
        self.assertEqual(_method_problems(t, "x", "pay-api GET /test/payments", needs_spec=True), [])
        self.assertEqual(_method_problems(t, "x", "pay-api POST /payments", needs_spec=True), [])
        self.assertEqual(_method_problems(t, "x", "pay-api GET /nowhere", needs_spec=True),
                         ["x: GET /nowhere is not in pay-api's api/inbound.yaml or pay-api's api/test.yaml"])
        w.write("design/api/pay-api/test.yaml", TEST_SPEC.replace("/test/payments", "/test/refunds"))
        self.assertEqual(_method_problems(t, "x", "pay-api GET /test/payments", needs_spec=True),
                         ["x: GET /test/payments is not in pay-api's api/inbound.yaml or this Intent's copy of "
                          "pay-api's api/test.yaml"])

    def test_only_the_spec_files_the_design_replaces_are_relied_on(self):
        w = Workspace(self.tmp)
        with_specs(w, {"api/inbound.yaml": INBOUND, "api/test.yaml": TEST_SPEC})
        sha = git(w.ws / "pay-api", "rev-parse", "HEAD").strip()
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", f"# Impact\n\n## Read at\n\n| Repo | Commit |\n|---|---|\n| pay-api | {sha} |\n")
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "solution")
        w.write("design/api/pay-api/test.yaml", TEST_SPEC + "  /test/more:\n    get: {}\n")
        w.plan(paths=("src/**", "tests/**", "api/**"))
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.review("pass")
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")
        other = other_clone(self.tmp, w.remotes["pay-api"])
        (other / "api" / "inbound.yaml").write_text(INBOUND + "    get: {}\n")  # merged by other Intents
        (other / "api" / "test.yaml").write_text(TEST_SPEC + "  /test/other:\n    get: {}\n")
        git(other, "add", "-A")
        git(other, "commit", "--quiet", "-m", "PAY-9 merged")
        git(other, "push", "--quiet", "origin", "main")
        error = w.run("branch", "create", "PAY-1", ok=False)["error"]
        self.assertIn("pay-api/api/test.yaml changed after design read it", error)
        self.assertNotIn("inbound.yaml", error)  # neither replaced nor cited by this design
        error = w.run("branch", "create", "PAY-1", "--accept-drift", "--by", "dev", "--note", "x", ok=False)["error"]
        self.assertIn("pay-api/api/test.yaml is the api_spec this design replaces whole", error)

    def test_the_service_page_shows_each_file_and_a_page_per_method(self):
        w = Workspace(self.tmp)
        both = TEST_SPEC + "  /payments:\n    get:\n      summary: shadowed\n"
        before = git(w.ws / "pay-api", "rev-parse", "HEAD").strip()
        with_specs(w, {"api/inbound.yaml": INBOUND, "api/test.yaml": both})
        self.deliver(w, "PAY-1", {"api/pay-api/test.yaml": both}, base_sha=before)
        self.publish(w, "PAY-1")
        service = self.page(w, "4.6/pay-api.md")
        self.assertIn("Specs: `api/inbound.yaml`, `api/test.yaml` in pay-api at `origin/main`", service)
        self.assertIn("### api/inbound.yaml\n\n| No | API Spec / Swagger | Description | Link | Remark |\n|---|---|---|---|---|\n"
                      "| 1 | [POST /payments](pay-api/post-payments.md) | create | | also in `api/test.yaml` |\n", service)
        self.assertIn("### api/test.yaml\n\n| No | API Spec / Swagger | Description | Link | Remark |\n|---|---|---|---|---|\n"
                      "| 1 | [GET /test/payments](pay-api/get-test-payments.md) | list for tests | | |\n"
                      "| 2 | GET /payments | | | its page shows `api/inbound.yaml`, the first file with this path |\n",
                      service)
        self.assertNotIn(":::expand", service)  # v2.21: no whole spec, which made the page too large to carry
        self.assertIn("from `api/test.yaml` in pay-api", self.page(w, "4.6/pay-api/get-test-payments.md"))
        self.assertIn("**create**", self.page(w, "4.6/pay-api/post-payments.md"))
        self.assertFalse((w.ws / "published" / "PAY" / "4.6" / "pay-api" / "get-payments.md").exists())
        index = self.page(w, "4.6.md")
        self.assertIn("| 1 | [POST /payments](4.6/pay-api/post-payments.md) | create | | inbound.yaml; also in `api/test.yaml` |\n"
                      "| 2 | [GET /test/payments](4.6/pay-api/get-test-payments.md) | list for tests | | test.yaml |\n", index)
        intent = self.page(w, "7/PAY-1/PAY-1.md")
        self.assertIn("### GET /test/payments (pay-api, added)", intent)
        self.assertIn("### GET /payments (pay-api, added)", intent)  # added to test.yaml, whose copy design changed

    def test_a_method_page_tables_its_parameters_and_fields(self):
        w = Workspace(self.tmp)
        with_specs(w, {"api/inbound.yaml": RICH_SPEC})
        self.deliver(w, "PAY-1")
        self.publish(w, "PAY-1")
        page = self.page(w, "4.6/pay-api/post-payments-id-refunds.md")
        self.assertIn("**Refund a payment**\n\nRefunds part or all of a payment.\n", page)
        self.assertIn("> [!WARNING] This method is deprecated.", page)
        self.assertIn("## Parameters\n\n| Name | In | Type | Required | Rules | Description |\n|---|---|---|---|---|---|\n"
                      "| id | path | string (uuid) | Y | | The payment |\n"
                      "| X-Request-Id | header | string | | length 1–64 | Traces the call |\n", page)
        self.assertIn("## Request body\n\nRequired.\n\n`application/json`: Refund\n\n"
                      "| Field | Type | Required | Rules | Description |\n|---|---|---|---|---|\n"
                      "| amount | integer | Y | value ≥ 1 | In satang |\n"
                      "| at | string (date-time) (When) | | pattern `^\\d{4}-` | When it is refunded |\n"
                      "| reason | string | | one of `DUPLICATE`, `FRAUD` | Why |\n"
                      "| lines | array of Line | | | |\n"
                      "| lines[].sku | string | Y | | |\n"
                      "| lines[].parent | Line (recursive) | | | |\n", page)
        self.assertIn("### 201\n\nRefunded\n\n`application/json`: Refund\n", page)
        self.assertIn("### 404\n\nNot found\n\n`application/json`: Error\n\n| Field | Type | Required | Rules | Description |"
                      "\n|---|---|---|---|---|\n| code | string | Y | pattern `^[A-Z_]+$` | |\n", page)
        # v2.21: a description of several lines goes below the table, where its own table can be read
        self.assertIn("| detail | string | | | The business code's meaning: (below the table) |\n\n"
                      "**detail**: The business code's meaning:\n\n| Code | Meaning |\n|---|---|\n"
                      "| PAY-404 | no such payment |\n", page)
        # v2.21: an error body every error response shares is tabled once, at its first response
        self.assertIn("### 409\n\nAlready refunded\n\n`application/json`: Error, with the fields under 404.\n", page)
        self.assertEqual(page.count("| code | string | Y |"), 1)
        self.assertIn("### 204\n\nNothing\n\nNo body.", page)
        self.assertIn(":::expand The method\n```yaml\npost:\n  summary: Refund a payment\n", page)
        self.assertNotIn("an order line", page)  # the schemas it uses are in the tables, not again as written
        self.assertIn("| 1 | [POST /payments/{id}/refunds](4.6/pay-api/post-payments-id-refunds.md) | Refund a payment "
                      "| | deprecated |", self.page(w, "4.6.md"))

    def test_a_sequence_diagram_designed_before_the_api_spec_is_tied_to_its_method(self):
        # v2.21: while pay-api had no api_spec, design could not fill the API column, so no method page showed it
        w = Workspace(self.tmp)
        self.deliver(w, "PAY-1", {"sequence-create.mmd": "sequenceDiagram\n  A->>B: create\n",
                                  "state-payment.mmd": "stateDiagram-v2\n  new --> paid\n"})
        self.publish(w, "PAY-1")
        with_spec(w, SPEC_V2)
        listed = w.run("sds", "sequences", "PAY")
        self.assertEqual(listed["untied"], [{"intent": "PAY-1", "file": "sequence-create.mmd", "date": listed["untied"][0]["date"],
                                             "path": ".software-factory/intents/PAY-E1/PAY-1/design/sequence-create.mmd"}])
        self.assertIn("PAY-1 sequence-create.mmd (.software-factory/intents/PAY-E1/PAY-1/design/sequence-create.mmd)",
                      listed["message"])
        self.assertEqual(listed["without"], ["pay-api POST /payments", "pay-api GET /payments", "pay-api GET /payments/{id}"])
        for args, why in (
                (["PAY-9", "sequence-create.mmd"], "PAY-9 has delivered nothing to App PAY"),
                (["PAY-1", "state-payment.mmd"], "PAY-1 has no sequence diagram state-payment.mmd in design/: sequence-create.mmd"),
                (["PAY-1", "sequence-create.mmd", "--api", "pay-api DELETE /payments"], "has no method DELETE /payments"),
                (["PAY-1", "sequence-create.mmd", "--api", "web-api GET /x"], "web-api is not a repo of App PAY"),
                (["PAY-1", "sequence-create.mmd", "--api", "pay-deploy GET /x"], "pay-deploy has no api_spec"),
                (["PAY-1", "sequence-create.mmd", "--api", "POST /payments"], "--api is '<repo> <METHOD> <path>'")):
            extra = [] if "--api" in args else ["--api", "pay-api POST /payments"]
            self.assertIn(why, w.run("sds", "tie", "PAY", *args, *extra, ok=False)["error"])
        tied = w.run("sds", "tie", "PAY", "PAY-1", "design/sequence-create.mmd", "--api", "`pay-api post /payments`")
        self.assertEqual((tied["method"], tied["page"], tied["shown"], tied["changed"]),
                         ("pay-api POST /payments", "api:pay-api:POST:/payments", ["PAY-1 sequence-create.mmd"], True))
        self.assertFalse(w.run("sds", "tie", "PAY", "PAY-1", "sequence-create.mmd", "--api", "pay-api POST /payments")["changed"])
        self.assertEqual(w.run("sds", "sequences", "PAY")["untied"], [])
        git(w.ws, "add", "-A", ".software-factory/sds")
        git(w.ws, "commit", "--quiet", "-m", "PAY: tie a sequence diagram")
        # a later Intent's diagram of the same method is shown too, newest first (v2.21: one per Intent and file)
        self.deliver(w, "PAY-2", {"sequence-create-checks.mmd": "sequenceDiagram\n  A->>B: check\n"},
                     solution="# Solution\n\n" + API_DIAGRAMS + "| design/sequence-create-checks.mmd | sequence | x | "
                     "AC-1 | pay-api POST /payments |\n")
        self.publish(w, "PAY-2")
        page = self.page(w, "4.6/pay-api/post-payments.md")
        self.assertIn("## Sequence diagram\n\n### PAY-2 · create-checks\n\n```mermaid\nsequenceDiagram\n  A->>B: check\n```"
                      "\n\nDrawn by [PAY-2 · Change PAY-2]", page)
        self.assertIn("### PAY-1 · create\n\n```mermaid\nsequenceDiagram\n  A->>B: create\n```\n\nDrawn by [PAY-1", page)
        self.assertLess(page.index("PAY-2 · create-checks"), page.index("PAY-1 · create"))
        self.assertIn("No sequence diagram yet.", self.page(w, "4.6/pay-api/get-payments.md"))
        self.assertIn("page shows no PAY-1 sequence-other.mmd: PAY-2 sequence-create-checks.mmd, PAY-1 sequence-create.mmd",
                      w.run("sds", "untie", "PAY", "PAY-1", "sequence-other.mmd", "--api", "pay-api POST /payments",
                            ok=False)["error"])
        untied = w.run("sds", "untie", "PAY", "PAY-1", "sequence-create.mmd", "--api", "pay-api POST /payments")
        self.assertEqual(untied["shown"], ["PAY-2 sequence-create-checks.mmd"])
        self.assertEqual(w.run("sds", "sequences", "PAY")["untied"][0]["file"], "sequence-create.mmd")
        old = {"sequences": {"k": {"intent": "PAY-0", "text": "x", "digest": "d", "date": "2026-01-01"}}}  # before v2.21
        self.assertEqual([e["intent"] for e in techrecord.method_sequences(old, "k")], ["PAY-0"])

    def test_a_diagram_the_dev_leaves_on_its_intent_page_is_not_asked_about_again(self):
        # v2.23: from the v2.22 walkthrough, sds sequences listed the 8 diagrams the DEV chose not to tie at every run
        w = Workspace(self.tmp)
        self.deliver(w, "PAY-1", {"sequence-create.mmd": "sequenceDiagram\n  A->>B: create\n",
                                  "sequence-flow.mmd": "sequenceDiagram\n  A->>B: one\n  A->>C: two\n"})
        self.publish(w, "PAY-1")
        with_spec(w, SPEC_V2)
        self.assertEqual([u["file"] for u in w.run("sds", "sequences", "PAY")["untied"]],
                         ["sequence-create.mmd", "sequence-flow.mmd"])
        err = io.StringIO()
        with contextlib.chdir(w.ws), contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            main(["sds", "tie", "PAY", "PAY-1", "sequence-flow.mmd"])
        self.assertIn("one of the arguments --api --none is required", err.getvalue())
        self.assertIn("has no sequence diagram nope.mmd",
                      w.run("sds", "tie", "PAY", "PAY-1", "nope.mmd", "--none", ok=False)["error"])
        left = w.run("sds", "tie", "PAY", "PAY-1", "design/sequence-flow.mmd", "--none")
        self.assertEqual((left["file"], left["none"], left["changed"]), ("sequence-flow.mmd", True, True))
        self.assertIn("PAY-1 sequence-flow.mmd: left on its Intent's page only", left["message"])
        self.assertFalse(w.run("sds", "tie", "PAY", "PAY-1", "sequence-flow.mmd", "--none")["changed"])
        listed = w.run("sds", "sequences", "PAY")
        self.assertEqual([u["file"] for u in listed["untied"]], ["sequence-create.mmd"])
        self.assertEqual([u["file"] for u in listed["declined"]], ["sequence-flow.mmd"])
        self.assertIn("1 more left on their Intent's page by the DEV", listed["message"])
        ledger = json.loads((w.ws / ".software-factory/sds/PAY.json").read_text())
        self.assertEqual([(e["intent"], e["file"]) for e in ledger["current"]["no_method"]], [("PAY-1", "sequence-flow.mmd")])
        # a tied diagram is untied first; a tie takes one off the list, as the DEV changed their mind
        w.run("sds", "tie", "PAY", "PAY-1", "sequence-create.mmd", "--api", "pay-api POST /payments")
        self.assertIn("is shown on pay-api POST /payments's page: untie it first",
                      w.run("sds", "tie", "PAY", "PAY-1", "sequence-create.mmd", "--none", ok=False)["error"])
        done = w.run("sds", "sequences", "PAY")
        self.assertEqual(done["untied"], [])
        self.assertIn("nothing to ask", done["next"])
        w.run("sds", "tie", "PAY", "PAY-1", "sequence-flow.mmd", "--api", "pay-api GET /payments")
        ledger = json.loads((w.ws / ".software-factory/sds/PAY.json").read_text())
        self.assertNotIn("no_method", ledger["current"])
        w.run("sds", "untie", "PAY", "PAY-1", "sequence-flow.mmd", "--api", "pay-api GET /payments")
        w.run("sds", "tie", "PAY", "PAY-1", "sequence-flow.mmd", "--none")
        # untie --none asks about it again
        self.assertIn("PAY-1 sequence-create.mmd was not left on its Intent's page",
                      w.run("sds", "untie", "PAY", "PAY-1", "sequence-create.mmd", "--none", ok=False)["error"])
        again = w.run("sds", "untie", "PAY", "PAY-1", "sequence-flow.mmd", "--none")
        self.assertIn("asked about again", again["message"])
        self.assertEqual([u["file"] for u in w.run("sds", "sequences", "PAY")["untied"]], ["sequence-flow.mmd"])

    def test_sds_pages_writes_the_method_pages_a_tie_changed(self):
        # v2.22: a tie reached the method's page only at the App's next Publish
        w = Workspace(self.tmp)
        self.deliver(w, "PAY-1", {"sequence-create.mmd": "sequenceDiagram\n  A->>B: create\n"})
        self.publish(w, "PAY-1")
        with_spec(w, SPEC_V2)
        # pay-api was given its api_spec after PAY-1's Publish: the methods it has already are recorded, so they
        # have pages for diagrams to be tied to
        stale = w.run("sds", "pages", "PAY")
        self.assertEqual(stale["baseline"], ["pay-api"])
        self.assertEqual([p["key"] for p in stale["pages"]],
                         ["apis", "api:pay-api", "api:pay-api:POST:/payments", "api:pay-api:GET:/payments",
                          "api:pay-api:GET:/payments/{id}"])
        self.assertIn("No sequence diagram yet.", self.page(w, "4.6/pay-api/post-payments.md"))
        self.assertEqual(w.run("sds", "pages", "PAY")["pages"], [])
        tied = w.run("sds", "tie", "PAY", "PAY-1", "sequence-create.mmd", "--api", "pay-api POST /payments")
        self.assertIn("'factoryctl sds pages PAY' writes the method pages now", tied["next"])
        local = w.run("sds", "pages", "PAY")  # a local target: written at once, and recorded
        self.assertEqual([p["key"] for p in local["pages"]], ["api:pay-api:POST:/payments"])
        self.assertEqual(local["written"], ["published/PAY/4.6/pay-api/post-payments.md"])
        self.assertIn("### PAY-1 · create", self.page(w, "4.6/pay-api/post-payments.md"))
        self.assertEqual(w.run("sds", "pages", "PAY")["pages"], [])
        sds = w.ws / ".software-factory" / "sds" / "PAY.json"
        self.assertEqual(json.loads(sds.read_text())["pages"]["local"]["api:pay-api:POST:/payments"]["intent"], "")  # no Intent wrote it
        # on Confluence, through publish next|page|mark <APP>, recorded in the ledger as Publish records a page
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(CONFLUENCE + "\n\n" + cfg.read_text().replace('prefix = "pay-"', 'prefix = "pay-"\n'
                       'confluence_root = "100"\nconfluence_space = "PAY"'))
        ledger = json.loads(sds.read_text())
        ledger["pages"]["confluence"] = {k: {**v, "id": str(200 + n)} for n, (k, v) in enumerate(ledger["pages"]["local"].items())}
        sds.write_text(json.dumps(ledger))
        w.run("sds", "untie", "PAY", "PAY-1", "sequence-create.mmd", "--api", "pay-api POST /payments")
        planned = w.run("sds", "pages", "PAY")
        self.assertEqual(([p["key"] for p in planned["pages"]], planned["next"]),
                         (["api:pay-api:POST:/payments"], "factoryctl publish next PAY PAY"))
        step = w.run("publish", "next", "PAY", "PAY")
        page_id = ledger["pages"]["confluence"]["api:pay-api:POST:/payments"]["id"]
        self.assertEqual((step["key"], step["page_id"], step["remaining"]), ("api:pay-api:POST:/payments", page_id, 1))
        self.assertIn("No sequence diagram yet.", step["html"])
        self.assertEqual(step["space"], "PAY")
        self.assertIn("pages not written yet", w.run("publish", "mark", "PAY", "confluence:PAY", "ok", ok=False)["error"])
        self.assertEqual([p["html"] for p in w.run("publish", "pages", "PAY", "PAY")["pages"]], [step["html"]])  # v2.31
        last = w.run("publish", "pages", "PAY", "PAY", f"{step['key']}={page_id}")
        self.assertEqual((last["remaining"], last["done"], last["pages"]), (0, True, []))
        self.assertEqual(w.run("publish", "mark", "PAY", "confluence:PAY", "ok")["next"], "commit .software-factory/sds/")
        recorded = json.loads(sds.read_text())["pages"]["confluence"]["api:pay-api:POST:/payments"]
        self.assertEqual((recorded["id"], recorded["intent"]), (page_id, ""))
        self.assertEqual(w.run("sds", "pages", "PAY")["pages"], [])  # the ledger has the page as written
        # an Intent's Publish to the App under way writes these pages too: it goes first
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "Confluence")
        self.deliver(w, "PAY-2")
        (w.trail("PAY-2") / "publish.json").write_text(json.dumps({"targets": {"confluence:PAY": {"status": "pending"}}}))
        self.assertNotEqual(git(w.ws, "branch", "--show-current").strip(), "main")
        # on PAY-2's Intent Branch: refused there first (v2.22)
        self.assertIn("an Intent Branch: write the pages on the Base Branch (main)",
                      w.run("sds", "pages", "PAY", ok=False)["error"])
        self.assertIn("an Intent Branch: tie diagrams on the Base Branch", w.run(
            "sds", "tie", "PAY", "PAY-1", "sequence-create.mmd", "--api", "pay-api POST /payments", ok=False)["error"])
        branch = git(w.ws, "branch", "--show-current").strip()
        git(w.ws, "switch", "--quiet", "main")
        git(w.ws, "checkout", branch, "--", str(w.trail("PAY-2").relative_to(w.ws)))  # its trail, seen from main
        (w.trail("PAY-2") / "publish.json").write_text(json.dumps({"targets": {"confluence:PAY": {"status": "pending"}}}))
        self.assertIn("PAY-2 is being published to PAY", w.run("sds", "pages", "PAY", ok=False)["error"])

    def test_add_app_writes_the_gates_the_dev_gives(self):
        # v2.22: the walkthrough's agent added the DEV's gates to factory.toml by hand
        w = Workspace(self.tmp)
        cfg = w.ws / ".software-factory" / "factory.toml"
        lint = '["make", "lint"]'
        added = w.run("workspace", "add-app", "PAY", "--gate", "pay-api", "lint", lint,
                      "--gate", "pay-deploy", "test", '["kubeconform", "k8s/app.yaml"]',
                      "--gate", "pay-api", "lint", lint)  # given twice: added once
        self.assertEqual(added["gates"], {"pay-api": [{"kind": "lint", "run": ["make", "lint"]}],
                                          "pay-deploy": [{"kind": "test", "run": ["kubeconform", "k8s/app.yaml"]}]})
        self.assertIn('gate of pay-api: lint ["make", "lint"]', added["message"])
        repos = cfgmod.load(w.ws).repos
        self.assertEqual([g["kind"] for g in repos["pay-api"]["gates"]][-1], "lint")
        self.assertEqual(repos["pay-deploy"]["gates"], [{"kind": "test", "run": ["kubeconform", "k8s/app.yaml"]}])
        self.assertIn('mode = "read"\ngates = [\n  { kind = "test", run = ["kubeconform", "k8s/app.yaml"] },\n]',
                      cfg.read_text())
        again = w.run("workspace", "add-app", "PAY", "--gate", "pay-api", "lint", lint)  # it has it already
        self.assertEqual(again["gates"], {})
        self.assertEqual(cfgmod.load(w.ws).repos["pay-api"]["gates"], repos["pay-api"]["gates"])
        cfg.write_text(cfg.read_text().replace('gates = [\n  { kind = "test", run = ["kubeconform", "k8s/app.yaml"] },\n]',
                                               'gates = []  # none yet'))
        w.run("workspace", "add-app", "PAY", "--gate", "pay-deploy", "lint", '["yamllint", "k8s"]')
        self.assertEqual(cfgmod.load(w.ws).repos["pay-deploy"]["gates"], [{"kind": "lint", "run": ["yamllint", "k8s"]}])
        for args, why in ((["pay-api", "test", "make test"], "a JSON array of strings (argv, no shell)"),
                          (["pay-api", "test", "[]"], "a JSON array of strings"),
                          (["pay-api", "Test!", lint], "with a kind such as test, lint or api-spec"),
                          (["web-api", "test", lint], "web-api, which is not a repo of App PAY")):
            self.assertIn(why, w.run("workspace", "add-app", "PAY", "--gate", *args, ok=False)["error"])
        w.run("config", "check")

    def test_path_pages_from_before_v2_21_become_method_pages(self):
        w = Workspace(self.tmp)
        with_spec(w, SPEC_V2)
        self.deliver(w, "PAY-1")
        self.publish(w, "PAY-1")
        sds = w.ws / ".software-factory" / "sds" / "PAY.json"
        ledger = json.loads(sds.read_text())  # as v2.20 left it: a page per path
        ledger["current"]["api"]["pay-api"] = {"file": "api/openapi.yaml", "paths": ["/payments", "/payments/{id}"],
                                               "slugs": {"/payments": "payments", "/payments/{id}": "payments-id"},
                                               "deleted": {"/old": {"intent": "PAY-0", "date": "2026-01-01"}}}
        pages = ledger["pages"]["local"]
        for key in [k for k in pages if k.startswith("api:pay-api:")]:
            del pages[key]
        pages["api:pay-api:/payments"] = {"id": "published/PAY/4.6/pay-api/payments.md", "title": "pay-api /payments",
                                          "parent": "api:pay-api", "digest": "x", "intent": "PAY-0", "at": "then"}
        sds.write_text(json.dumps(ledger))
        git(w.ws, "commit", "--quiet", "-am", "a ledger from before v2.21")
        self.merge_spec(w, SPEC_V1)  # PAY-2 removes /payments/{id}
        self.deliver(w, "PAY-2")
        self.publish(w, "PAY-2")
        ledger = json.loads(sds.read_text())
        api = ledger["current"]["api"]["pay-api"]
        self.assertEqual(api["endpoints"], ["POST /payments"])
        self.assertEqual(api["legacy"]["deleted"]["/payments/{id}"]["intent"], "PAY-2")
        self.assertIn("/old", api["legacy"]["deleted"])
        self.assertNotIn("api:pay-api:/payments", ledger["pages"]["local"])  # the path's page is its first method's
        self.assertEqual(ledger["pages"]["local"]["api:pay-api:POST:/payments"]["title"], "pay-api POST /payments")
        self.assertTrue(self.page(w, "4.6/pay-api/payments-id.md").startswith("# [DELETED] pay-api /payments/{id}\n"))
        self.assertIn("- [/old](pay-api/old.md) · removed by PAY-0", self.page(w, "4.6/pay-api.md"))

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

    def test_setup_with_e2e_gives_a_suite_the_gate_runs(self):
        target = self.tmp / "demo"
        port = str(29000 + os.getpid() % 900)
        proc = subprocess.run([str(ROOT / "examples" / "demo" / "setup.sh"), "--seed-solution", "--with-e2e", str(target)],
                              capture_output=True, text=True, env={**os.environ, "DEMO_E2E_PORT": port})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ws = target / "demo-workspace"
        ctl = ROOT / "skills" / "factory" / "scripts" / "factoryctl"
        status = json.loads(subprocess.run([str(ctl), "status", "--json"], cwd=ws, capture_output=True, text=True).stdout)
        self.assertTrue(status["e2e"])
        self.assertIn("## Test levels", (ws / ".software-factory" / "intents" / EPIC / "PAY-1" / "solution.md").read_text())
        plan = subprocess.run([str(ctl), "plan", "check", "PAY-1"], cwd=ws, capture_output=True, text=True)
        self.assertEqual(plan.returncode, 0, plan.stdout + plan.stderr)
        self.assertEqual(git(ws, "status", "--porcelain"), "")
        env = {**os.environ, "BASE_URL": f"http://localhost:{port}"}
        self.assertFalse((ws / "tests" / "serve.py").exists())  # v2.14: the App is pay-api's, not the suite's
        self.assertTrue((ws / "pay-api" / "src" / "pay" / "server.py").is_file())
        by_hand = {k: v for k, v in os.environ.items() if k != "BASE_URL"}  # stack.py reads the port from factory.toml
        start = subprocess.run([sys.executable, "tests/stack.py", "start"], cwd=ws, env=by_hand, capture_output=True,
                               text=True, timeout=30)
        try:
            self.assertEqual(start.returncode, 0, start.stderr)
            api = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests/api", "-t", "tests/api"],
                                 cwd=ws, env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(api.returncode, 0, api.stderr)
        finally:
            subprocess.run([sys.executable, "tests/stack.py", "stop"], cwd=ws, env=env, timeout=30)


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
                         "!! .software-factory/intents/PAY-E1/PAY-1/attachments/")
        self.assertIn("not found", w.run("intent", "attachments", "PAY-9", ok=False)["error"])

    def test_preflight_warns_until_source_attachments_are_ignored(self):
        w = Workspace(self.tmp)
        gitignore = w.ws / ".gitignore"
        gitignore.write_text(gitignore.read_text().replace(".software-factory/intents/*/attachments/\n", ""))
        checks = by_id(w.run("preflight"))
        self.assertEqual(checks["gitignore-attachments"]["status"], "warn")
        self.assertIn("ADR-0011", checks["gitignore-attachments"]["detail"])
        self.assertEqual(w.run("workspace", "init")["updated"], [".gitignore (1 line added)"])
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
        self.assertEqual(w.run("workspace", "init")["updated"], [".gitignore (1 line added)"])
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
    """v2.5: fixes from the OPS-182 trial, and migrating an Intent started before v2.4."""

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

    def test_a_long_ask_is_refused_before_anything_changes(self):  # v2.30; a warning before
        w = Workspace(self.tmp)
        w.to_building()
        w.run("finding", "add", "PAY-1", "--severity", "blocking", "--source", "code-review", "--text", "gap")
        w.run("finding", "triage", "PAY-1", "F-001", "--verdict", "real", "--route", "intent-gap", "--group", "G1")
        w.escalation("intent-gap")
        self.assertIn("--ask is 130 characters", w.run("finding", "escalate", "PAY-1", "--group", "G1", "--ask", "x" * 130, ok=False)["error"])
        self.assertEqual(w.run("status", "PAY-1")["state"], "building")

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
        architecture = record.page(w, "4.2.md")
        section = architecture[architecture.index("## Data flow diagrams"):architecture.index("## Architecture decisions")]
        self.assertIn("### task", section)
        self.assertIn("task v2", section)
        self.assertNotIn("|new task|", section)  # one current diagram per flow
        self.assertIn("|new task|", record.page(w, "7/PAY-1/PAY-1.md"))
        self.assertIn("## Data flow diagrams", record.page(w, "7/PAY-2/PAY-2.md"))


class StatusSyncTests(TempCase):
    """v2.6, ADR-0013: Status Sync moves a Jira Source Issue's status forward to the status mapped to its state."""

    def verified(self, w: Workspace, iid: str = "PAY-1") -> dict:
        created = w.run("intent", "new", iid, "--kind", "story", "--title", "Retry payment", *JIRA_EPIC)  # a Jira key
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
        # walkthrough (PAY-5): the DEV is told the branch's name, without looking it up
        self.assertIn(f"the workspace is on its Intent Branch {self.BRANCH}", state["message"])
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
        ledger = w.ws / ".software-factory" / "sds" / "PAY.json"
        ledger.parent.mkdir(parents=True)
        ledger.write_text("{}")
        git(w.ws, "add", str(ledger))
        git(w.ws, "commit", "--quiet", "-m", "PAY-9: Technical Record of PAY planned")
        git(w.ws, "switch", "--quiet", self.BRANCH)
        error = w.run("publish", "plan", "PAY-1", ok=False)["error"]
        self.assertIn("feature/PAY-9-other", error)
        git(w.ws, "branch", "--quiet", "-D", "feature/PAY-9-other")
        self.assertEqual(w.run("publish", "local", "PAY-1")["state"], "published")
        self.assertEqual(git(w.ws, "status", "--porcelain", "--", "published", "stories"), "")
        result = w.run("pr", "workspace", "PAY-1")
        self.assertEqual(result["pr"], f"local branch {self.BRANCH} in the workspace (merge into main)")

    def test_a_rebase_that_drops_the_ledger_sets_the_target_back_to_pending(self):
        w = Workspace(self.tmp)
        self._published(w)
        w.run("publish", "local", "PAY-1")
        ledger = w.ws / ".software-factory" / "sds" / "PAY.json"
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
        w.write("intent.md", "child", "PAY-1.1")  # scope writes it after the breakdown's commit
        self.assertIn("merge into main", w.run("pr", "workspace", "PAY-1")["pr"])
        self.assertEqual(git(w.ws, "status", "--porcelain", "--", ".software-factory/intents"), "")
        self.assertEqual(git(w.ws, "log", "-1", "--format=%s"), "PAY-1: intent.md of Child Intents PAY-1.1, PAY-1.2\n")
        error = w.run("intent", "checkout", "PAY-1.1", ok=False)["error"]
        self.assertIn("starts once PAY-1's breakdown is on the Base Branch", error)
        git(w.ws, "switch", "--quiet", "main")
        git(w.ws, "merge", "--quiet", "--no-ff", "-m", "merge PAY-1", self.BRANCH)
        result = w.run("intent", "checkout", "PAY-1.1")
        self.assertEqual(result["branch"], "feature/PAY-1.1-part-pay-1-1")
        self.assertEqual(w.run("status", "PAY-1.1")["workspace_branch"], "feature/PAY-1.1-part-pay-1-1")


class UnitTests(unittest.TestCase):
    def test_a_yaml_spec_is_read_as_data(self):  # v2.21: the endpoint pages' tables, standard library only
        from factoryctl import openapi
        text = ('openapi: 3.0.0  # c\ninfo:\n  title: "A \\"quoted\\" one"\n  description: |\n    line one\n\n    line two\n'
                '  x-folded: >-\n    a\n    b\n  x-plain: one\n    two\n  x-multi: "first\n    second \\\n    third"\n'
                "  x-single: 'it''s'\ntags:\n- name: a\n  description: b # not this\n- [x, 'y, z']\nempty:\n"
                'flow: {a: 1, b: [true, null, 2.5], c: d (e.g., f)}\nlist:\n  -\n    k: v\n  - - nested\n'
                "'200': ok\nurl: http://x/#frag\n")
        self.assertEqual(openapi.load(text, "a.yaml"), {
            "openapi": "3.0.0",
            "info": {"title": 'A "quoted" one', "description": "line one\n\nline two\n", "x-folded": "a b",
                     "x-plain": "one two", "x-multi": "first second third", "x-single": "it's"},
            "tags": [{"name": "a", "description": "b"}, ["x", "y, z"]], "empty": None,
            "flow": {"a": 1, "b": [True, None, 2.5], "c": "d (e.g.", "f)": None},
            "list": [{"k": "v"}, ["nested"]], "200": "ok", "url": "http://x/#frag"})
        self.assertIsNone(openapi.load("a: &x 1\nb: *x\n", "a.yaml"))  # anchors: not read, rather than read wrong
        self.assertIsNone(openapi.load("a: [1\n", "a.yaml"))
        self.assertEqual(openapi.load('{"a": [1]}', "a.json"), {"a": [1]})
        self.assertEqual(openapi.written("components:\n  schemas:\n    A:  # the A\n      type: string\n    B: {}\n",
                                         "a.yaml", "#/components/schemas/A"), "A:  # the A\n  type: string")
        self.assertIsNone(openapi.written("components: {}\n", "a.yaml", "#/components/schemas/A"))

    def test_a_spec_links_to_its_file_on_github_without_credentials(self):
        from factoryctl import techrecord
        repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        git(repo, "init", "--quiet")
        for url, web in (("git@github.com:example-org/pay-api.git", "https://github.com/example-org/pay-api"),
                         ("https://user:ghp_secret@github.com/example-org/pay-api.git", "https://github.com/example-org/pay-api"),
                         ("ssh://git@github.example.com/example-org/pay-api", "https://github.example.com/example-org/pay-api"),
                         ("https://gitlab.com/example-org/pay-api.git", ""), ("/tmp/pay-api.git", "")):
            subprocess.run(["git", "-C", str(repo), "remote", "remove", "origin"], capture_output=True)
            git(repo, "remote", "add", "origin", url)
            self.assertEqual(techrecord.web_url(repo), web)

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
                  "--title", "Count payment retries", "--app", "PAY", "--why", "Nobody sees retries", "--ac", "retries are counted",
                  "--evidence", "pay-api/src/app.py:1")
        w.run("gate", "run", "PAY-1")
        w.write("review.md", "# Review Pack\n")
        w.run("proof", "run", "PAY-1")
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

    def test_publish_records_a_childs_estimated_and_actual_size(self):
        # v2.17: the Delivery Record of a Child Intent compares its size in breakdown.md with what was delivered
        w = Workspace(self.tmp)
        w.to_split()
        w.breakdown([("PAY-1.1", "AC-1, AC-2", "", "3", "ok", "~85"), ("PAY-1.2", "AC-3", "PAY-1.1", "4")])
        w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved")
        sha = git(w.ws / "pay-api", "rev-parse", "HEAD").strip()
        w.change("src/size.py", "a = 1\nb = 2\n")
        w.change("package.json", "{\n}\n")  # a dependency manifest: not counted
        w.child("PAY-1.1")
        state_file = w.trail("PAY-1.1") / "state.json"
        state = json.loads(state_file.read_text())
        state.update(state="merged", repos={"pay-api": {"branch": "main", "base_branch": "main", "base_sha": sha}})
        state_file.write_text(json.dumps(state))
        w.write("plan.json", json.dumps({"tasks": [{"id": "DT-1"}, {"id": "DT-2"}]}), "PAY-1.1")
        w.write("delivery.md", "# Delivery Record PAY-1.1\n\n## Quality Gate\n\npassed\n\n## Deferred Work\n\n", "PAY-1.1")
        w.run("publish", "local", "PAY-1.1")
        record = (w.trail("PAY-1.1") / "delivery.md").read_text()
        self.assertLess(record.index("## Size: estimated and actual"), record.index("## Deferred Work"))
        for part in ("| Development Tasks | 3 | 2 |", "| Changed lines | ~85 | 2 (pay-api 2) |"):
            self.assertIn(part, record)
        self.assertEqual(json.loads(state_file.read_text())["size"],
                         {"estimated_tasks": 3, "estimated_lines": "~85", "tasks": 2, "lines": {"pay-api": 2}})
        w.run("publish", "local", "PAY-1.1")  # written again, never twice
        self.assertEqual((w.trail("PAY-1.1") / "delivery.md").read_text().count("## Size: estimated and actual"), 1)

    def test_a_child_from_before_v2_17_has_no_estimate(self):
        w = Workspace(self.tmp)
        w.to_split()
        w.breakdown([("PAY-1.1", "AC-1, AC-2", ""), ("PAY-1.2", "AC-3", "PAY-1.1")])
        w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved")
        parent = json.loads((w.trail() / "state.json").read_text())
        parent["breakdown"] = [{k: v for k, v in r.items() if k not in ("tasks", "lines", "min_size")}
                               for r in parent["breakdown"]]
        (w.trail() / "state.json").write_text(json.dumps(parent))
        git(w.ws, "commit", "--quiet", "-am", "PAY-1: a breakdown approved before v2.17")
        w.child("PAY-1.1")
        state_file = w.trail("PAY-1.1") / "state.json"
        state = json.loads(state_file.read_text())
        state.update(state="merged", repos={"pay-api": {"branch": "gone", "base_branch": "main", "base_sha": "0" * 40}})
        state_file.write_text(json.dumps(state))
        w.write("delivery.md", "# Delivery Record PAY-1.1\n", "PAY-1.1")
        w.run("publish", "local", "PAY-1.1")
        record = (w.trail("PAY-1.1") / "delivery.md").read_text()
        self.assertIn("| Development Tasks | – | – |", record)
        self.assertIn("| Changed lines | – | – |", record)

    def test_only_a_child_intent_gets_a_size_section(self):
        w = Workspace(self.tmp)
        self.to_published(w)
        self.assertNotIn("## Size", (w.trail() / "delivery.md").read_text())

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
        w.run("proof", "run", "PAY-1")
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
        intent = (w.ws / "published" / "PAY" / "7" / "PAY-1" / "PAY-1.md").read_text()
        self.assertIn("async callback", intent)
        self.assertNotIn("A->>B: sync callback", intent)  # the Intent's page shows its current design
        self.assertIn("**Reopen 1**", intent)
        self.assertIn("the synchronous callback breaks TG-12", intent)
        record = (w.ws / "published" / "PAY" / "7" / "PAY-1.md").read_text()  # v2.16: the change record keeps each cycle
        log = [ln for ln in record.splitlines() if ln.startswith("- PAY-1, ")]
        self.assertEqual(len(log), 2, log)
        self.assertIn("first delivery", log[0])
        self.assertIn("feature/PAY-1-retry-payment merged", log[0])
        self.assertIn("reopen 1: the synchronous callback breaks TG-12", log[1])
        self.assertIn("feature/PAY-1-retry-payment-r1 merged", log[1])
        self.assertIn("**Status:** Pending Review", record)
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
        w.run("proof", "run", "PAY-1")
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
        ledger_file = w.ws / ".software-factory" / "sds" / "PAY.json"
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
        text = (w.ws / "published" / "PAY" / "4.2.md").read_text()
        self.assertIn("PAY-2, merged later", text)  # the diagram this cycle didn't touch isn't overwritten
        self.assertIn("Store it.", (w.ws / "published" / "PAY" / "7" / "PAY-1" / "PAY-1.md").read_text())
        self.assertNotIn("Change history", text)
        self.assertNotIn("Change history", (w.ws / "published" / "PAY" / "7" / "PAY-1" / "PAY-1.md").read_text())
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
        self.assertIn(".software-factory/intents/_archive/PAY-E1/PAY-1/state.json", moved)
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
        archive = w.ws / ".software-factory" / "intents" / "_archive" / EPIC / "PAY-1"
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
        self.assertFalse((w.ws / ".software-factory" / "intents" / EPIC / "PAY-1").exists())
        self.assertIn((branch, True), {(b["branch"], b["local"]) for b in result["branches"]})  # its own, merged
        self.assertFalse(gitutil.branch_exists(w.ws, branch))
        self.assertNotIn("archived", result)

    def test_reopen_brings_an_archived_intent_back_first(self):
        w = self.published()
        git(w.ws, "merge", "--quiet", w.run("housekeeping", "--apply")["archived"]["branch"])
        state = w.run("intent", "reopen", "PAY-1", *REOPEN)
        self.assertEqual(state["state"], "analysed")
        self.assertTrue((w.trail() / "state.json").exists())
        self.assertFalse((w.ws / ".software-factory" / "intents" / "_archive" / EPIC / "PAY-1").exists())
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
        where = {iid: f".software-factory/intents/{EPIC}/{iid}" for iid in states}
        for s in states.values():
            if not s["parent"]:
                s["epic"] = {"key": EPIC, "title": "Payments"}
        with mock.patch.object(housekeeping, "_states_at", return_value=(states, where)):
            plan = housekeeping._plan(cfg, "main", {})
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
        return w.run("intent", "new", iid, "--issue-type", "Bug", "--title", "Task IDs not newest first", *JIRA_EPIC)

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
        self.assertEqual(w.run("intent", "new", "OPS-2", "--issue-type", "task", "--title", "T", *JIRA_EPIC)["kind"], "jira-task")
        w.merge()
        error = w.run("intent", "new", "OPS-3", "--issue-type", "Sub-task", "--title", "T", ok=False)["error"]
        self.assertIn("a Jira 'Sub-task' isn't a Source Issue in this workspace", error)
        self.assertIn("add it to [sources] jira_issue_types", error)
        error = w.run("intent", "new", "OPS-3", "--issue-type", "Bug", "--kind", "story", "--title", "T", ok=False)["error"]
        self.assertIn("--kind story doesn't match a Jira 'Bug'", error)
        error = w.run("intent", "new", "OPS-3", "--title", "T", ok=False)["error"]
        self.assertIn("give --issue-type", error)

    def test_a_workspace_adds_its_own_issue_types(self):
        w = Workspace(self.tmp, knowledge='[sources]\njira_issue_types = { Defect = "bug" }\n')
        self.assertEqual(w.run("intent", "new", "QAM-1", "--issue-type", "Defect", "--title", "T", *JIRA_EPIC)["kind"], "bug")
        w.merge()
        self.assertEqual(w.run("intent", "new", "OPS-2", "--issue-type", "Story", "--title", "T", *JIRA_EPIC)["kind"], "story")
        w = Workspace(self.tmp / "own", knowledge='[sources]\njira_issue_types = { bug = "story" }\n')
        self.assertEqual(w.run("intent", "new", "QAM-1", "--issue-type", "Bug", "--title", "T", *JIRA_EPIC)["kind"], "story")
        w = Workspace(self.tmp / "bad", knowledge='[sources]\njira_issue_types = { Defect = "defect" }\n')
        self.assertIn("sources.jira_issue_types.Defect = 'defect' must be one of", w.run("config", "check", ok=False)["error"])

    def test_a_markdown_bug_says_so_in_its_front_matter(self):
        w = Workspace(self.tmp)
        path = w.ws / "stories" / "BUG-1.md"
        path.write_text("---\nstory_key: BUG-1\nissue_type: bug\ntested: [PAY-1]\nepic: PAY-E1\n---\n## Problem\n")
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
        w.run("intent", "new", "OPS-2", "--issue-type", "Story", "--title", "T", *JIRA_EPIC)  # the main workflow
        self.assertEqual(w.run("jira", "plan", "OPS-2", "--current", "Backlog")["steps"], ["Requirement Analysis"])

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
        path.write_text("---\nstory_key: BUG-1\nissue_type: bug\ntested: [PAY-1]\nepic: PAY-E1\n---\n## Problem\n")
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
        page = (record / "7" / "BUG-1" / "BUG-1.md").read_text()
        for part in ("# BUG-1 · Bug · Task IDs not newest first", "(Bug)", "## Root cause",
                     "The list is read unsorted at pay-api/src/app.py:2."):
            self.assertIn(part, page)
        change = (record / "7" / "BUG-1.md").read_text()  # v2.16: its root cause is in the change record's Key Changes
        self.assertIn("- [BUG-1 · Bug · Task IDs not newest first](BUG-1/BUG-1.md)", change)
        self.assertIn("  - **Root cause** — ", change)


class KnowledgeTests(TempCase):
    """v2.9: the Tech Gov KB's skills from the Skill Marketplace. A local repo stands in for the marketplace, and
    npx is never run: subprocess.run is wrapped to record its argv."""

    MARKET = {"source": "corp/skills", "recommended": ["corp-go"]}
    TECH_GOV = ('[knowledge]\ntech_gov = [{ kind = "skill", name = "corp-go", source = "corp/skills" }, '
                '{ kind = "skill", name = "corp-k8s", source = "corp/skills" }, '
                '{ kind = "skill", name = "corp-java", source = "ask the platform team" }]')

    def marketplace(self) -> Path:
        return make_remote(self.tmp, "corp-skills", {
            "skills/corp-go/SKILL.md": "---\nname: corp-go\ndescription: >\n  Go services: hexagonal layout,\n"
                                       "  the corporate stack.\n---\n# Go\n",
            "skills/corp-notes/SKILL.md": "---\nname: corp-notes\ndescription: Notes: SDS sections 4.2 to 4.6\n---\n",
            "plugins/demo/skills/greet/SKILL.md": "---\nname: greet\ndescription: hi\n---\n",
            "README.md": "skills\n"})

    def test_available_lists_the_marketplace_with_the_recommended_skills_first(self):
        w = Workspace(self.tmp, knowledge='[knowledge]\ntech_gov = [{ kind = "skill", name = "corp-notes", '
                                          'source = "corp/skills" }]')
        market = self.marketplace()
        with mock.patch("factoryctl.knowledge.marketplace", return_value=self.MARKET), \
                mock.patch("factoryctl.knowledge._clone_url", return_value=str(market)):
            result = w.run("knowledge", "available")
        self.assertTrue(result["live"])
        self.assertEqual(result["source"], "corp/skills")
        self.assertEqual([(s["name"], s["recommended"], s["in_tech_gov"]) for s in result["skills"]],
                         [("corp-go", True, False), ("corp-notes", False, True)])  # greet is outside skills/
        self.assertEqual(result["skills"][0]["description"], "Go services: hexagonal layout, the corporate stack.")
        self.assertEqual(result["skills"][1]["description"], "Notes: SDS sections 4.2 to 4.6")  # not strict YAML
        self.assertIn("[x] corp-go", result["message"])

    def test_available_falls_back_to_the_recommended_skills_when_the_marketplace_cant_be_read(self):
        w = Workspace(self.tmp)
        with mock.patch("factoryctl.knowledge.marketplace", return_value=self.MARKET), \
                mock.patch("factoryctl.knowledge._clone_url", return_value=str(self.tmp / "no-such-repo")):
            result = w.run("knowledge", "available")
        self.assertFalse(result["live"])
        self.assertEqual([s["name"] for s in result["skills"]], ["corp-go"])
        self.assertIn("couldn't read corp/skills", result["note"])
        self.assertIn("not a skill source", w.run("knowledge", "available", "--source", "see the wiki", ok=False)["error"])

    def test_no_marketplace_is_bundled_so_the_dev_names_one(self):
        w = Workspace(self.tmp)
        result = w.run("knowledge", "available")
        self.assertEqual((result["source"], result["live"], result["skills"]), ("", False, []))
        self.assertIn("--source", result["message"])
        with mock.patch("factoryctl.knowledge._clone_url", return_value=str(self.marketplace())):
            result = w.run("knowledge", "available", "--source", "corp/skills")
        self.assertEqual([(s["name"], s["recommended"]) for s in result["skills"]],
                         [("corp-go", False), ("corp-notes", False)])

    def _npx(self, returncode: int = 0, output: str = ""):
        calls: list[list[str]] = []
        real = subprocess.run

        def run(cmd, *args, **kwargs):
            if Path(cmd[0]).name == "npx":
                calls.append(list(cmd))
                self.assertEqual(kwargs.get("stdin"), subprocess.DEVNULL)
                return subprocess.CompletedProcess(cmd, returncode, output, "")
            return real(cmd, *args, **kwargs)
        return calls, run

    def test_install_runs_npx_once_per_source_and_leaves_free_text_sources_to_the_dev(self):
        w = Workspace(self.tmp, knowledge=self.TECH_GOV)
        calls, run = self._npx()
        with mock.patch("factoryctl.knowledge.shutil.which", return_value="/usr/bin/npx"), \
                mock.patch("factoryctl.knowledge.subprocess.run", side_effect=run):
            result = w.run("knowledge", "install", "corp-go", "corp-k8s", "corp-java")
        self.assertEqual(calls, [["/usr/bin/npx", "skills", "add", "corp/skills", "-s", "corp-go", "-s", "corp-k8s",
                                  "-p", "-y"]])
        self.assertEqual(result["installed"], ["corp-go", "corp-k8s"])
        self.assertEqual(result["manual"], [{"name": "corp-java", "fix": "install the 'corp-java' skill in your "
                                             "agent, from ask the platform team"}])
        self.assertIn("commit .agents/skills/", result["message"])

    def test_preflight_warns_until_a_skill_is_in_the_workspace_itself(self):
        w = Workspace(self.tmp, knowledge=self.TECH_GOV)
        checks = by_id(w.run("preflight"))
        self.assertEqual(checks["tech-gov-installed:corp-go"]["status"], "warn")  # the agent may have it elsewhere
        self.assertIn("run /factory init to install it into the workspace", checks["tech-gov-installed:corp-go"]["fix"])
        self.assertNotIn("tech-gov-installed:corp-java", checks)  # a free-text source isn't installed by the factory
        skill = w.ws / ".agents" / "skills" / "corp-go" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: corp-go\n---\n")
        checks = by_id(w.run("preflight"))
        self.assertEqual(checks["tech-gov-installed:corp-go"]["status"], "ok")
        self.assertEqual(checks["tech-gov-installed:corp-k8s"]["status"], "warn")

    def test_install_refuses_a_skill_that_isnt_in_tech_gov(self):
        w = Workspace(self.tmp, knowledge=self.TECH_GOV)
        result = w.run("knowledge", "install", "corp-go", "other", ok=False)
        self.assertIn("not a skill entry in [knowledge] tech_gov: other", result["error"])
        self.assertIn("name the Tech Gov skills", w.run("knowledge", "install", ok=False)["error"])

    def test_a_failed_install_reports_the_command_to_run(self):
        w = Workspace(self.tmp, knowledge=self.TECH_GOV)
        calls, run = self._npx(1, "\x1b[31mERROR\x1b[0m Skill not found: corp-go\n")
        with mock.patch("factoryctl.knowledge.shutil.which", return_value="/usr/bin/npx"), \
                mock.patch("factoryctl.knowledge.subprocess.run", side_effect=run):
            result = w.run("knowledge", "install", "corp-go", ok=False)
        self.assertEqual(result["exit"], 1)
        self.assertEqual(result["installed"], [])
        self.assertEqual(result["failed"][0]["error"], "ERROR Skill not found: corp-go")
        self.assertIn("run it yourself: npx skills add corp/skills -s corp-go -p -y", result["message"])
        with mock.patch("factoryctl.knowledge.shutil.which", return_value=None):
            result = w.run("knowledge", "install", "corp-go", ok=False)
        self.assertIn("npx was not found", result["failed"][0]["error"])


class UpgradeTests(TempCase):
    """v2.11: /factory upgrade. npx is never run: subprocess.run is wrapped to record its argv, and a fake update
    writes the new VERSION. The git caches pull from local bare repos."""

    def setUp(self):
        super().setUp()
        self.kb = make_remote(self.tmp, "tech-gov", {"rules.md": "v1\n"})
        self.w = Workspace(self.tmp, knowledge=(
            '[knowledge]\ntech_gov = [{ kind = "skill", name = "corp-go", source = "corp/skills" }, '
            '{ kind = "skill", name = "corp-k8s", source = "corp/skills" }, '
            f'{{ kind = "git", url = "{self.kb}" }}]'))

    def install(self, source: str = "panitw/software-factory", version: str = "2.10.0") -> None:
        ws = self.w.ws
        lock = {"version": 2, "skills": {n: {"source": source, "sourceType": "github", "commit": "a" * 40}
                                         for n in ("factory", "factory-intake", "factory-scope", "factory-design",
                                                   "factory-build", "factory-accept")}}
        lock["skills"]["corp-go"] = {"source": "corp/skills", "sourceType": "github", "commit": "b" * 40}
        (ws / "skills-lock.json").write_text(json.dumps(lock))
        for name, text in (("factory/VERSION", version + "\n"), ("factory/SKILL.md", "---\nname: factory\n---\n"),
                           ("corp-go/SKILL.md", "---\nname: corp-go\n---\n")):
            (ws / ".agents" / "skills" / name).parent.mkdir(parents=True, exist_ok=True)
            (ws / ".agents" / "skills" / name).write_text(text)
        git(ws, "add", "-A")
        git(ws, "commit", "--quiet", "-m", "install the factory")

    def npx(self, fail: str = ""):
        calls: list[list[str]] = []
        real = subprocess.run
        ws = self.w.ws

        def run(cmd, *args, **kwargs):
            if Path(cmd[0]).name != "npx":
                return real(cmd, *args, **kwargs)
            calls.append(list(cmd[1:]))
            if fail and fail in cmd:
                return subprocess.CompletedProcess(cmd, 1, "Error: no access\n", "")
            if cmd[1:4] == ["skills", "update", "-p"] and "panitw/software-factory" in cmd:
                (ws / ".agents" / "skills" / "factory" / "VERSION").write_text("2.11.0\n")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return calls, mock.patch.multiple("factoryctl.knowledge", shutil=mock.DEFAULT, subprocess=mock.DEFAULT), run

    def upgrade(self, *args: str, fail: str = "", ok: bool = True):
        calls, patcher, run = self.npx(fail)
        with patcher as m:
            m["shutil"].which.return_value = "/usr/bin/npx"
            m["subprocess"].run.side_effect = run
            m["subprocess"].DEVNULL = subprocess.DEVNULL
            m["subprocess"].TimeoutExpired = subprocess.TimeoutExpired
            result = self.w.run("upgrade", *args, ok=ok)
        return result, calls

    def test_the_version_file_matches_the_plugin(self):
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())
        self.assertEqual((ROOT / "skills" / "factory" / "VERSION").read_text().strip(), plugin["version"])
        self.assertEqual(self.w.run("status")["factory_version"], plugin["version"])  # the helper's own: none installed
        self.install(version="2.10.0")
        self.assertEqual(self.w.run("status")["factory_version"], "2.10.0")  # the workspace's installed copy

    def test_upgrade_updates_the_factory_the_tech_gov_skills_and_the_git_caches(self):
        self.install()
        other = other_clone(self.tmp, self.kb)
        (other / "rules.md").write_text("v2\n")
        git(other, "commit", "--quiet", "-am", "tighten a rule")
        self.w.run("config", "check")  # clones the KB into the cache
        git(other, "push", "--quiet", "origin", "HEAD")
        result, calls = self.upgrade()
        self.assertEqual(calls, [
            ["skills", "update", "-p", "-y", "--source", "panitw/software-factory", "--discover", "--prune"],
            ["skills", "update", "-p", "-y", "--source", "corp/skills", "corp-go"]])  # corp-k8s isn't installed here
        self.assertEqual((result["version_before"], result["version_after"]), ("2.10.0", "2.11.0"))
        self.assertTrue(result["changes"].endswith("/docs/spec/v2.11-development-loop.md#what-changed-in-v211"))
        self.assertEqual([s["status"] for s in result["steps"]], ["updated", "updated", "updated"])
        cache = Path(result["steps"][2]["detail"])
        self.assertEqual((cache / "rules.md").read_text(), "v2\n")
        self.assertIn("skills-lock.json", result["to_commit"])
        self.assertIn("factory 2.10.0 → 2.11.0", result["message"])
        self.assertIn("restart your agent, then run /factory init", result["message"])

    def test_a_failed_step_is_reported_and_the_rest_carry_on(self):
        self.install()
        result, calls = self.upgrade(fail="corp/skills", ok=False)
        self.assertEqual(result["exit"], 1)
        self.assertEqual([s["status"] for s in result["steps"]], ["updated", "failed", "updated"])
        self.assertIn("run it yourself: npx skills update -p -y --source corp/skills corp-go", result["message"])

    def test_a_workspace_installed_from_another_repository_migrates_only_on_yes(self):
        self.install(source="corp/software-factory")
        result, calls = self.upgrade()
        self.assertEqual(calls, [])
        self.assertEqual(result["needs_migration"]["from"], ["corp/software-factory"])
        self.assertIn("run upgrade --migrate", result["message"])
        result, calls = self.upgrade("--migrate")
        self.assertEqual(calls[:2], [
            ["skills", "remove", "factory", "factory-accept", "factory-build", "factory-design", "factory-intake",
             "factory-scope", "-y"],
            ["skills", "add", "panitw/software-factory", "-p", "-y"]])
        self.assertEqual(result["steps"][0]["status"], "migrated")

    def test_an_install_from_before_the_version_file_is_named_so(self):
        self.install()
        (self.w.ws / ".agents" / "skills" / "factory" / "VERSION").unlink()
        git(self.w.ws, "commit", "--quiet", "-am", "an install from before v2.11")
        calls, patcher, run = self.npx()
        with patcher as m:  # an update that brings no VERSION file
            m["shutil"].which.return_value = "/usr/bin/npx"
            m["subprocess"].run.side_effect = lambda cmd, *a, **k: subprocess.CompletedProcess(cmd, 0, "", "")
            m["subprocess"].DEVNULL = subprocess.DEVNULL
            result = self.w.run("upgrade")
        self.assertEqual(result["version_before"], "")
        self.assertIn("factory a version before 2.11: no new version", result["message"])

    def test_upgrade_moves_the_sds_ledgers_and_names_apps_without_a_space(self):
        # v2.16 (ADR-0019): technical-record/ becomes sds/, staged for the DEV to commit with the upgrade
        self.install()
        old = self.w.ws / ".software-factory" / "technical-record"
        old.mkdir()
        (old / "PAY.json").write_text('{"app": "PAY"}\n')
        (old / "test-coverage.md").write_text("# Test coverage\n")
        git(self.w.ws, "add", "-A")
        git(self.w.ws, "commit", "--quiet", "-m", "a ledger from v2.15")
        result, _ = self.upgrade()
        self.assertEqual([s["status"] for s in result["steps"][-2:]], ["moved", "moved"])
        self.assertFalse(old.exists())
        self.assertTrue((self.w.ws / ".software-factory" / "sds" / "PAY.json").is_file())
        staged = git(self.w.ws, "diff", "--cached", "--name-status")
        self.assertIn("R100\t.software-factory/technical-record/PAY.json\t.software-factory/sds/PAY.json", staged)
        self.assertEqual(git(self.w.ws, "log", "-1", "--format=%s"), "a ledger from v2.15\n")  # never commits
        self.assertIn(".software-factory/sds", result["to_commit"])
        self.assertEqual(result["apps_without_space"], ["PAY"])

    def test_a_copy_install_is_left_to_the_dev(self):
        result, calls = self.upgrade()
        self.assertEqual(result["steps"][0]["status"], "manual")
        self.assertIn("copy skills/ from a fresh clone", result["steps"][0]["detail"])

    def test_upgrade_is_refused_on_an_intent_branch_or_with_uncommitted_skills(self):
        self.install()
        git(self.w.ws, "switch", "--quiet", "-c", "feature/PAY-1-retry-payment")
        self.assertIn("an Intent Branch", self.upgrade(ok=False)[0]["error"])
        git(self.w.ws, "switch", "--quiet", "main")
        (self.w.ws / ".agents" / "skills" / "factory" / "SKILL.md").write_text("edited\n")
        result, calls = self.upgrade(ok=False)
        self.assertIn("uncommitted changes", result["error"])
        self.assertEqual(calls, [])



FAKE_STACK = """\
import os, pathlib, sys
step = sys.argv[1]
with pathlib.Path(os.environ["E2E_LOG"]).open("a") as log:
    log.write(f"{step} {os.environ.get('BASE_URL', '')}\\n")
files = os.environ.get("FACTORY_SUITE_FILES")
if files:  # the second run (v2.28)
    pathlib.Path(os.environ["E2E_LOG"] + "." + step).write_text(files + os.environ["FACTORY_NO_RETRIES"])
    sys.exit(int(os.environ.get("FAIL_AGAIN", "0")))
sys.exit(int(os.environ.get("FAIL_" + step.upper(), "0")))
"""

LEVELS_SOLUTION = "# Solution\n\n## Test levels\n\n| EC | Level | Priority | Why |\n|---|---|---|---|\n{rows}\n## Boundaries\n\n- none\n"


class EndToEndSuiteTests(TempCase):
    """v2.12: the End-to-End Suite under the workspace's tests/, run by the Quality Gate. The stack and the suite are
    a fake: one Python script that logs each step and fails the steps the [e2e] env asks it to."""

    def suite(self, w: Workspace, fail: str = "", steps: tuple[str, ...] = ("start", "api", "ui", "stop"),
              extra: str = "") -> Path:
        log = self.tmp / "e2e.log"
        (w.ws / "tests").mkdir(exist_ok=True)
        (w.ws / "tests" / "fake_stack.py").write_text(FAKE_STACK)
        env = {"E2E_LOG": str(log), "BASE_URL": "http://localhost:8080", **({f"FAIL_{fail.upper()}": "1"} if fail else {})}
        lines = [f"{step} = {toml_list([PY, 'tests/fake_stack.py', step])}" for step in steps]
        lines.append("env = { " + ", ".join(f'{k} = {json.dumps(v)}' for k, v in env.items()) + " }")
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text() + "\n[e2e]\n" + "\n".join(lines) + "\n" + extra)
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "End-to-End Suite")
        return log

    def levels(self, rows: str = "| EC-1 | API | P1 | a call to one service |\n") -> str:
        return LEVELS_SOLUTION.format(rows=rows)

    def suite_task(self, n: int = 2, files: tuple[str, ...] = ("tests/api/retry.spec.ts",)) -> dict:
        return task(n, repos=("workspace",), files=list(files))

    def building(self, w: Workspace, rows: str | None = None, **plan_extra) -> None:
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", w.impact())
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", self.levels(rows) if rows is not None else self.levels())
        plan = {"tasks": [task(1), self.suite_task()], "workspace": {"paths": ["tests/api/**"]}, **plan_extra}
        w.plan(**plan)
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.review("pass")
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")
        w.run("branch", "create", "PAY-1")

    def spec(self, w: Workspace, rel: str = "tests/api/retry.spec.ts", text: str = "test('retries once', ...)\n") -> None:
        path = w.ws / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def cover(self, w: Workspace, *entries: tuple[str, str, str]) -> None:
        w.write("coverage.json", json.dumps({"EC-1": [{"repo": r, "file": f, "test": t} for r, f, t in entries]}))

    def test_config_e2e_is_checked_and_makes_the_check_required(self):
        def errors(text: str) -> str:
            with self.assertRaises(ConfigError) as ctx:
                cfgmod.validate(__import__("tomllib").loads(text))
            return str(ctx.exception)
        base = '[workspace]\nname = "pay"\n[[apps]]\nname = "PAY"\nprefix = "pay-"\n'
        self.assertIn("[e2e] needs api or ui", errors(base + '[e2e]\nstart = ["x"]\nstop = ["y"]\n'))
        self.assertIn("needs both start and stop", errors(base + '[e2e]\napi = ["x"]\nstart = ["y"]\n'))
        self.assertIn("e2e.env.base_url must be an UPPER_CASE name", errors(base + '[e2e]\napi = ["x"]\nenv = { base_url = "u" }\n'))
        self.assertIn("e2e.api must be an array of strings", errors(base + '[e2e]\napi = ["x", 3]\n'))
        self.assertIn("can't be named 'workspace'", errors(base + '[repos.workspace]\napp = "PAY"\nmode = "write"\n'
                                                           'gates = [{ kind = "test", run = ["x"] }, { kind = "lint", run = ["x"] }]\n'))
        w = Workspace(self.tmp)
        self.assertNotIn("e2e", cfgmod.load(w.ws).gate_rules()["required_checks"])
        self.suite(w)
        self.assertIn("e2e", cfgmod.load(w.ws).gate_rules()["required_checks"])
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('BASE_URL = "http://localhost:8080"', 'BASE_URL = "token=\'abcdefghijk\'"'))
        with self.assertRaises(ConfigError) as ctx:
            cfgmod.load(w.ws).gate_rules()
        self.assertIn("e2e.env.BASE_URL matches a secret pattern", str(ctx.exception))
        self.assertNotIn("abcdefghijk", str(ctx.exception))

    def test_the_gate_runs_the_suite_in_order_with_its_env_and_always_stops(self):
        w = Workspace(self.tmp)
        log = self.suite(w, fail="ui")
        self.building(w)
        w.change("src/app.py", "def run():\n    return 2\n")
        self.spec(w)
        self.cover(w, ("workspace", "tests/api/retry.spec.ts", "retries once"))
        result = w.run("gate", "run", "PAY-1")
        self.assertFalse(result["passed"])
        self.assertEqual(log.read_text().split("\n")[:4], [f"{s} http://localhost:8080" for s in ("start", "api", "ui", "stop")])
        self.assertEqual([c["kind"] for c in result["commands"] if c["repo"] == "workspace"],
                         ["e2e-start", "e2e-api", "e2e-ui", "e2e-stop"])
        self.assertEqual(result["checks"]["e2e"]["problems"], ["End-to-End Suite ui failed (exit 1)"])
        self.assertTrue(all(result["checks"][c]["passed"] for c in result["checks"] if c != "e2e"), result["checks"])
        self.assertEqual(result["changed"]["workspace"], ["tests/api/retry.spec.ts"])
        self.assertTrue(any("[e2e]" in f["text"] for f in w.run("finding", "list", "PAY-1")["findings"]))

    def steps(self, log: Path) -> list[str]:
        return [line.split()[0] for line in log.read_text().splitlines()]

    def test_changed_tests_run_again_before_stop(self):  # v2.28, ADR-0029
        w = Workspace(self.tmp)
        log = self.suite(w)
        self.building(w)
        w.run("e2e", "run", "PAY-1")
        self.assertEqual(self.steps(log), ["start", "api", "ui", "stop"])  # nothing changed yet: the run before the work
        log.unlink()
        self.spec(w)
        self.cover(w, ("workspace", "tests/api/retry.spec.ts", "retries once"))
        result = w.run("e2e", "run", "PAY-1")
        self.assertEqual(self.steps(log), ["start", "api", "ui", "api", "stop"])
        self.assertIn("api (second run, changed tests)", result["message"])
        self.assertEqual(Path(f"{log}.api").read_text(), '["tests/api/retry.spec.ts"]1')
        record = w.run("gate", "run", "PAY-1")
        self.assertTrue(record["passed"], record["checks"])
        self.assertEqual([c["kind"] for c in record["commands"] if c.get("second_run")], ["e2e-api"])

    def test_a_test_that_fails_the_second_time_fails_the_gate(self):
        w = Workspace(self.tmp)
        log = self.suite(w, fail="again")
        self.building(w)
        self.spec(w)
        self.cover(w, ("workspace", "tests/api/retry.spec.ts", "retries once"))
        self.assertIn("a test is flaky", w.run("e2e", "run", "PAY-1", ok=False)["message"])
        record = w.run("gate", "run", "PAY-1")
        self.assertEqual(len(record["checks"]["e2e"]["problems"]), 1)
        self.assertIn("api passed, then failed when run again", record["checks"]["e2e"]["problems"][0])
        self.assertEqual(self.steps(log)[-1], "stop")

    def test_only_levels_with_a_changed_file_run_again(self):
        w = Workspace(self.tmp)
        self.suite(w)
        self.building(w)
        self.spec(w, "tests/support/data.ts")
        self.assertEqual(e2e.repeats(cfgmod.load(w.ws)), {})
        self.spec(w, "tests/ui/pay.spec.ts")
        self.assertEqual(e2e.repeats(cfgmod.load(w.ws)), {"ui": ["tests/ui/pay.spec.ts"]})

    def test_an_intent_approved_before_the_suite_is_checked_as_before(self):
        # The suite reaches main while an approved Intent is in build, and its branch takes main in.
        w = Workspace(self.tmp)
        w.to_building()
        branch = gitutil.current_branch(w.ws)
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "trail")
        git(w.ws, "switch", "--quiet", "main")
        log = self.suite(w)
        git(w.ws, "switch", "--quiet", branch)
        git(w.ws, "merge", "--quiet", "--no-edit", "main")
        self.assertIn("plan.json OK", w.run("plan", "check", "PAY-1")["message"])
        w.change("src/app.py", "def run():\n    return 2\n")
        result = w.run("gate", "run", "PAY-1")
        self.assertTrue(result["passed"], result["checks"])
        self.assertTrue(log.read_text().startswith("start "))

    def test_a_failed_start_runs_only_stop_and_failed_repo_gates_skip_the_suite(self):
        w = Workspace(self.tmp)
        log = self.suite(w, fail="start")
        self.building(w)
        self.spec(w)
        self.cover(w, ("workspace", "tests/api/retry.spec.ts", "retries once"))
        result = w.run("gate", "run", "PAY-1")
        self.assertEqual([line.split()[0] for line in log.read_text().splitlines()], ["start", "stop"])
        self.assertEqual(result["checks"]["e2e"]["problems"], ["End-to-End Suite start failed (exit 1)"])
        log.unlink()

        w2 = Workspace(self.tmp / "two", test_cmd=FAIL)
        log2 = self.suite(w2)
        self.building(w2)
        w2.change("src/app.py", "def run():\n    return 2\n")
        result = w2.run("gate", "run", "PAY-1")
        self.assertFalse(result["checks"]["e2e"]["passed"])
        self.assertIn("repo gates failed", result["checks"]["e2e"]["skipped"])
        self.assertFalse(log2.exists())

    def test_a_required_e2e_check_without_e2e_fails(self):
        w = Workspace(self.tmp)
        rules = self.tmp / "rules.toml"
        rules.write_text((ROOT / "skills/factory/references/gate-rules.default.toml").read_text().replace(
            '"up-to-date"]', '"up-to-date", "e2e"]'))
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace("[loop]", f'[knowledge]\ngate_rules = {{ kind = "path", path = "{rules}" }}\n\n[loop]'))
        w.to_building()
        w.change("src/app.py", "def run():\n    return 2\n")
        self.assertIn("factory.toml has no [e2e]", " ".join(w.run("gate", "run", "PAY-1")["checks"]["e2e"]["problems"]))

    def test_the_suite_files_are_in_scope_secrets_and_dependencies(self):
        w = Workspace(self.tmp)
        self.suite(w)
        self.building(w)
        self.spec(w)
        self.spec(w, "tests/ui/retry.spec.ts", "x\n")
        self.spec(w, "tests/api/conf.ts", 'const password = "hunter2hunter2"\n')
        self.spec(w, "tests/package.json", "{}\n")
        (w.ws / "notes.md").write_text("the workspace's own files are not the Intent's scope\n")
        self.cover(w, ("workspace", "tests/api/retry.spec.ts", "retries once"))
        checks = w.run("gate", "run", "PAY-1")["checks"]
        scope = " ".join(checks["scope"]["problems"])
        self.assertIn("workspace/tests/ui/retry.spec.ts is outside the planned paths", scope)
        self.assertIn("workspace/tests/package.json is outside the planned paths", scope)
        self.assertNotIn("notes.md", scope)
        self.assertEqual(checks["secrets"]["problems"], ["workspace/tests/api/conf.ts matches secret pattern #6"])
        self.assertEqual(checks["dependencies"]["problems"],
                         ["workspace/tests/package.json changed without an approved dependency_changes entry"])

    def test_suite_changes_without_a_workspace_plan_are_out_of_scope(self):
        w = Workspace(self.tmp)
        w.to_building()
        w.change("src/app.py", "def run():\n    return 2\n")
        self.spec(w)
        self.assertIn("plan.json has no 'workspace' entry", " ".join(w.run("gate", "run", "PAY-1")["checks"]["scope"]["problems"]))

    def test_plan_check_reads_the_test_levels(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", w.impact())
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "solution")
        w.plan(workspace={"paths": ["tests/api/**"]})
        self.assertIn("factory.toml has no [e2e]", w.run("plan", "check", "PAY-1", ok=False)["error"])
        w.plan(tasks=[task(1)])
        w.write("solution.md", self.levels())
        self.assertIn("[e2e] has no api command", w.run("plan", "check", "PAY-1", ok=False)["error"])

        self.suite(w, steps=("api",))
        w.write("solution.md", "solution")
        self.assertIn("solution.md needs '## Test levels'", w.run("plan", "check", "PAY-1", ok=False)["error"])
        w.write("solution.md", self.levels("| EC-1 | Unit | P0 | pure logic |\n| EC-9 | E2E | P5 | |\n"
                                           "| EC-1 | Unit | P0 | again |\n"))
        error = w.run("plan", "check", "PAY-1", ok=False)["error"]
        for part in ("EC-1 is P0: a P0 case is also proven from outside", "Test levels names EC-9, which is not",
                     "Test levels has EC-1 more than once"):
            self.assertIn(part, error)
        w.write("solution.md", self.levels("| EC-1 | UI | P1 | a journey |\n"))
        self.assertIn("EC-1 is a UI test, but factory.toml [e2e] has no ui command", w.run("plan", "check", "PAY-1", ok=False)["error"])
        w.write("solution.md", self.levels())
        error = w.run("plan", "check", "PAY-1", ok=False)["error"]
        self.assertIn("plan.json needs 'workspace'", error)
        self.assertIn("no Development Task on 'workspace' changes files under tests/api/", error)
        w.plan(tasks=[task(1), self.suite_task()], workspace={"paths": ["src/**"]})
        self.assertIn("'src/**' is outside tests/", w.run("plan", "check", "PAY-1", ok=False)["error"])
        w.plan(tasks=[task(1), self.suite_task()], workspace={"paths": ["tests/api/**"]})
        w.run("plan", "check", "PAY-1")
        w.plan(repos=[{"name": "workspace", "paths": ["tests/**"]}], tasks=[task(1)])
        self.assertIn("the workspace is not a plan repo", w.run("plan", "check", "PAY-1", ok=False)["error"])

    def test_an_api_row_is_covered_under_tests_api_and_the_report_shows_each_kind(self):
        w = Workspace(self.tmp)
        self.suite(w)
        self.building(w)
        w.change("src/app.py", "def run():\n    return 2\n")
        self.spec(w)
        self.cover(w, ("pay-api", "tests/test_app.py", "test_run"))
        problems = " ".join(w.run("gate", "run", "PAY-1")["checks"]["coverage"]["problems"])
        self.assertIn("EC-1 is an API test in '## Test levels', but coverage.json has no test for it under workspace tests/api/", problems)
        self.cover(w, ("workspace", "tests/api/missing.spec.ts", "x"))
        self.assertIn("EC-1: workspace/tests/api/missing.spec.ts is not in the repo",
                      " ".join(w.run("gate", "run", "PAY-1")["checks"]["coverage"]["problems"]))
        self.cover(w, ("pay-api", "tests/test_app.py", "test_run"), ("workspace", "tests/api/retry.spec.ts", "retries once"))
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])

        report = w.run("coverage", "report", "PAY-1")
        row = report["rows"][0]
        self.assertEqual((row["ec"], row["level"], row["priority"]), ("EC-1", "api", "P1"))
        self.assertEqual([e["test"] for e in row["unit"]], ["test_run"])
        self.assertEqual([e["file"] for e in row["api"]], ["tests/api/retry.spec.ts"])
        self.assertEqual(row["ui"], [])
        self.assertIn("| EC | Case | Level | Priority | Unit | API | UI |", report["markdown"])
        self.assertIn("| EC-1 | Given a payment, when it is retried, then AC-1 holds | API | P1 | "
                      "pay-api · tests/test_app.py · test_run | workspace · tests/api/retry.spec.ts · retries once | — |",
                      report["markdown"])
        git(w.ws / "pay-api", "remote", "set-url", "origin", "git@github.com:example-org/pay-api.git")
        git(w.ws, "remote", "add", "origin", "https://github.com/example-org/pay-workspace.git")
        markdown = w.run("coverage", "report", "PAY-1")["markdown"]
        self.assertIn("[tests/test_app.py · test_run](https://github.com/example-org/pay-api/blob/main/tests/test_app.py#L1)", markdown)
        self.assertIn("(https://github.com/example-org/pay-workspace/blob/main/tests/api/retry.spec.ts#L1)", markdown)

    def test_a_test_link_with_spaces_in_its_path_is_still_a_link(self):
        # v2.21: a Bruno folder such as "10 — createTask spaces/10.1 ✅ ….yml" broke the [label](url) of its cell.
        w = Workspace(self.tmp)
        self.suite(w)
        self.building(w)
        rel = "tests/api/10 — retry (spaces)/10.1 ✅ retries → 200.yml"
        self.spec(w, rel, "retries once\n")
        self.cover(w, ("workspace", rel, "retries once"))
        git(w.ws, "remote", "add", "origin", "https://github.com/example-org/pay-workspace.git")
        markdown = w.run("coverage", "report", "PAY-1")["markdown"]
        url = ("https://github.com/example-org/pay-workspace/blob/main/tests/api/10%20%E2%80%94%20retry%20%28spaces%29/"
               "10.1%20%E2%9C%85%20retries%20%E2%86%92%20200.yml#L1")
        self.assertIn(f"]({url})", markdown)
        self.assertIn(f'<a href="{url}">', mdhtml.render(markdown))
        self.assertEqual(url_path("feature/a b"), "feature/a%20b")

    def test_a_report_cell_shows_angle_brackets_as_text(self):
        # The matrix cells lose their code marks, so PAY-<date> would read as an HTML tag in the Review Pack.
        cell = e2e._cell("it is PAY-<date>-999999 | six digits")
        self.assertEqual(cell, "it is PAY-\\<date\\>-999999 \\| six digits")
        self.assertIn("PAY-&lt;date&gt;-999999 | six digits", mdhtml.render(f"| Case |\n|---|\n| {cell} |\n"))
        self.assertEqual(e2e._cell("a [b]", "[", "]"), "a \\[b\\]")

    def test_review_diff_includes_the_suite_and_test_levels_are_locked(self):
        w = Workspace(self.tmp)
        self.suite(w)
        self.building(w)
        w.change("src/app.py", "def run():\n    return 2\n")
        self.spec(w)
        result = w.run("diff", "PAY-1")
        self.assertEqual(result["repos"]["workspace"]["test_files"], 1)
        self.assertEqual(result["repos"]["workspace"]["changed_lines"], 0)
        patch = (w.trail() / "review" / "diff-workspace.patch").read_text()
        self.assertIn("tests/api/retry.spec.ts", patch)
        self.assertNotIn(".software-factory", patch)
        self.assertEqual(w.run("review", "depth", "PAY-1")["changed_repos"], ["pay-api", "workspace"])
        w.write("solution.md", self.levels("| EC-1 | API | P3 | less important |\n"))
        self.assertIn("solution.md Test levels changed after the DEV approved it",
                      " ".join(w.run("gate", "run", "PAY-1")["checks"]["scope"]["problems"]))

    def test_preflight_finds_the_suite_commands_and_deep_runs_them(self):
        w = Workspace(self.tmp)
        log = self.suite(w, extra="")
        checks = by_id(run_in(w.ws, "preflight"))
        self.assertEqual(checks["e2e-commands"]["status"], "ok")
        self.assertNotIn("deep:e2e", checks)
        checks = by_id(run_in(w.ws, "preflight", "--deep"))
        self.assertEqual(checks["deep:e2e"]["status"], "ok", checks["deep:e2e"])
        self.assertIn("start", log.read_text())
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace(f"api = {toml_list([PY, 'tests/fake_stack.py', 'api'])}",
                                               'api = ["no-such-e2e-runner"]'))
        checks = by_id(run_in(w.ws, "preflight", "--deep"))
        self.assertEqual(checks["e2e-commands"]["status"], "fail")
        self.assertIn("no-such-e2e-runner", checks["e2e-commands"]["detail"])

    def test_setup_installs_the_suite_and_preflight_says_when_to_run_it_again(self):
        w = Workspace(self.tmp)
        (w.ws / "tests").mkdir()
        (w.ws / "tests" / "package.json").write_text('{"devDependencies": {}}\n')
        log = self.suite(w, fail="api", extra=f"setup = [{toml_list([PY, 'tests/fake_stack.py', 'setup'])}]\n")
        checks = by_id(run_in(w.ws, "preflight", "--deep"))
        self.assertEqual(checks["e2e-setup"]["status"], "warn")
        self.assertIn("never installed on this machine", checks["e2e-setup"]["detail"])
        self.assertEqual(checks["deep:e2e"]["status"], "skip")
        self.assertFalse(log.exists())

        self.building(w)
        w.change("src/app.py", "def run():\n    return 2\n")
        self.spec(w)
        self.cover(w, ("workspace", "tests/api/retry.spec.ts", "retries once"))
        problems = w.run("gate", "run", "PAY-1")["checks"]["e2e"]["problems"]
        self.assertIn("End-to-End Suite api failed (exit 1)", problems)
        self.assertIn("aren't installed on this machine: run factoryctl e2e setup", problems[-1])

        self.assertEqual(w.run("e2e", "setup")["state"], "ok")
        self.assertIn("setup http://localhost:8080", log.read_text())
        self.assertFalse(any("e2e-setup" in line for line in git(w.ws, "status", "--porcelain").splitlines()))
        self.assertEqual(by_id(run_in(w.ws, "preflight"))["e2e-setup"]["status"], "ok")
        self.assertEqual(w.run("gate", "run", "PAY-1")["checks"]["e2e"]["problems"], ["End-to-End Suite api failed (exit 1)"])

        (w.ws / "tests" / "package.json").write_text('{"devDependencies": {"left-pad": "1.3.0"}}\n')
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "a suite dependency")
        self.assertIn("changed since they were installed", by_id(run_in(w.ws, "preflight"))["e2e-setup"]["detail"])

        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace("BASE_URL = ", 'FAIL_SETUP = "1", BASE_URL = '))
        failed = w.run("e2e", "setup", ok=False)
        self.assertIn("End-to-End Suite setup failed", failed["message"])
        self.assertEqual(failed["state"], "stale")

    def test_setup_must_be_a_list_of_argv_arrays(self):
        w = Workspace(self.tmp)
        self.suite(w, extra='setup = ["npm", "ci"]\n')
        self.assertIn("e2e.setup must be a list of argv arrays", w.run("config", "check", ok=False)["error"])


BACKFILL_SOURCE = "---\nstory_key: PAY-9\nepic: PAY-E1\n---\n# Add API tests for retries\n"


def backfill_md(rows: str, covers: bool = True, iid: str = "PAY-9") -> str:
    """A backfill's intent.md: the Edge-Case Matrix describes behaviour as it is, and may cover earlier rows."""
    head = "| EC | Given | When | Then | Refines | Origin |" + (" Covers |" if covers else "")
    return (f"---\nid: {iid}\nparent:\ncomplexity:\n---\n\n## Goal\n\nTest the retry from outside.\n\n"
            "## Acceptance criteria\n\n- **AC-1** a retried payment succeeds\n\n## Edge-Case Matrix\n\n" + head + "\n"
            + "|---" * (7 if covers else 6) + "|\n" + rows + "\n## Out of scope\n\n- refunds\n")


class BackfillTests(TempCase):
    """Test Backfill (v2.13, ADR-0017): End-to-End Suite tests for behaviour the Apps already have."""
    suite = EndToEndSuiteTests.suite
    spec = EndToEndSuiteTests.spec
    deliver = TechnicalRecordTests.deliver
    publish = TechnicalRecordTests.publish
    page = TechnicalRecordTests.page

    ROW = "| EC-1 | a payment | it is retried | it succeeds | AC-1 | code pay-api/src/app.py:2 |"
    LEVELS = "# Solution\n\n## Test levels\n\n| EC | Level | Priority | Why |\n|---|---|---|---|\n{rows}\n## Boundaries\n\n- none\n"

    def start(self, w: Workspace, kind: str = "story", backfill: bool = True) -> None:
        source = w.ws / "stories" / "PAY-9.md"
        if not source.exists():
            source.write_text(BACKFILL_SOURCE.replace("---\n#", f"issue_type: {kind}\n---\n#"))
            git(w.ws, "add", "-A")
            git(w.ws, "commit", "--quiet", "-m", "PAY-9 story")
        w.run("intent", "new", "PAY-9", "--kind", kind, "--title", "API tests for retries", "--source", str(source),
              *(("--backfill", "--by", "dev") if backfill else ()))
        w.write("source.md", kind, "PAY-9")
        w.write("readiness.md", BUG_READY if kind == "bug" else READY, "PAY-9")

    def verified(self, w: Workspace, row: str, ok: bool = True) -> dict:
        w.write("intent.md", backfill_md(row + "\n"), "PAY-9")
        return w.run("intent", "advance", "PAY-9", "verified", ok=ok)

    def to_analysed(self, w: Workspace, row: str | None = None) -> None:
        self.verified(w, row or self.ROW + " |")
        w.run("intent", "set", "PAY-9", "--complexity", "simple")
        w.write("impact.md", w.impact(), "PAY-9")
        w.run("intent", "advance", "PAY-9", "analysed")

    def plan(self, w: Workspace, levels: str = "| EC-1 | API | P1 | the retry shows at the endpoint |\n",
             solution: str = "", **plan) -> None:
        w.write("solution.md", self.LEVELS.format(rows=levels) + solution, "PAY-9")
        body = {"repos": [], "workspace": {"paths": ["tests/api/**"]}, "apps": ["PAY"],
                "tasks": [task(1, repos=("workspace",), files=["tests/api/retry.spec.ts"])], **plan}
        w.write("plan.json", json.dumps({k: v for k, v in body.items() if v is not None}), "PAY-9")

    def check(self, w: Workspace) -> str:
        return w.run("plan", "check", "PAY-9", ok=False)["error"]

    def test_a_backfill_is_the_devs_decision_and_needs_the_suite(self):
        w = Workspace(self.tmp)
        source = w.ws / "stories" / "PAY-9.md"
        source.write_text(BACKFILL_SOURCE)
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "PAY-9 story")
        args = ("intent", "new", "PAY-9", "--kind", "story", "--title", "t", "--source", str(source), "--backfill")
        self.assertIn("the DEV's decision", w.run(*args, ok=False)["error"])
        self.assertIn("factory.toml has no [e2e]", w.run(*args, "--by", "dev", ok=False)["error"])
        self.assertFalse(w.run("status")["e2e"])
        self.suite(w)
        self.assertTrue(w.run("status")["e2e"])  # what /factory and design read (walkthrough)
        self.assertTrue(w.run("config", "check")["e2e"])
        state = w.run(*args, "--by", "dev")
        self.assertTrue(state["backfill"])
        self.assertEqual(state["history"][-1]["by"], "dev")
        self.assertIn("(Test Backfill)", w.run("status")["message"])

    def test_rows_read_from_the_code_cite_where(self):
        w = Workspace(self.tmp)
        self.suite(w)
        self.start(w)
        error = self.verified(w, "| EC-1 | a payment | it is retried | it succeeds | AC-1 | code | |", ok=False)["error"]
        self.assertIn("Origin 'code' must cite where it was read", error)
        error = self.verified(w, self.ROW + " PAY-1/EC-1 |", ok=False)["error"]
        self.assertIn("covers PAY-1/EC-1, but PAY-1 is not a published Intent", error)
        error = self.verified(w, self.ROW + " the first one |", ok=False)["error"]
        self.assertIn("must name earlier rows as <Intent>/EC-n", error)
        self.assertEqual(self.verified(w, self.ROW + " |")["state"], "verified")

    def test_code_rows_covers_and_apps_are_a_backfills_only(self):
        w = Workspace(self.tmp)
        self.suite(w)
        self.start(w, backfill=False)
        error = self.verified(w, self.ROW + " PAY-1/EC-1 |", ok=False)["error"]
        for part in ("Origin 'code' is for a Test Backfill", "the Covers column is for a Test Backfill"):
            self.assertIn(part, error)
        w.write("intent.md", intent_md("PAY-9"), "PAY-9")
        w.run("intent", "advance", "PAY-9", "verified")
        w.run("intent", "set", "PAY-9", "--complexity", "simple")
        w.write("impact.md", w.impact(), "PAY-9")
        w.run("intent", "advance", "PAY-9", "analysed")
        w.write("solution.md", "solution", "PAY-9")
        w.plan("PAY-9", apps=["PAY"])
        self.assertIn("'apps' is for a Test Backfill", self.check(w))

    def test_a_backfill_plan_tests_the_apps_and_changes_none(self):
        w = Workspace(self.tmp)
        self.suite(w)
        self.start(w)
        self.to_analysed(w)
        self.plan(w, repos=[{"name": "pay-api", "paths": ["src/**"]}], apps=None)
        error = self.check(w)
        for part in ("'repos' must be empty", "needs plan.json 'apps'"):
            self.assertIn(part, error)
        self.plan(w, apps=["NOPE"], tasks=[task(1, repos=("pay-api",))])
        error = self.check(w)
        for part in ("'apps' names 'NOPE', which is not an App", "change only the workspace's tests/"):
            self.assertIn(part, error)
        self.plan(w, levels="| EC-1 | Unit | P1 | in one function |\n")
        self.assertIn("needs at least one API or UI row", self.check(w))
        self.plan(w)
        self.assertIn("plan.json OK", w.run("plan", "check", "PAY-9")["message"])

    def test_a_backfill_is_gated_merged_through_the_workspace_and_published(self):
        w = Workspace(self.tmp)
        log = self.suite(w)
        self.start(w)
        self.to_analysed(w)
        self.plan(w)
        w.run("intent", "advance", "PAY-9", "solution-proposed")
        w.review("pass", "PAY-9")
        w.run("intent", "advance", "PAY-9", "solution-approved", "--by", "dev")
        self.assertIn("in the workspace only (a Test Backfill changes no App repo) → building",
                      w.run("branch", "create", "PAY-9")["message"])
        self.assertEqual(json.loads((w.trail("PAY-9") / "state.json").read_text())["state"], "building")
        self.spec(w)
        coverage = {"EC-1": [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_nope"},
                             {"repo": "workspace", "file": "tests/api/retry.spec.ts", "test": "retries once"}]}
        w.write("coverage.json", json.dumps(coverage), "PAY-9")
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "PAY-9: API test for the retry [DT-1]")
        branch = gitutil.current_branch(w.ws)
        git(w.ws, "switch", "--quiet", "main")
        (w.ws / "README.md").write_text("moved on\n")
        git(w.ws, "add", "README.md")
        git(w.ws, "commit", "--quiet", "-m", "main moves on")
        git(w.ws, "switch", "--quiet", branch)
        result = w.run("gate", "run", "PAY-9")
        problems = json.dumps(result)
        self.assertIn("'test_nope' is not in pay-api/tests/test_app.py on its Base Branch", problems)
        self.assertIn(f"workspace: {branch} is 1 commit", problems)
        self.assertFalse(result["passed"])
        git(w.ws, "merge", "--quiet", "--no-edit", "main")
        coverage["EC-1"][0]["test"] = "test_run"
        w.write("coverage.json", json.dumps(coverage), "PAY-9")
        depth = w.run("review", "depth", "PAY-9")
        self.assertEqual(depth["depth"], "quick")
        self.assertIn("changed suite lines in a Test Backfill", json.dumps(depth))
        result = w.run("gate", "run", "PAY-9")
        self.assertTrue(result["passed"], json.dumps(result))
        self.assertIn("api http://localhost:8080", log.read_text())

        w.write("review.md", "# Review Pack\n", "PAY-9")
        w.run("proof", "run", "PAY-9")
        w.run("proof", "none", "PAY-9", "AC-1", "--reason", "the stand-in suite records nothing")
        w.run("intent", "advance", "PAY-9", "in-review")
        w.run("verdict", "PAY-9", "accept")
        opened = w.run("pr", "open", "PAY-9")
        self.assertEqual(opened["prs"], {"workspace": f"local branch {branch} in the workspace (merge into main)"})
        self.assertEqual(w.run("pr", "status", "PAY-9")["prs"], {"workspace": "open"})
        w.merge()
        git(w.ws, "switch", "--quiet", branch)
        self.assertEqual(w.run("pr", "status", "PAY-9")["state"], "merged")

        w.write("delivery.md", "# Delivery Record PAY-9\n", "PAY-9")
        self.assertEqual(w.run("publish", "local", "PAY-9")["state"], "published")
        page = (w.ws / "published" / "PAY" / "7" / "PAY-9" / "PAY-9.md").read_text()
        self.assertIn(f"{branch} merged into main in the workspace", page)
        self.assertIn("- Test Backfill: adds End-to-End Suite tests", page)
        tests = (w.ws / "published" / "PAY" / "7" / "test-coverage.md").read_text()
        self.assertIn("(Test Backfill) | 1 | 1 | 0 | 0 |", tests)  # v2.19: one row per Intent
        self.assertNotIn("tests/api/retry.spec.ts", tests)
        self.assertIn("tests/api/retry.spec.ts", page)  # its own page has its matrix
        workspace_view = (w.ws / ".software-factory" / "sds" / "test-coverage.md").read_text()
        self.assertIn("tests/test_app.py", workspace_view)
        self.assertIn("tests/api/retry.spec.ts", workspace_view)
        w.run("pr", "workspace", "PAY-9")

    def test_covers_puts_the_backfills_tests_under_the_earlier_rows(self):
        w = Workspace(self.tmp)
        self.suite(w)
        self.deliver(w, "PAY-1")
        w.write("intent.md", intent_md())
        w.write("coverage.json", json.dumps({"EC-1": [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_run"}]}))
        git(w.ws, "add", "-A", ".software-factory/intents")
        git(w.ws, "commit", "--quiet", "-m", "PAY-1: coverage")
        self.publish(w, "PAY-1")
        ledger = w.ws / ".software-factory" / "sds" / "PAY.json"
        data = json.loads(ledger.read_text())
        self.assertIn("PAY-1", data["current"]["coverage"])
        data["current"].pop("coverage")  # as a ledger written before v2.13 has it
        ledger.write_text(json.dumps(data))
        git(w.ws, "commit", "--quiet", "-am", "an older ledger")
        report = w.run("coverage", "report", "--all")["message"]
        self.assertIn("test_run", report)
        self.assertIn("- 1 Intent, 1 Edge-Case Matrix row", report)

        self.start(w)
        error = self.verified(w, self.ROW + " PAY-1/EC-7 |", ok=False)["error"]
        self.assertIn("covers PAY-1/EC-7, which is not a row of PAY-1's Edge-Case Matrix", error)
        self.to_analysed(w, self.ROW + " PAY-1/EC-1 |")
        self.plan(w)
        self.assertIn("plan.json OK", w.run("plan", "check", "PAY-9")["message"])
        state_file = w.trail("PAY-9") / "state.json"
        state = json.loads(state_file.read_text())
        state.update(state="merged", workspace_pr={"pr": "feature/PAY-9 merged into main in the workspace",
                                                   "branch": "feature/PAY-9", "base": "main"})
        state_file.write_text(json.dumps(state))
        w.write("delivery.md", "# Delivery Record PAY-9\n", "PAY-9")
        w.write("coverage.json", json.dumps({"EC-1": [{"repo": "workspace", "file": "tests/api/retry.spec.ts",
                                                       "test": "retries once"},
                                                      {"repo": "pay-api", "file": "tests/test_app.py", "test": "test_run"}]}),
                "PAY-9")
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "PAY-9: delivered")
        self.publish(w, "PAY-9")
        tests = self.page(w, "7/test-coverage.md")
        self.assertIn("- 2 Intents, 2 Edge-Case Matrix rows", tests)
        self.assertIn("- 0 rows with unit tests only", tests)
        self.assertRegex(tests, r"\| \[PAY-1 [^|]*\]\([^)]*\) \| 1 \| 1 \| 0 \| 0 \|")  # counted with PAY-9's test
        workspace_view = (w.ws / ".software-factory" / "sds" / "test-coverage.md").read_text()
        self.assertIn("## PAY", workspace_view)
        self.assertIn("(from PAY-9)", workspace_view)
        self.assertNotIn("test_run (from PAY-9)", workspace_view)  # the unit test PAY-1's row already names
        self.assertIn("Covers", workspace_view)

    def test_an_ac_proven_only_by_existing_unit_tests_needs_no_task(self):
        # walkthrough: BUG-1's AC-2 was proven by pay-api's own unit test, and no task had anything to write for it
        w = Workspace(self.tmp)
        self.suite(w)
        self.start(w)
        two = backfill_md(self.ROW + " |\n| EC-2 | order 999999 | the reference is built | six digits | AC-2 | source | |\n")
        w.write("intent.md", two.replace("succeeds\n", "succeeds\n- **AC-2** the largest order keeps six digits\n"), "PAY-9")
        w.run("intent", "advance", "PAY-9", "verified")
        w.run("intent", "set", "PAY-9", "--complexity", "simple")
        w.write("impact.md", w.impact(), "PAY-9")
        w.run("intent", "advance", "PAY-9", "analysed")
        self.plan(w, levels="| EC-1 | API | P1 | the endpoint |\n| EC-2 | Unit | P2 | pay-api tests/test_app.py test_run |\n")
        self.assertIn("plan.json OK", w.run("plan", "check", "PAY-9")["message"])
        self.plan(w, levels="| EC-1 | API | P1 | the endpoint |\n| EC-2 | API | P2 | the endpoint |\n")
        self.assertIn("AC-2 is not served by any Development Task", self.check(w))

    def test_a_command_that_leaves_a_process_running_does_not_hold_the_gate(self):
        # walkthrough: an [e2e] start that launches the Apps in the background kept the output pipe open
        child = "import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); print('started')"
        started = time.monotonic()
        result = gates._run_command(self.tmp, [sys.executable, "-c", child], timeout=20)
        self.assertLess(time.monotonic() - started, 10)
        self.assertTrue(result["passed"])
        self.assertIn("started", result["output"])

    def test_a_bugs_backfill_names_its_earlier_fix(self):
        w = Workspace(self.tmp)
        self.suite(w)
        self.start(w, kind="bug")
        self.to_analysed(w, "| EC-1 | a payment | it is retried | it succeeds | AC-1 | source | |")
        self.plan(w, tasks=[task(1, repos=("workspace",), files=["tests/api/retry.spec.ts"], reproduces=["EC-1"])])
        error = w.run("intent", "advance", "PAY-9", "solution-proposed", ok=False)["error"]
        for part in ("needs '## Earlier fix' in solution.md", "has reproduces, but a Test Backfill's Bug is already fixed"):
            self.assertIn(part, error)
        self.plan(w, solution="\n## Earlier fix\n\nPAY-3 retried the charge once.\n")
        self.assertEqual(w.run("intent", "advance", "PAY-9", "solution-proposed")["state"], "solution-proposed")


def superseding_md(iid: str = "PAY-2", origin: str = "source", supersedes: str = "PAY-1/EC-1") -> str:
    """An intent.md whose one row replaces an earlier published Intent's row (v2.14)."""
    rows = f"| EC-1 | a payment | it is retried | it fails twice first | AC-1 | {origin} | {supersedes} |\n"
    return intent_md(iid, rows=rows).replace("| Origin |\n|---|---|---|---|---|---|",
                                             "| Origin | Supersedes |\n|---|---|---|---|---|---|---|")


class SupersedeTests(TempCase):
    """Superseded rows (v2.14, ADR-0018): a later Intent replaces the outcome of an earlier published Intent's row."""
    suite = EndToEndSuiteTests.suite
    building = EndToEndSuiteTests.building
    levels = EndToEndSuiteTests.levels
    suite_task = EndToEndSuiteTests.suite_task
    deliver = TechnicalRecordTests.deliver
    publish = TechnicalRecordTests.publish
    page = TechnicalRecordTests.page

    def published_pay1(self, w: Workspace) -> None:
        self.deliver(w, "PAY-1")
        w.write("intent.md", intent_md())
        w.write("coverage.json", json.dumps({"EC-1": [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_run"}]}))
        git(w.ws, "add", "-A", ".software-factory/intents")
        git(w.ws, "commit", "--quiet", "-m", "PAY-1: coverage")
        self.publish(w, "PAY-1")

    def start(self, w: Workspace, iid: str = "PAY-2", text: str | None = None, ok: bool = True) -> dict:
        w.run("intent", "new", iid, "--kind", "story", "--title", f"Change {iid}", "--source", str(w.source))
        w.write("source.md", "story", iid)
        w.write("readiness.md", READY, iid)
        w.write("intent.md", text or superseding_md(iid), iid)
        return w.run("intent", "advance", iid, "verified", ok=ok)

    def test_a_row_supersedes_only_a_current_row_of_a_published_intent(self):
        w = Workspace(self.tmp)
        self.published_pay1(w)
        error = self.start(w, text=superseding_md(supersedes="PAY-1/EC-7"), ok=False)["error"]
        self.assertIn("supersedes PAY-1/EC-7, which is not a row of PAY-1's Edge-Case Matrix", error)
        for supersedes, part in (("PAY-5/EC-1", "PAY-5 is not a published Intent: publish it first"),
                                 ("PAY-2/EC-1", "a row of this Intent"),
                                 ("the old one", "must name earlier rows as <Intent>/EC-n")):
            w.write("intent.md", superseding_md(supersedes=supersedes), "PAY-2")
            self.assertIn(part, w.run("intent", "advance", "PAY-2", "verified", ok=False)["error"])
        w.write("intent.md", superseding_md(origin="design"), "PAY-2")
        self.assertIn("only a row whose outcome the Source Issue or an answer gave",
                      w.run("intent", "advance", "PAY-2", "verified", ok=False)["error"])
        w.write("intent.md", superseding_md(origin="answer 2"), "PAY-2")
        self.assertEqual(w.run("intent", "advance", "PAY-2", "verified")["state"], "verified")
        from factoryctl import supersede
        from factoryctl.trail import Trail
        t = Trail(cfgmod.load(w.ws), "PAY-2")
        self.assertIn("a Bug fixes the code to its rows", supersede.matrix_problems(t, {**t.load(), "kind": "bug"})[0])
        backfill = supersede.matrix_problems(t, {**t.load(), "backfill": True})
        self.assertEqual(backfill, [])  # the DEV's answer may, naming the change
        w.write("intent.md", superseding_md(), "PAY-2")
        self.assertIn("only the DEV's answer", supersede.matrix_problems(t, {**t.load(), "backfill": True})[0])

    def test_an_earlier_intents_test_goes_only_with_the_row_it_proves(self):
        w = Workspace(self.tmp)
        self.published_pay1(w)
        self.start(w)
        w.to_approved("PAY-2")
        w.run("branch", "create", "PAY-2")
        w.change("tests/test_app.py", "def test_fails_twice_first():\n    assert True\n")
        w.change("tests/test_other.py", "def test_other():\n    assert True\n")
        w.write("coverage.json", json.dumps({"EC-1": [{"repo": "pay-api", "file": "tests/test_app.py",
                                                       "test": "test_fails_twice_first"}]}), "PAY-2")
        w.plan("PAY-2", tasks=[task(1, status="done")])
        report = w.run("coverage", "report", "PAY-2")
        self.assertEqual(report["earlier_tests"], [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_run",
                                                    "status": "gone", "rows": [{"row": "PAY-1/EC-1", "superseded": True}]}])
        self.assertIn("Supersedes", report["message"])
        self.assertIn("pay-api/tests/test_app.py test_run (gone): PAY-1/EC-1 superseded", report["message"])
        self.assertTrue(w.run("gate", "run", "PAY-2")["checks"]["coverage"]["passed"])
        from factoryctl import supersede
        from factoryctl.trail import Trail
        w.write("intent.md", intent_md("PAY-2"), "PAY-2")  # as if it named no row: the test of PAY-1/EC-1 is gone
        problems = supersede.earlier_test_problems(Trail(cfgmod.load(w.ws), "PAY-2"), {"pay-api": ["tests/test_app.py"]})
        self.assertEqual(len(problems), 1)
        self.assertIn("no longer has 'test_run', the test of PAY-1/EC-1", problems[0])

    def test_only_earlier_tests_whose_lines_changed_are_listed(self):
        # agent walkthrough (PAY-5): every PAY-1 test in a changed file was listed as changed
        w = Workspace(self.tmp)
        w.change("tests/test_app.py", "def test_run():\n    assert True\n\n\ndef test_keep():\n    assert 1\n")
        git(w.ws / "pay-api", "push", "--quiet", "origin", "main")
        self.deliver(w, "PAY-1")
        w.write("intent.md", intent_md(acs=("AC-1", "AC-2")))
        w.write("coverage.json", json.dumps({"EC-1": [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_run"}],
                                             "EC-2": [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_keep"}]}))
        git(w.ws, "add", "-A", ".software-factory/intents")
        git(w.ws, "commit", "--quiet", "-m", "PAY-1: coverage")
        self.publish(w, "PAY-1")
        self.start(w)
        w.to_approved("PAY-2")
        w.run("branch", "create", "PAY-2")
        w.change("tests/test_app.py", "def test_run():\n    assert 2\n\n\ndef test_keep():\n    assert 1\n\n\n"
                                      "def test_new():\n    assert True\n")
        w.write("coverage.json", json.dumps({"EC-1": [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_new"}]}),
                "PAY-2")
        earlier = w.run("coverage", "report", "PAY-2")["earlier_tests"]
        self.assertEqual([(e["test"], e["status"]) for e in earlier], [("test_run", "changed")])

    def test_the_tests_page_shows_the_row_that_replaced_it(self):
        w = Workspace(self.tmp)
        self.published_pay1(w)
        self.start(w)
        state_file = w.trail("PAY-2") / "state.json"
        state = json.loads(state_file.read_text())
        sha = git(w.ws / "pay-api", "rev-parse", "HEAD").strip()
        state.update(state="merged", repos={"pay-api": {"branch": "feature/PAY-2", "base_branch": "main", "base_sha": sha,
                                                        "pr": "feature/PAY-2 merged into main"}})
        state_file.write_text(json.dumps(state))
        w.write("delivery.md", "# Delivery Record PAY-2\n", "PAY-2")
        w.write("solution.md", "solution", "PAY-2")
        w.write("coverage.json", json.dumps({"EC-1": [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_run"}]}),
                "PAY-2")
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "PAY-2: delivered")
        self.publish(w, "PAY-2")
        tests = self.page(w, "7/test-coverage.md")
        self.assertIn("- 2 Intents, 1 Edge-Case Matrix row", tests)
        self.assertIn("- 1 row superseded by a later Intent, not counted above", tests)
        self.assertIn("| No test | Superseded |", tests)
        self.assertRegex(tests, r"\| \[PAY-1 [^|]*\]\([^)]*\) \| 0 \| 0 \| 0 \| 0 \| 1 \|")
        workspace_view = (w.ws / ".software-factory" / "sds" / "test-coverage.md").read_text()
        self.assertIn("**Superseded by PAY-2/EC-1**", workspace_view)
        self.assertIn("| PAY-1/EC-1 |", workspace_view)  # PAY-2's Supersedes column
        error = self.start(w, "PAY-3", superseding_md("PAY-3"), ok=False)["error"]
        self.assertIn("supersedes PAY-1/EC-1, which PAY-2/EC-1 already superseded: name PAY-2/EC-1", error)
        w.write("intent.md", superseding_md("PAY-3", supersedes="PAY-2/EC-1"), "PAY-3")
        self.assertEqual(w.run("intent", "advance", "PAY-3", "verified")["state"], "verified")
        from factoryctl import backfill, supersede
        from factoryctl.trail import Trail
        cfg = cfgmod.load(w.ws)
        self.assertIn("PAY-1/EC-1, which PAY-2/EC-1 superseded: cover PAY-2/EC-1 instead",
                      supersede.covered_problem(cfg, "EC-1", "PAY-1", "EC-1"))
        pay1 = Trail(cfg, "PAY-1")
        pay1.file("intent.md").write_text(intent_md().replace("AC-1 holds |", "it is refunded |"))
        problems = supersede.reopen_problems(pay1, {**pay1.load(), "reopens": [{"n": 1}]})
        self.assertIn("EC-1 was superseded by PAY-2/EC-1: keep it as it was delivered", problems[0])
        self.assertEqual(backfill.covers(pay1), {})

    def test_a_published_intent_waits_on_its_workspace_pull_request(self):
        # agent walkthrough: status said "nothing (done)" while the second merge was still to come
        w = Workspace(self.tmp)
        self.deliver(w, "PAY-1")
        w.run("intent", "checkout", "PAY-1")
        w.run("publish", "local", "PAY-1")
        status = w.run("status", "PAY-1")["message"]
        self.assertIn("waiting on: the workspace pull request to merge (feature/PAY-1", status)
        self.assertIn(" into main)", status)
        w.run("pr", "workspace", "PAY-1")  # walkthrough (PAY-5): it records nothing, so status must not ask for it again
        self.assertIn("the workspace pull request to merge", w.run("status", "PAY-1")["message"])
        w.merge()
        self.assertIn("nothing (done)", w.run("status", "PAY-1")["message"])

    def test_a_review_counts_a_change_to_intent_md(self):
        # agent walkthrough: a failed round fixed only in intent.md (a Covers) could not be reviewed again
        w = Workspace(self.tmp)
        w.to_verified()
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", w.impact())
        w.run("intent", "advance", "PAY-1", "analysed")
        w.write("solution.md", "solution")
        w.plan()
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.review("fail")
        self.assertIn("are unchanged", w.review("fail", ok=False)["error"])
        w.write("intent.md", intent_md().replace("- refunds", "- refunds\n- chargebacks"))
        w.review("pass")
        state_file = w.trail("PAY-1") / "state.json"
        state = json.loads(state_file.read_text())
        from factoryctl.trail import Trail
        state["reviewed_digest"] = Trail(cfgmod.load(w.ws), "PAY-1").solution_digest(with_intent=False)
        state_file.write_text(json.dumps(state))  # a review recorded before v2.14
        self.assertEqual(w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")["state"],
                         "solution-approved")

    def test_e2e_run_runs_the_suite_and_records_nothing(self):
        w = Workspace(self.tmp)
        log = self.suite(w)
        self.building(w)
        result = w.run("e2e", "run", "PAY-1")
        self.assertTrue(result["passed"])
        self.assertIn("nothing recorded", result["message"])
        self.assertEqual([line.split()[0] for line in log.read_text().splitlines()], ["start", "api", "ui", "stop"])
        self.assertEqual(json.loads((w.trail() / "state.json").read_text())["gate_runs"], 0)
        self.assertFalse((w.trail() / "gates").exists())
        self.assertIn("needs the Intent", w.run("e2e", "run", ok=False)["error"])


class EpicTests(TempCase):
    """v2.18, ADR-0021: every Source Issue belongs to an Epic, recorded in state.json, and its trail is in the Epic's
    folder, a Child Intent beside its parent; Housekeeping moves trails from before v2.18 there."""

    INTENTS = ".software-factory/intents"

    def jira(self, w: Workspace, iid: str, *epic: str, ok: bool = True) -> dict:
        return w.run("intent", "new", iid, "--issue-type", "Story", "--title", "T", *epic, ok=ok)

    def legacy(self, w: Workspace, iid: str = "PAY-1", jira: bool = False) -> None:
        """Make PAY-1's committed trail look like one from before v2.18: at the top of intents/, no epic."""
        here = w.trail(iid)
        git(w.ws, "mv", str(here), str(w.ws / self.INTENTS / iid))
        path = w.ws / self.INTENTS / iid / "state.json"
        state = json.loads(path.read_text())
        state.pop("epic", None)
        if jira:
            state.update(source_type="jira", source=iid)
        path.write_text(json.dumps(state, indent=2))
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "a trail from before v2.18")

    def test_a_jira_intake_needs_its_parent_epic_and_writes_nothing_without_it(self):
        w = Workspace(self.tmp)
        error = self.jira(w, "OPS-1", ok=False)["error"]
        self.assertIn("Every Source Issue belongs to an Epic", error)
        self.assertIn("give --epic", error)
        error = self.jira(w, "OPS-1", "--epic", "OPS-100", "--epic-type", "Initiative", ok=False)["error"]
        self.assertIn("OPS-1's parent OPS-100 is a 'Initiative', not an Epic", error)
        self.assertIn("not an Epic", self.jira(w, "OPS-1", "--epic", "OPS-100", ok=False)["error"])
        for bad in ("../etc", "_archive", "OPS-100.1", "OPS 100"):
            error = self.jira(w, "OPS-1", "--epic", bad, "--epic-type", "Epic", ok=False)["error"]
            self.assertIn("is not a valid Epic key", error)
        self.assertIn("can't be its own Epic",
                      self.jira(w, "OPS-1", "--epic", "OPS-1", "--epic-type", "epic", ok=False)["error"])
        self.assertFalse((w.ws / self.INTENTS).exists() and any((w.ws / self.INTENTS).rglob("state.json")))
        self.assertEqual(git(w.ws, "branch", "--list", "feature/*").strip(), "")  # no Intent Branch either
        state = self.jira(w, "OPS-1", "--epic", "OPS-100", "--epic-type", "Epic", "--epic-title", "Mock Integration")
        self.assertEqual(state["epic"], {"key": "OPS-100", "title": "Mock Integration"})
        self.assertEqual(state["trail"], f"{self.INTENTS}/OPS-100/OPS-1")
        self.assertTrue((w.ws / self.INTENTS / "OPS-100" / "OPS-1" / "state.json").exists())
        self.assertIn("in Epic OPS-100, trail .software-factory/intents/OPS-100/OPS-1", state["message"])

    def test_a_markdown_intake_takes_its_epic_front_matter(self):
        w = Workspace(self.tmp)
        story = w.ws / "stories" / "PAY-2.md"
        story.write_text("---\nstory_key: PAY-2\n---\n# No Epic\n")
        args = ("intent", "new", "PAY-2", "--kind", "story", "--title", "T", "--source", str(story))
        self.assertIn("has no epic front matter", w.run(*args, ok=False)["error"])
        story.write_text("---\nstory_key: PAY-2\nepic: PAY-E2\nepic_title: Refunds\n---\n# Refunds\n")
        self.assertIn("doesn't match", w.run(*args, "--epic", "PAY-E9", ok=False)["error"])
        self.assertIn("--epic-type is for a Jira", w.run(*args, "--epic-type", "Epic", ok=False)["error"])
        state = w.run(*args)
        self.assertEqual(state["epic"], {"key": "PAY-E2", "title": "Refunds"})
        self.assertEqual(state["trail"], f"{self.INTENTS}/PAY-E2/PAY-2")

    def test_a_child_intent_sits_beside_its_parent_and_takes_its_epic(self):
        w = Workspace(self.tmp)
        w.to_split()
        w.breakdown([("PAY-1.1", "AC-1, AC-2", ""), ("PAY-1.2", "AC-3", "PAY-1.1")])
        w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved")
        for child in ("PAY-1.1", "PAY-1.2"):
            folder = w.ws / self.INTENTS / EPIC / child
            self.assertTrue((folder / "state.json").exists())
            self.assertNotIn("epic", json.loads((folder / "state.json").read_text()))  # its parent's, never its own
            status = w.run("status", child)
            self.assertEqual((status["epic"]["key"], status["epic_recorded"]), (EPIC, True))
        self.assertFalse((w.trail("PAY-1") / "PAY-1.1").exists())  # never inside the parent's folder
        error = w.run("intent", "epic", "PAY-1.1", "PAY-E2", "--epic-type", "Epic", ok=False)["error"]
        self.assertIn("is a Child Intent and takes its parent's Epic: run this for PAY-1", error)
        lines = w.run("status")["message"].splitlines()
        self.assertEqual(lines[0], f"{EPIC}  {EPIC}")  # a markdown Epic without epic_title is named by its key
        self.assertTrue(lines[1].startswith("  PAY-1 "))
        self.assertTrue(lines[2].startswith("    PAY-1.1 "))
        self.assertTrue(lines[3].startswith("    PAY-1.2 "))

    def test_status_groups_by_epic_with_no_epic_last(self):
        w = Workspace(self.tmp)
        self.jira(w, "OPS-30", "--epic", "OPS-9", "--epic-type", "Epic", "--epic-title", "Second")
        git(w.ws, "switch", "--quiet", "main")
        self.jira(w, "OPS-31", "--epic", "OPS-10", "--epic-type", "Epic", "--epic-title", "Third")
        git(w.ws, "switch", "--quiet", "main")
        for iid in ("OPS-30", "OPS-31"):
            git(w.ws, "merge", "--quiet", "--no-ff", "-m", "merge", f"feature/{iid}-t")
        w.to_verified()  # PAY-1, PAY-E1
        git(w.ws, "switch", "--quiet", "main")
        git(w.ws, "merge", "--quiet", "--no-ff", "-m", "merge", "feature/PAY-1-retry-payment")
        self.legacy(w)
        message = w.run("status")["message"]
        heads = [ln for ln in message.splitlines() if not ln.startswith(" ")][:3]
        self.assertEqual(heads, ["OPS-9  Second", "OPS-10  Third", "No Epic"])  # by key, as numbers sort
        items = {s["id"]: s for s in w.run("status")["intents"]}
        self.assertEqual((items["PAY-1"]["epic"], items["PAY-1"]["epic_recorded"]), (None, False))
        self.assertEqual(w.run("status", "PAY-1")["trail"], f"{self.INTENTS}/PAY-1")  # still found where it is

    def test_brief_status_leaves_out_what_is_done(self):
        w = HousekeepingTests.published(self, keep=5)
        full, brief = w.run("status"), w.run("status", "--brief")
        done = [s["id"] for s in full["intents"] if s["state"] == "published" and s["waiting_on"].startswith("nothing")]
        self.assertEqual((brief["published"], len(brief["intents"])), (len(done), len(full["intents"]) - len(done)))
        for key in ("language", "factory_version", "e2e", "branch", "trail_unpushed"):
            self.assertEqual(brief[key], full[key])
        self.assertIn("leave out the ID", w.run("status", "PAY-1", "--brief", ok=False)["error"])

    def test_publish_records_a_new_epic_and_housekeeping_moves_the_group(self):
        w = HousekeepingTests.published(self, keep=5)
        git(w.ws, "switch", "--quiet", "feature/PAY-1-retry-payment")
        self.assertIn("as recorded", w.run("intent", "epic", "PAY-1", EPIC, "--epic-type", "Epic")["message"])
        state = w.run("intent", "epic", "PAY-1", EPIC, "--epic-type", "Epic", "--epic-title", "Payments v2")
        self.assertEqual((state["epic"]["title"], state["changed"]), ("Payments v2", False))
        self.assertNotIn("epic_changes", state)  # a new title isn't a change of Epic
        error = w.run("intent", "epic", "PAY-1", "PAY-E7", "--epic-type", "Story", ok=False)["error"]
        self.assertIn("as Story, not an Epic: PAY-1 keeps its Epic PAY-E1", error)
        error = w.run("intent", "epic", "PAY-1", ok=False)["error"]  # Jira shows no parent: no key to give
        self.assertIn("Jira shows no parent for PAY-1: PAY-1 keeps its Epic PAY-E1", error)
        state = w.run("intent", "epic", "PAY-1", "PAY-E7", "--epic-type", "Epic", "--epic-title", "Cards")
        self.assertEqual(state["epic_changes"][-1]["from"], EPIC)
        self.assertEqual(state["epic_changes"][-1]["to"], "PAY-E7")
        self.assertIn("Housekeeping moves its group into intents/PAY-E7/", state["message"])
        self.assertEqual(git(w.ws, "log", "-1", "--format=%s").strip(), "PAY-1: Epic PAY-E1 → PAY-E7")
        self.assertTrue((w.ws / self.INTENTS / EPIC / "PAY-1" / "state.json").exists())  # not moved here
        w.merge()
        result = w.run("housekeeping", "--apply")
        moves = result["archive"]["moves"]
        self.assertEqual([(m["from"], m["to"]) for m in moves],
                         [(f"{self.INTENTS}/{EPIC}/PAY-1", f"{self.INTENTS}/PAY-E7/PAY-1")])
        self.assertIn(f"moved {EPIC}/PAY-1 → PAY-E7/PAY-1", result["message"])
        git(w.ws, "merge", "--quiet", result["archived"]["branch"])
        self.assertEqual(w.run("status", "PAY-1")["trail"], f"{self.INTENTS}/PAY-E7/PAY-1")

    def test_housekeeping_migrates_a_trail_from_its_front_matter(self):
        w = HousekeepingTests.published(self, keep=5)
        self.legacy(w)
        dry = w.run("housekeeping")
        self.assertEqual([(r["group"], r["epic"]["key"], r["from"]) for r in dry["archive"]["epics"]],
                         [("PAY-1", EPIC, "front matter")])
        title = dry["archive"]["epics"][0]["epic"]["title"]
        self.assertIn(f"record PAY-1's Epic: {EPIC} \"{title}\" (its epic front matter)", dry["message"])
        self.assertIn(f"move PAY-1 → {EPIC}/PAY-1", dry["message"])
        result = w.run("housekeeping", "--apply")
        branch = result["archived"]["branch"]
        changed = git(w.ws, "diff", "--name-status", "-M", "main", branch)
        self.assertIn(f"{self.INTENTS}/PAY-1/state.json\t{self.INTENTS}/{EPIC}/PAY-1/state.json", changed)
        body = git(w.ws, "log", "-1", "--format=%b", branch)
        self.assertIn(f"Moved into their Epic's folder (v2.18): PAY-1", body)
        self.assertIn(f"Epics recorded: PAY-1 → {EPIC}", body)
        git(w.ws, "merge", "--quiet", branch)
        state = w.run("status", "PAY-1")
        self.assertEqual((state["epic"]["key"], state["trail"]), (EPIC, f"{self.INTENTS}/{EPIC}/PAY-1"))
        self.assertIn("recorded by Housekeeping", state["epic_changes"][-1]["note"])

    def test_housekeeping_needs_a_jira_trails_epic_given_and_checks_it(self):
        w = HousekeepingTests.published(self, keep=5)
        self.legacy(w, jira=True)
        dry = w.run("housekeeping")
        self.assertEqual([g["group"] for g in dry["archive"]["needs_epic"]], ["PAY-1"])
        self.assertEqual(dry["archive"]["moves"], [])  # it stays where it is until its Epic is recorded
        self.assertIn("waiting for its Epic: PAY-1. Read the parent Epic of PAY-1 in Jira", dry["message"])
        error = w.run("housekeeping", "--epic", "PAY-1", "OPS-9", "Story", "x", ok=False)["error"]
        self.assertIn("as 'Story', not an Epic", error)
        error = w.run("housekeeping", "--epic", "PAY-1.1", "OPS-9", "Epic", "x", ok=False)["error"]
        self.assertIn("no such Intent", error)
        result = w.run("housekeeping", "--epic", "PAY-1", "OPS-9", "Epic", "Mock Integration", "--apply")
        git(w.ws, "merge", "--quiet", result["archived"]["branch"])
        state = w.run("status", "PAY-1")
        self.assertEqual(state["epic"], {"key": "OPS-9", "title": "Mock Integration"})
        self.assertEqual(state["trail"], f"{self.INTENTS}/OPS-9/PAY-1")
        error = w.run("housekeeping", "--epic", "PAY-1", "OPS-10", "Epic", "x", ok=False)["error"]
        self.assertIn("is recorded already. A change of Epic is recorded at Publish", error)

    def test_no_epic_is_only_an_escape_for_old_trails_and_is_listed_every_run(self):
        w = HousekeepingTests.published(self, keep=5)
        self.legacy(w, jira=True)
        result = w.run("housekeeping", "--no-epic", "PAY-1", "--apply")
        git(w.ws, "merge", "--quiet", result["archived"]["branch"])
        state = w.run("status", "PAY-1")
        self.assertEqual((state["epic"], state["epic_recorded"], state["trail"]),
                         (None, True, f"{self.INTENTS}/_no-epic/PAY-1"))
        again = w.run("housekeeping")
        self.assertEqual(again["archive"]["no_epic"], ["PAY-1"])
        self.assertIn("! PAY-1 has no Epic (intents/_no-epic/)", again["message"])
        self.assertIn("recorded with no Epic already", w.run("housekeeping", "--no-epic", "PAY-1", ok=False)["error"])
        result = w.run("housekeeping", "--epic", "PAY-1", "OPS-9", "Epic", "Found", "--apply")  # Jira has one now
        git(w.ws, "merge", "--quiet", result["archived"]["branch"])
        self.assertEqual(w.run("status", "PAY-1")["trail"], f"{self.INTENTS}/OPS-9/PAY-1")

    def test_a_group_under_way_never_moves(self):
        w = Workspace(self.tmp)
        w.to_verified()
        w.merge()
        self.legacy(w, jira=True)
        dry = w.run("housekeeping")
        self.assertEqual((dry["archive"]["moves"], dry["archive"]["needs_epic"]), ([], []))
        error = w.run("housekeeping", "--epic", "PAY-1", "OPS-9", "Epic", "x", ok=False)["error"]
        self.assertIn("not every Intent of its group is published", error)

    def test_archive_and_reopen_keep_the_epic_folder(self):
        w = HousekeepingTests.published(self)
        self.assertIn(f"into _archive/{EPIC}/", w.run("housekeeping")["message"])  # where it goes, in the plan
        git(w.ws, "merge", "--quiet", w.run("housekeeping", "--apply")["archived"]["branch"])
        self.assertTrue((w.ws / self.INTENTS / "_archive" / EPIC / "PAY-1" / "state.json").exists())
        self.assertIn("Intent PAY-9 not found (no state.json for it under", w.run("status", "PAY-9", ok=False)["error"])
        w.run("intent", "reopen", "PAY-1", *REOPEN)
        self.assertEqual(w.run("status", "PAY-1")["trail"], f"{self.INTENTS}/{EPIC}/PAY-1")

    def test_attachments_follow_a_trail_into_its_epic_folder(self):
        w = HousekeepingTests.published(self, keep=5)
        self.legacy(w)
        (w.ws / self.INTENTS / "PAY-1" / "attachments").mkdir()
        (w.ws / self.INTENTS / "PAY-1" / "attachments" / "brs.xlsx").write_bytes(b"xlsx")
        dry = w.run("housekeeping")  # the plan the DEV says yes to names them, though they move after the merge
        self.assertEqual([m["to"] for m in dry["attachments_later"]], [f"{self.INTENTS}/{EPIC}/PAY-1/attachments"])
        self.assertIn("then, once merged: move attachments", dry["message"])
        git(w.ws, "merge", "--quiet", w.run("housekeeping", "--apply")["archived"]["branch"])
        result = w.run("housekeeping", "--apply")
        self.assertEqual([m["to"] for m in result["attachments"]], [f"{self.INTENTS}/{EPIC}/PAY-1/attachments"])
        self.assertTrue((w.ws / self.INTENTS / EPIC / "PAY-1" / "attachments" / "brs.xlsx").exists())

    def test_attachments_a_team_committed_move_with_their_trail_in_git(self):
        w = HousekeepingTests.published(self, keep=5)
        self.legacy(w)
        (w.ws / self.INTENTS / "PAY-1" / "attachments").mkdir()
        (w.ws / self.INTENTS / "PAY-1" / "attachments" / "brs.md").write_text("brs\n")
        git(w.ws, "add", "-f", f"{self.INTENTS}/PAY-1/attachments")
        git(w.ws, "commit", "--quiet", "-m", "attachments committed before ADR-0011")
        dry = w.run("housekeeping")
        self.assertEqual(dry["attachments_later"], [])  # git mv moves them: nothing is left to move by hand
        self.assertNotIn("once merged: move attachments", dry["message"])
        branch = w.run("housekeeping", "--apply")["archived"]["branch"]
        self.assertIn(f"{self.INTENTS}/{EPIC}/PAY-1/attachments/brs.md",
                      git(w.ws, "ls-tree", "-r", "--name-only", branch))

    def test_a_trail_commit_leaves_attachments_out_before_init_adds_the_gitignore_lines(self):
        w = Workspace(self.tmp)
        ignore = w.ws / ".gitignore"
        if ignore.exists():  # a workspace from before v2.18 that hasn't run /factory init since
            ignore.write_text("".join(ln + "\n" for ln in ignore.read_text().splitlines() if "/*/*/attachments" not in ln))
            git(w.ws, "commit", "--quiet", "-am", "the .gitignore from before v2.18")
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", "--source", str(w.source))
        w.write("attachments/brs.xlsx", "xlsx")
        w.write("source.md", "story")
        w.write("intent.md", intent_md("PAY-1"))
        w.write("readiness.md", READY)
        w.run("intent", "advance", "PAY-1", "verified")
        tree = git(w.ws, "ls-tree", "-r", "--name-only", "HEAD")
        self.assertIn(f"{self.INTENTS}/{EPIC}/PAY-1/source.md", tree)
        self.assertNotIn("attachments", tree)

    def test_status_of_an_intent_under_way_elsewhere_names_its_branch(self):
        w = Workspace(self.tmp)
        w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", "--source", str(w.source))
        git(w.ws, "switch", "--quiet", "main")
        error = w.run("status", "PAY-1", ok=False)["error"]
        self.assertIn("PAY-1 is in progress on its Intent Branch feature/PAY-1-retry-payment", error)
        self.assertIn("factoryctl intent checkout PAY-1", error)
        self.assertIn("Intent PAY-9 not found", w.run("status", "PAY-9", ok=False)["error"])

    def test_the_gitignore_keeps_attachments_out_in_every_layout(self):
        w = Workspace(self.tmp)
        text = (w.ws / ".gitignore").read_text()
        for line in (".software-factory/intents/*/attachments/", ".software-factory/intents/_archive/*/attachments/",
                     ".software-factory/intents/*/*/attachments/",
                     ".software-factory/intents/_archive/*/*/attachments/"):
            self.assertIn(line, text)
        for path in (f"{EPIC}/PAY-1", f"_archive/{EPIC}/PAY-1", "_no-epic/PAY-1"):
            ignored = subprocess.run(["git", "-C", str(w.ws), "check-ignore", "-q",
                                      f"{self.INTENTS}/{path}/attachments/x"])
            self.assertEqual(ignored.returncode, 0, path)

    def test_paths_find_trails_in_every_layout_and_never_inside_one(self):
        from factoryctl import paths
        names = [f"{self.INTENTS}/{p}/state.json" for p in (
            "OLD-1", "OPS-9/OPS-1", "OPS-9/OPS-1.1", "_no-epic/X-1", "_archive/OLD-2", "_archive/OPS-9/OPS-2",
            "OLD-1/design/state.json".removesuffix("/state.json"), "OPS-9/OPS-1/design")]
        found = paths.trails_in_tree(names)
        self.assertEqual(found, {
            "OLD-1": f"{self.INTENTS}/OLD-1", "OPS-1": f"{self.INTENTS}/OPS-9/OPS-1",
            "OPS-1.1": f"{self.INTENTS}/OPS-9/OPS-1.1", "X-1": f"{self.INTENTS}/_no-epic/X-1",
            "OLD-2": f"{self.INTENTS}/_archive/OLD-2", "OPS-2": f"{self.INTENTS}/_archive/OPS-9/OPS-2"})


CONFLUENCE = ('[sources]\natlassian_site = "example.atlassian.net"\n\n[publish]\ntarget = "confluence"\n'
              'mermaid_extension = "app-1/env-1/static/mermaid-diagram"')


class ChildSdsTests(TempCase):
    """v2.19, ADR-0022: a Child Intent's Confluence pages wait for its last sibling, and 4.2 indexes decisions."""

    def workspace(self, extra: str = "", second_app: bool = False) -> Workspace:
        w = Workspace(self.tmp, knowledge=CONFLUENCE + extra)
        cfg = w.ws / ".software-factory" / "factory.toml"
        text = cfg.read_text().replace('prefix = "pay-"', 'prefix = "pay-"\nconfluence_root = "100"\nconfluence_space = "PAY"')
        if second_app:  # pay-deploy is App OPS, in its own space
            text = re.sub(r'(\[repos\.pay-deploy\]\s*\n\s*)app = "PAY"', r'\1app = "OPS"', text).replace(
                '[repos.pay-api]', '[[apps]]\nname = "OPS"\nprefix = "pay-"\nconfluence_root = "900"\n'
                                   'confluence_space = "OPS"\n\n[repos.pay-api]')
        cfg.write_text(text)
        git(w.ws, "commit", "--quiet", "-am", "Confluence")
        w.to_split()
        w.breakdown([("PAY-1.1", "AC-1, AC-2", ""), ("PAY-1.2", "AC-3", "PAY-1.1")])
        w.run("intent", "advance", "PAY-1", "broken-down", "--by", "dev", "--note", "approved")
        return w

    def delivered(self, w: Workspace, iid: str, repos: tuple[str, ...] = ("pay-api",)) -> None:
        """The Child Intent, on its own Intent Branch, as if it had run the whole loop to merge."""
        w.child(iid)
        sha = git(w.ws / "pay-api", "rev-parse", "HEAD").strip()
        state_file = w.trail(iid) / "state.json"
        state = json.loads(state_file.read_text())
        state.update(state="merged", repos={r: {"branch": "main", "base_branch": "main", "base_sha": sha} for r in repos})
        state_file.write_text(json.dumps(state))
        w.write("delivery.md", f"# Delivery Record {iid}\n\n## Quality Gate\n\npassed\n", iid)
        w.write("design/decisions.md", f"# Decisions\n\n## D-1 of {iid}\n\nWhy {iid}.\n", iid)

    def write_pages(self, w: Workspace, iid: str, app: str, ids: dict[str, str]) -> list[str]:
        """Write every page `publish next` gives, as the skill does through the Atlassian MCP."""
        order = []
        while True:
            step = w.run("publish", "next", iid, app)
            if step["done"]:
                return order
            order.append(step["key"])
            ids.setdefault(f"{app}/{step['key']}", step["page_id"] or str(300 + len(ids)))
            w.run("publish", "page", iid, app, step["key"], "--page-id", ids[f"{app}/{step['key']}"])

    def ledger(self, w: Workspace, app: str = "PAY", ref: str = "") -> dict:
        if ref:
            return json.loads(git(w.ws, "show", f"{ref}:.software-factory/sds/{app}.json"))
        return json.loads((w.ws / ".software-factory" / "sds" / f"{app}.json").read_text())

    def test_the_last_child_writes_the_pages_its_siblings_held(self):
        w = self.workspace()
        self.delivered(w, "PAY-1.1")
        planned = w.run("publish", "plan", "PAY-1.1")
        self.assertEqual(planned["targets"]["confluence:PAY"]["status"], "held")
        self.assertNotIn("PAY", planned["pages"])  # nothing to write now
        self.assertIn("D-1 of PAY-1.1", json.dumps(self.ledger(w)["current"]["decisions"]))  # its delivery is recorded
        self.assertIn("held", w.run("publish", "next", "PAY-1.1", "PAY", ok=False)["error"])
        self.assertIn("held", w.run("publish", "mark", "PAY-1.1", "confluence:PAY", "ok", ok=False)["error"])
        self.assertEqual(w.run("publish", "local", "PAY-1.1")["state"], "published")  # held counts as written
        record = (w.trail("PAY-1.1") / "delivery.md").read_text()
        self.assertIn("## SDS pages\n\n<!-- factory:begin sds-held -->\nThe SDS pages on Confluence are written once "
                      "every Child Intent of PAY-1 is delivered, with the last of them, or sooner with `/factory PAY-1 publish`.",
                      record)
        self.assertLess(record.index("## SDS pages"), record.index("## Size: estimated and actual"))
        w.run("publish", "plan", "PAY-1.1")  # planned again: the line is there once
        self.assertEqual((w.trail("PAY-1.1") / "delivery.md").read_text().count("## SDS pages"), 1)
        w.merge()
        status = w.run("status")
        self.assertIn("SDS waiting: 1 Child Intent delivered", status["message"])
        self.assertEqual(w.run("status", "PAY-1")["sds_waiting"], ["PAY-1.1"])

        self.delivered(w, "PAY-1.2")
        planned = w.run("publish", "plan", "PAY-1.2")
        self.assertEqual(planned["targets"]["confluence:PAY"]["status"], "pending")
        keys = [p["key"] for p in planned["pages"]["PAY"]]
        self.assertEqual(keys[-3:], ["intent:PAY-1", "intent:PAY-1.1", "intent:PAY-1.2"])  # parent first, then each child
        ids: dict[str, str] = {}
        order = self.write_pages(w, "PAY-1.2", "PAY", ids)
        self.assertEqual(order.count("architecture"), 2)  # once, and again for its links: never once per child
        w.run("publish", "mark", "PAY-1.2", "confluence:PAY", "ok")
        w.run("publish", "local", "PAY-1.2")
        self.assertEqual(w.run("status", "PAY-1")["state"], "published")
        self.assertNotIn("## SDS pages", (w.trail("PAY-1.2") / "delivery.md").read_text())
        pages = self.ledger(w)["pages"]["confluence"]
        self.assertEqual((pages["intent:PAY-1.1"]["intent"], pages["intent:PAY-1.1"]["parent"]), ("PAY-1.2", "intent:PAY-1"))
        self.assertEqual(w.run("status", "PAY-1")["sds_waiting"], [])  # published: nothing waits
        self.assertEqual(json.loads((w.trail("PAY-1.1") / "publish.json").read_text())["targets"]["confluence:PAY"]
                         ["status"], "held")  # a held target stays held

        w.merge()  # a reopened Child Intent is the last one again: it writes, and the unchanged pages are skipped
        w.run("intent", "reopen", "PAY-1.1", *REOPEN)
        state_file = w.trail("PAY-1.1") / "state.json"
        state = json.loads(state_file.read_text())
        state.update(state="merged", repos={"pay-api": {"branch": "b-r1", "base_branch": "main", "base_sha": "x"}})
        state_file.write_text(json.dumps(state))
        w.write("delivery.md", "# Delivery Record PAY-1.1, reopen 1\n" + history(), "PAY-1.1")
        replanned = w.run("publish", "plan", "PAY-1.1")
        self.assertEqual(replanned["targets"]["confluence:PAY"]["status"], "pending")
        actions = {p["key"]: p["action"] for p in replanned["pages"]["PAY"]}
        self.assertEqual(actions["intent:PAY-1.2"], "unchanged")
        self.assertEqual(actions["intent:PAY-1.1"], "write")

    def test_each_writes_every_childs_pages_at_its_own_publish(self):
        w = self.workspace('\nchildren = "each"')
        self.delivered(w, "PAY-1.1")
        planned = w.run("publish", "plan", "PAY-1.1")
        self.assertIn("confluence:PAY: pending (", planned["message"])
        self.assertIn("no Service Request was found for PAY-1.1: its change record is [PAY-1], under its parent's ID",
                      planned["message"])  # the note is in the plan's text too
        self.assertEqual(planned["targets"]["confluence:PAY"]["status"], "pending")
        self.assertNotIn("## SDS pages", (w.trail("PAY-1.1") / "delivery.md").read_text())
        ids: dict[str, str] = {}
        self.write_pages(w, "PAY-1.1", "PAY", ids)
        w.run("publish", "mark", "PAY-1.1", "confluence:PAY", "ok")
        w.run("publish", "local", "PAY-1.1")
        w.merge()
        self.delivered(w, "PAY-1.2")
        actions = {p["key"]: p["action"] for p in w.run("publish", "plan", "PAY-1.2")["pages"]["PAY"]}
        self.assertEqual(actions["intent:PAY-1.1"], "unchanged")  # the sibling's page is there already

    def test_the_last_child_writes_an_app_only_a_held_sibling_changed(self):
        w = self.workspace(second_app=True)
        self.delivered(w, "PAY-1.1", repos=("pay-api", "pay-deploy"))
        planned = w.run("publish", "plan", "PAY-1.1")
        self.assertEqual({t: v["status"] for t, v in planned["targets"].items() if t.startswith("confluence")},
                         {"confluence:PAY": "held", "confluence:OPS": "held"})
        w.run("publish", "local", "PAY-1.1")
        w.merge()
        self.delivered(w, "PAY-1.2")  # changes PAY only
        planned = w.run("publish", "plan", "PAY-1.2")
        self.assertEqual(planned["targets"]["confluence:OPS"]["status"], "pending")
        ops = [p["key"] for p in planned["pages"]["OPS"]]
        self.assertIn("intent:PAY-1.1", ops)
        self.assertNotIn("intent:PAY-1.2", ops)  # PAY-1.2 changed nothing in OPS
        self.assertNotIn("PAY-1.2", self.ledger(w, "OPS")["current"]["intents"])
        ids: dict[str, str] = {}
        for app in ("PAY", "OPS"):
            self.write_pages(w, "PAY-1.2", app, ids)
            w.run("publish", "mark", "PAY-1.2", f"confluence:{app}", "ok")
        self.assertEqual(w.run("publish", "local", "PAY-1.2")["state"], "published")

    def test_a_parent_publishes_its_held_children_on_a_branch_of_its_own(self):
        w = self.workspace()
        self.assertIn("hasn't merged", w.run("publish", "plan", "PAY-1", ok=False)["error"])
        w.merge()
        self.assertIn("nothing to write", w.run("publish", "plan", "PAY-1", ok=False)["error"])
        self.delivered(w, "PAY-1.1")
        w.run("publish", "local", "PAY-1.1")
        w.merge()
        self.assertEqual(w.run("status", "PAY-1.1")["sds_held"], "PAY-1")  # v2.19: a held child says so
        self.assertIn("SDS pages held for PAY-1's last Child Intent", w.run("status")["message"])
        planned = w.run("publish", "plan", "PAY-1")
        self.assertEqual((planned["children"], planned["branch"]), (["PAY-1.1"], "chore/sds-PAY-1-publish"))
        first = w.run("publish", "next", "PAY-1", "PAY")
        self.assertEqual(first["adopt"], "keep")
        self.assertIn("a people's page of the template: if a child page titled exactly this is under page 100, don't "
                      "write it, only record its ID", first["message"])
        w.run("publish", "page", "PAY-1", "PAY", first["key"], "--page-id", "299")
        second = w.run("publish", "next", "PAY-1", "PAY")
        self.assertIn("update it if its body has the factory's banner, else ask the DEV first", second["message"])
        self.assertEqual(w.run("publish", "body", "PAY-1", "PAY", second["key"])["html"], second["html"])
        self.assertIn("SDS waiting: 1 Child Intent delivered (1 page written, not recorded: /factory PAY-1 publish)",
                      w.run("status", "PAY-1")["message"])
        ids: dict[str, str] = {"PAY/4-implementation": "299"}
        order, written = [], []  # v2.31: in batches
        while not (given := w.run("publish", "pages", "PAY-1", "PAY", *written))["done"]:
            written = []
            for page in given["pages"]:
                order.append(page["key"])
                ids.setdefault(f"PAY/{page['key']}", page["page_id"] or str(300 + len(ids)))
                written.append(f"{page['key']}={ids['PAY/' + page['key']]}")
        self.assertIn("already the page of", w.run("publish", "pages", "PAY-1", "PAY", "er=299", ok=False)["error"])
        self.assertIn("intent:PAY-1.1", order)
        self.assertNotIn("intent:PAY-1.2", order)
        done = w.run("publish", "mark", "PAY-1", "confluence:PAY", "ok")
        self.assertEqual(done["branch"], "chore/sds-PAY-1-publish")
        self.assertEqual(done["next"], "merge local branch chore/sds-PAY-1-publish in the workspace (merge into main)")
        recorded = self.ledger(w, ref="chore/sds-PAY-1-publish")["pages"]["confluence"]
        self.assertEqual((recorded["intent:PAY-1.1"]["id"], recorded["intent:PAY-1.1"]["intent"]),
                         (ids["PAY/intent:PAY-1.1"], "PAY-1"))
        self.assertEqual(w.run("status", "PAY-1")["state"], "broken-down")  # the parent's state doesn't change
        self.assertIn("already exists", w.run("publish", "plan", "PAY-1", ok=False)["error"])

        self.delivered(w, "PAY-1.2")  # Publish of any other Intent waits for the branch to merge
        self.assertIn("chore/sds-PAY-1-publish", w.run("publish", "plan", "PAY-1.2", ok=False)["error"])
        branch = gitutil.current_branch(w.ws)
        git(w.ws, "add", "-A")
        git(w.ws, "commit", "--quiet", "-m", "PAY-1.2: delivered")
        git(w.ws, "switch", "--quiet", "main")
        git(w.ws, "merge", "--quiet", "--no-ff", "-m", "merge chore", "chore/sds-PAY-1-publish")
        self.assertEqual(w.run("status", "PAY-1")["sds_waiting"], [])  # v2.19: written, so nothing waits now
        self.assertEqual(w.run("status", "PAY-1.1")["sds_held"], "")
        git(w.ws, "switch", "--quiet", branch)
        git(w.ws, "rebase", "--quiet", "main")
        actions = {p["key"]: p["action"] for p in w.run("publish", "plan", "PAY-1.2")["pages"]["PAY"]}
        self.assertEqual(actions["intent:PAY-1.1"], "unchanged")  # written by the parent's Publish already

    def test_publish_plan_warns_about_a_large_page(self):
        w = self.workspace('\nchildren = "each"\nwarn_page_kb = 1')
        self.delivered(w, "PAY-1.1")
        w.write("design/decisions.md", "# Decisions\n\n## D-1\n\n" + "A long reason. " * 200 + "\n", "PAY-1.1")
        planned = w.run("publish", "plan", "PAY-1.1")
        large = {p["key"]: p["kb"] for p in planned["large_pages"]}
        self.assertIn("intent:PAY-1.1", large)
        self.assertGreater(large["intent:PAY-1.1"], 1)
        self.assertNotIn("architecture", large)  # 4.2 holds a row for the decision, not its text

    def test_publish_plan_refuses_a_page_too_large_to_carry_before_saving_anything(self):
        w = self.workspace('\nchildren = "each"\nmax_page_kb = 1')
        self.delivered(w, "PAY-1.1")
        w.write("design/decisions.md", "# Decisions\n\n## D-1\n\n" + "A long reason. " * 200 + "\n", "PAY-1.1")
        ledger = (w.ws / ".software-factory" / "sds" / "PAY.json")
        before = ledger.read_text() if ledger.exists() else None
        error = w.run("publish", "plan", "PAY-1.1", ok=False)["error"]
        self.assertIn("larger than [publish] max_page_kb (1 KB), more than the agent can carry", error)
        self.assertRegex(error, r"PAY PAY-1\.1 · [^:]*: \d+ KB; largest parts: Architecture decisions \(\d+ KB\)")
        self.assertIn("Nothing was written", error)
        self.assertEqual(ledger.read_text() if ledger.exists() else None, before)  # no ledger saved, no plan made
        self.assertIn("has no Publish target", w.run("publish", "next", "PAY-1.1", "PAY", ok=False)["error"])

    def test_publish_settings_are_checked(self):
        w = Workspace(self.tmp, knowledge='[publish]\nchildren = "later"\nwarn_page_kb = -1\nmax_page_kb = -1')
        error = w.run("config", "check", ok=False)["error"]
        self.assertIn("publish.children must be one of ['each', 'with-parent']", error)
        self.assertIn("publish.warn_page_kb must be 0", error)
        self.assertIn("publish.max_page_kb must be 0 (no limit)", error)

    def test_upgrade_says_once_that_childrens_pages_are_held(self):
        from factoryctl import upgrade
        cfg = cfgmod.load(self.workspace().ws)
        self.assertTrue(upgrade.children_held(cfg, "2.18.0", "2.19.0"))
        self.assertTrue(upgrade.children_held(cfg, "", "2.19.0"))
        self.assertFalse(upgrade.children_held(cfg, "2.19.0", "2.19.1"))  # said at the upgrade across 2.19 only
        cfg.data["publish"]["children"] = "each"
        self.assertFalse(upgrade.children_held(cfg, "2.18.0", "2.19.0"))

    def test_decision_titles_are_the_headings_below_the_title(self):
        self.assertEqual(techrecord.decision_titles("# Decisions\n\n## D-1 Store\n\nx\n\n### detail\n\n## D-2 Retry\n"),
                         ["D-1 Store", "D-2 Retry"])
        self.assertEqual(techrecord.decision_titles("# Decisions\n\nKeep it simple.\n"), [])
        self.assertEqual(techrecord.decision_titles("### A\n\n```md\n## not one\n```\n### B\n"), ["A", "B"])


RECORDER = """\
import json, os, pathlib, sys
step = sys.argv[1]
log = pathlib.Path(os.environ["E2E_LOG"])
log.open("a").write(step + "\\n")
mode = os.environ.get("MODE", "")
proof = os.environ.get("FACTORY_PROOF_DIR")
if not proof:
    sys.exit(1 if mode == "down" and step == "start" and log.read_text().count("start") > 1 else 0)
runs = log.with_name("proof-runs")
if step == "start":
    runs.open("a").write("x")
    if mode == "broken":
        sys.exit(4)
if step in ("api", "ui"):
    tests = [t for t in json.load(open(os.environ["FACTORY_PROOF_TESTS"])) if t["level"] == step]
    failed = mode == "fail" or (mode == "flaky" and len(runs.read_text()) == 1)
    if mode != "silent" and mode != "silent-fail":
        folder = pathlib.Path(proof) / "_".join(t["ec"] for t in tests)
        folder.mkdir(parents=True)
        (folder / "calls.json").write_text(json.dumps([{"headers": {"Authorization": "Bearer abc"}, "status": 200}]))
        (folder / "trace.zip").write_bytes(b"PK\\xff\\xfe")
        if failed:
            (folder / "FAILED").touch()
    if mode == "silent-fail":
        print("1 failed")
    sys.exit(1 if failed or mode == "silent-fail" else 0)
"""


class ProofTests(TempCase):
    """v2.24, ADR-0026: Proof Generation, between the Quality Gate and Output Review. The suite is a fake that records
    as the Playwright scaffold's reporter does; how the scaffold itself records is checked by hand."""

    ROWS = ("| EC-1 | a payment | it is retried | AC-1 holds | AC-1 | source |\n"
            "| EC-2 | two payments | both are retried | AC-1 holds twice | AC-1, AC-2 | source |\n"
            "| EC-3 | a refund | it is retried | AC-3 holds | AC-3 | source |\n")

    def passed(self, mode: str = "", e2e_steps: tuple[str, ...] = ("start", "api", "stop"), extra: str = "") -> Workspace:
        """PAY-1 with its gate passed: AC-1 and AC-2 have an API test, AC-3 only a unit test."""
        w = Workspace(self.tmp)
        if e2e_steps:
            (w.ws / "tests" / "api").mkdir(parents=True)
            (w.ws / "tests" / "stack.py").write_text(RECORDER)
            (w.ws / "tests" / "api" / "retry.spec.ts").write_text("test('retries once', ...)\n")
            env = {"E2E_LOG": str(self.tmp / "e2e.log"), "API_BASE_URL": "http://localhost:8080", "MODE": mode}
            cfg = w.ws / ".software-factory" / "factory.toml"
            cfg.write_text(cfg.read_text() + "\n[e2e]\n"
                           + "".join(f"{s} = {toml_list([PY, 'tests/stack.py', s])}\n" for s in e2e_steps)
                           + "env = { " + ", ".join(f"{k} = {json.dumps(v)}" for k, v in env.items()) + " }\n" + extra)
            git(w.ws, "add", "-A")
            git(w.ws, "commit", "--quiet", "-m", "End-to-End Suite")
        w.to_verified()
        w.write("intent.md", intent_md(acs=("AC-1", "AC-2", "AC-3"), rows=self.ROWS))
        w.run("intent", "set", "PAY-1", "--complexity", "simple")
        w.write("impact.md", w.impact())
        w.run("intent", "advance", "PAY-1", "analysed")
        levels = "| EC-1 | API | P1 | x |\n| EC-2 | API | P1 | x |\n| EC-3 | Unit | P2 | x |\n"
        w.write("solution.md", LEVELS_SOLUTION.format(rows=levels) if e2e_steps else "solution")
        tasks = [task(1, serves=["AC-1", "AC-2", "AC-3"])]
        more = {"workspace": {"paths": ["tests/api/**"]}} if e2e_steps else {}
        if e2e_steps:
            tasks.append(task(2, repos=("workspace",), files=["tests/api/retry.spec.ts"]))
        w.plan(tasks=tasks, **more)
        w.run("intent", "advance", "PAY-1", "solution-proposed")
        w.review("pass")
        w.run("intent", "advance", "PAY-1", "solution-approved", "--by", "dev")
        w.run("branch", "create", "PAY-1")
        self.build(w, bool(e2e_steps))
        return w

    def build(self, w: Workspace, suite: bool = True) -> None:
        unit = [{"repo": "pay-api", "file": "tests/test_app.py", "test": "test_run"}]
        api = [{"repo": "workspace", "file": "tests/api/retry.spec.ts", "test": "retries once"}] if suite else unit
        w.write("coverage.json", json.dumps({"EC-1": api, "EC-2": api, "EC-3": unit}))
        w.change("src/app.py", "def run():\n    return 2\n")
        result = w.run("gate", "run", "PAY-1")
        self.assertTrue(result["passed"], result["checks"])
        w.write("review.md", "# Review Pack\n")

    def shot(self, name: str = "shot.png") -> str:
        path = self.tmp / name
        path.write_bytes(b"\x89PNG\xff\x00")
        return str(path)

    def data(self, w: Workspace) -> dict:
        return json.loads((w.trail() / "proofs.json").read_text())

    def test_gated_tests_are_recorded_and_the_rest_is_missing(self):
        w = self.passed()
        self.assertIn("no Proof for Quality Gate round 1", w.run("intent", "advance", "PAY-1", "in-review", ok=False)["error"])
        result = w.run("proof", "run", "PAY-1")
        self.assertEqual(result["results"], {"AC-1": "test", "AC-2": "test", "AC-3": ""})
        self.assertEqual([m["ac"] for m in result["missing"]], ["AC-3"])
        self.assertIn("Given a refund", result["missing"][0]["rows"][0]["case"])
        files = {f["name"]: f for f in result["round"]["proofs"][0]["files"]}
        self.assertEqual(sorted(files), ["PAY-1-r01-EC-1_EC-2-calls.json", "PAY-1-r01-EC-1_EC-2-trace.zip"])
        self.assertTrue(files["PAY-1-r01-EC-1_EC-2-trace.zip"]["local"])
        # what people read is the rows' outcome, not the test's title
        self.assertIn("| AC-1 | shown by a gated test | EC-1, EC-2 | AC-1 holds; AC-1 holds twice |", result["markdown"])
        text = (Path(result["folder"]) / "PAY-1-r01-EC-1_EC-2-calls.json").read_text()
        self.assertNotIn("Bearer", text)
        self.assertIn('"status": 200', text)
        self.assertFalse((w.trail() / "proofs" / ".recording").exists())
        self.assertIn("AC-3 has no Proof", w.run("intent", "advance", "PAY-1", "in-review", ok=False)["error"])
        self.assertIn("already made", w.run("proof", "run", "PAY-1", ok=False)["error"])

    def test_the_agent_fills_the_gaps_and_is_labelled(self):
        w = self.passed()
        self.assertIn("proof run PAY-1 first", w.run("proof", "add", "PAY-1", "--ec", "EC-3", "--file", self.shot(),
                                                     "--note", "x", ok=False)["error"])
        w.run("proof", "run", "PAY-1")
        up = w.run("proof", "up", "PAY-1")
        self.assertEqual(up["urls"], {"API_BASE_URL": "http://localhost:8080"})
        w.run("proof", "down", "PAY-1")
        self.assertEqual((self.tmp / "e2e.log").read_text().split()[-2:], ["start", "stop"])
        for args, error in ((("--ec", "EC-9", "--file", self.shot(), "--note", "x"), "EC-9 is not one"),
                            (("--ec", "EC-3", "--file", self.shot()), "needs --note"),
                            (("--ec", "EC-3", "--file", str(self.tmp / "no.png"), "--note", "x"), "is not a file"),
                            (("--ec", "EC-3", "--file", self.shot("a.zip"), "--note", "x"), "can't be shared"),
                            (("--ec", "EC-3", "--note", "x"), "needs --file")):
            self.assertIn(error, w.run("proof", "add", "PAY-1", *args, ok=False)["error"])
        note = self.tmp / "curl.txt"
        note.write_text("> Authorization: Bearer abc\n< Set-Cookie: s=1\n< HTTP/1.1 200\n")
        added = w.run("proof", "add", "PAY-1", "--ec", "EC-3", "--file", self.shot(), "--file", str(note), "--note", "the refund page")
        self.assertEqual(added["results"]["AC-3"], "agent")
        self.assertIn("captured by the agent, not a test", added["markdown"])
        kept = (Path(added["folder"]) / "PAY-1-r01-EC-3-curl.txt").read_text()
        self.assertEqual(kept, "> Authorization: [removed]\n< Set-Cookie: [removed]\n< HTTP/1.1 200\n")
        self.assertIn("already has a result", w.run("proof", "none", "PAY-1", "AC-3", "--reason", "x", ok=False)["error"])
        self.assertIn("P-1 stays", w.run("proof", "drop", "PAY-1", "P-1", ok=False)["error"])
        self.assertEqual(w.run("proof", "drop", "PAY-1", "P-2")["results"]["AC-3"], "")
        self.assertIn("needs --reason", w.run("proof", "none", "PAY-1", "AC-3", ok=False)["error"])
        done = w.run("proof", "none", "PAY-1", "AC-3", "--reason", "kept 90 days")
        self.assertIn("kept 90 days; its tests are listed for QA", done["markdown"])
        w.run("intent", "advance", "PAY-1", "in-review")
        tracked = git(w.ws, "ls-tree", "-r", "--name-only", "HEAD", ".software-factory/intents")
        self.assertIn("proofs.json", tracked)
        self.assertNotIn("/proofs/", tracked)

    def test_a_trail_is_committed_without_its_attachments_and_proof_files(self):
        for ignored in (True, False):  # .gitignore as /factory init writes it, and as an older one left it
            with self.subTest(ignored=ignored), tempfile.TemporaryDirectory() as tmp:
                w = Workspace(Path(tmp))
                if not ignored:
                    lines = (w.ws / ".gitignore").read_text().splitlines()
                    (w.ws / ".gitignore").write_text("\n".join(x for x in lines if "/intents/" not in x) + "\n")
                    git(w.ws, "commit", "--quiet", "-am", "older .gitignore")
                w.run("intent", "new", "PAY-1", "--kind", "story", "--title", "Retry payment", "--source", str(w.source))
                w.write("source.md", "story")
                w.write("intent.md", intent_md())
                w.write("readiness.md", READY)
                w.write("attachments/brs.txt", "x")
                w.write("proofs/round-01/shot.txt", "x")
                self.assertNotIn("warnings", w.run("intent", "advance", "PAY-1", "verified"))
                files = git(w.ws, "ls-tree", "-r", "--name-only", "HEAD", ".software-factory/intents")
                self.assertIn("/readiness.md", files)
                self.assertNotIn("/attachments/", files)
                self.assertNotIn("/proofs/", files)

    def test_a_missing_or_changed_file_stops_the_review(self):
        w = self.passed()
        w.run("proof", "run", "PAY-1")
        folder = Path(w.run("proof", "none", "PAY-1", "AC-3", "--reason", "x")["folder"])
        calls = folder / "PAY-1-r01-EC-1_EC-2-calls.json"
        calls.write_text("[]")
        self.assertIn("changed since it was recorded", w.run("intent", "advance", "PAY-1", "in-review", ok=False)["error"])
        calls.unlink()
        self.assertIn("is gone from", w.run("intent", "advance", "PAY-1", "in-review", ok=False)["error"])

    def test_code_changed_after_the_gate_is_refused(self):
        w = self.passed()
        w.change("src/app.py", "def run():\n    return 3\n", commit=False)
        self.assertIn("pay-api changed since Quality Gate round 1", w.run("proof", "run", "PAY-1", ok=False)["error"])
        w.change("src/app.py", "def run():\n    return 2\n", commit=False)
        spec = w.ws / "tests" / "api" / "retry.spec.ts"
        before = spec.read_text()
        spec.write_text(before + "// more\n")
        self.assertIn("workspace changed since", w.run("proof", "run", "PAY-1", ok=False)["error"])
        spec.write_text(before)
        w.run("proof", "run", "PAY-1")

    def test_a_failure_is_run_twice_and_goes_to_the_dev(self):
        w = self.passed("fail")
        result = w.run("proof", "run", "PAY-1")
        self.assertEqual((result["failed"], result["flaky"]), (["AC-1", "AC-2"], ["EC-1", "EC-2"]))
        self.assertEqual((self.tmp / "proof-runs").read_text(), "xx")
        w.run("proof", "none", "PAY-1", "AC-3", "--reason", "x")
        w.run("intent", "advance", "PAY-1", "in-review")
        self.assertIn("the Proof of AC-1, AC-2 failed", w.run("verdict", "PAY-1", "accept", ok=False)["error"])
        w.run("verdict", "PAY-1", "reject", "--reason", "it fails")
        w.run("finding", "resolve", "PAY-1", "F-001", "--note", "fixed")
        self.assertTrue(w.run("gate", "run", "PAY-1")["passed"])
        self.assertIn("no Proof for Quality Gate round 2", w.run("intent", "advance", "PAY-1", "in-review", ok=False)["error"])
        self.assertEqual(w.run("proof", "run", "PAY-1")["round"]["round"], 2)
        self.assertEqual(len(self.data(w)["rounds"]), 2)

    def test_a_flaky_test_counts_and_is_said(self):
        w = self.passed("flaky")
        result = w.run("proof", "run", "PAY-1")
        self.assertEqual((result["failed"], result["flaky"]), ([], ["EC-1", "EC-2"]))
        self.assertEqual(result["results"]["AC-1"], "test")
        self.assertIn("failed on the first run", result["message"])

    def test_a_suite_that_does_not_record(self):
        w = self.passed("silent")
        self.assertEqual(w.run("proof", "run", "PAY-1")["results"], {"AC-1": "", "AC-2": "", "AC-3": ""})

    def test_a_suite_that_does_not_say_which_test_failed(self):
        w = self.passed("silent-fail")
        result = w.run("proof", "run", "PAY-1")
        self.assertEqual(result["failed"], ["AC-1", "AC-2"])
        self.assertIn("1 failed", (Path(result["folder"]) / "PAY-1-r01-EC-1-output.txt").read_text())

    def test_apps_that_do_not_start_prove_nothing_and_can_be_run_again(self):
        w = self.passed("broken")
        result = w.run("proof", "run", "PAY-1")
        self.assertEqual((result["broken"], result["failed"]), ("start: exit 4", []))
        self.assertEqual(w.run("proof", "run", "PAY-1")["round"]["round"], 2)

    def test_proof_up_that_fails_stops_the_apps(self):
        w = self.passed("down")
        w.run("proof", "run", "PAY-1")
        self.assertIsNotNone(w.run("proof", "up", "PAY-1", ok=False)["failed"])
        self.assertEqual((self.tmp / "e2e.log").read_text().split()[-2:], ["start", "stop"])

    def test_without_a_suite_every_criterion_says_so(self):
        w = self.passed(e2e_steps=())
        result = w.run("proof", "run", "PAY-1")
        self.assertEqual(set(result["results"].values()), {"none"})
        self.assertIn("no End-to-End Suite", result["markdown"])
        self.assertIn("has no [e2e]", w.run("proof", "up", "PAY-1", ok=False)["error"])
        # a capture of one of AC-1's two rows doesn't pass for both
        added = w.run("proof", "add", "PAY-1", "--ec", "EC-1", "--file", self.shot(), "--note", "one retry")
        self.assertIn("| AC-1 | not shown | EC-2 |", added["markdown"])
        w.run("intent", "advance", "PAY-1", "in-review")
        self.assertIn("not in Jira", w.run("proof", "attach", "PAY-1")["message"])
        w.run("verdict", "PAY-1", "accept")

    def test_attaching_to_jira(self):
        w = self.passed(extra="\n[proof]\nmax_file_mb = 1\n")
        w.run("proof", "run", "PAY-1")
        big = self.tmp / "long.webm"
        big.write_bytes(b"\xff" * (1024 * 1024 + 1))
        w.run("proof", "add", "PAY-1", "--ec", "EC-3", "--file", str(big), "--file", self.shot(), "--note", "the refund")
        w.run("proof", "attach", "PAY-1", ok=False)  # only once the Review Pack is out
        w.run("intent", "advance", "PAY-1", "in-review")
        path = w.trail() / "state.json"
        state = json.loads(path.read_text())
        state.update(source_type="jira", source="PAY-1")
        path.write_text(json.dumps(state))
        plan = w.run("proof", "attach", "PAY-1")
        self.assertEqual(plan["issue"], "PAY-1")
        self.assertEqual([f["file"] for f in plan["files"]], ["PAY-1-r01-EC-1_EC-2-calls.json", "PAY-1-r01-EC-3-shot.png"])
        self.assertEqual([f["why"] for f in plan["left_out"]], ["can't be cleaned of secrets", "larger than 1 MB"])
        w.run("proof", "attached", "PAY-1", "--file", "other.png", ok=False)
        done = w.run("proof", "attached", "PAY-1", "--file", "PAY-1-r01-EC-3-shot.png")
        self.assertIn("`PAY-1-r01-EC-3-shot.png` (attached)", done["markdown"])
        self.assertEqual(git(w.ws, "status", "--porcelain", ".software-factory").strip(), "")
        self.assertEqual(len(w.run("proof", "attach", "PAY-1")["files"]), 1)
        # the Delivery Record's table names only what is on the issue
        state = json.loads(path.read_text())
        path.write_text(json.dumps({**state, "state": "accepted"}))
        table = w.run("proof", "report", "PAY-1")["markdown"]
        self.assertIn("`PAY-1-r01-EC-3-shot.png` (attached)<br>1 with the DEV", table)
        self.assertNotIn("calls.json", table)

    def test_config(self):
        w = Workspace(self.tmp)
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text() + "\n[proof]\nmax_file_mb = 0\n")
        self.assertIn("proof.max_file_mb must be at least 1", w.run("config", "check", ok=False)["error"])


class DraftTests(TempCase):
    """v2.30, ADR-0034: the helper drafts the Review Pack and the Delivery Record from the trail."""
    passed, build, ROWS = ProofTests.passed, ProofTests.build, ProofTests.ROWS
    published_pay1, start = SupersedeTests.published_pay1, SupersedeTests.start
    deliver, publish, page = TechnicalRecordTests.deliver, TechnicalRecordTests.publish, TechnicalRecordTests.page

    def ready(self, **more) -> Workspace:
        w = self.passed(**more)
        w.run("proof", "run", "PAY-1")
        w.run("proof", "none", "PAY-1", "AC-3", "--reason", "nothing to see")
        return w

    def read(self, w: Workspace, name: str, iid: str = "PAY-1") -> str:
        return (w.trail(iid) / name).read_text()

    def fill(self, w: Workspace, name: str, text: str = "written", iid: str = "PAY-1") -> None:
        w.write(name, re.sub(r"<!-- fill: .*? -->", text, self.read(w, name, iid)), iid)

    def merge(self, w: Workspace) -> None:
        w.run("intent", "advance", "PAY-1", "in-review")
        w.run("verdict", "PAY-1", "accept", "--note", "QA confirmed EC-3")
        w.run("pr", "open", "PAY-1")
        api = w.ws / "pay-api"
        git(api, "switch", "--quiet", "main")
        git(api, "merge", "--quiet", "--no-ff", "-m", "merge", "feature/PAY-1-retry-payment")
        git(api, "push", "--quiet", "origin", "main")
        self.assertTrue(w.run("pr", "status", "PAY-1")["merged"])

    def test_both_files_come_from_the_trail_and_follow_their_templates(self):
        w = self.passed()
        self.assertIn("make the Proof before", w.run("draft", "PAY-1", "review", ok=False)["error"])
        w.run("proof", "run", "PAY-1")
        w.run("proof", "none", "PAY-1", "AC-3", "--reason", "nothing to see")
        self.assertIn("drafted in 'merged'", w.run("draft", "PAY-1", "delivery", ok=False)["error"])
        self.assertEqual(w.run("draft", "PAY-1", "review")["fill"], [])
        pack = self.read(w, "review.md")
        for part in ("| AC-1 | ac-1 holds | met | EC-1, EC-2 (see For QA) |", "None: this is the first review.",
                     "from the code Quality Gate round 1 passed", "Gate round 1 passed · failed gate rounds: 0",
                     "Findings raised: 0", "| `pay-api` |", "git -C pay-api switch feature/PAY-1-retry-payment",
                     "`factoryctl e2e run PAY-1`"):
            self.assertIn(part, pack)
        self.assertNotIn("captured by the agent, not a test\" shows", pack)
        self.assertIn("already drafted", w.run("draft", "PAY-1", "review", ok=False)["error"])
        w.run("draft", "PAY-1", "review", "--again")
        self.merge(w)
        self.assertEqual(len(w.run("draft", "PAY-1", "delivery")["fill"]), 1)  # the fixture's solution.md has no Approach
        self.fill(w, "delivery.md")
        record = self.read(w, "delivery.md")
        for part in ("- AC-3 ac-3 holds", "Assumptions confirmed at Output Review: QA confirmed EC-3", "Retry once.",
                     "merged into main", "## Proof", "- DT-1 "):
            self.assertIn(part, record)
        self.assertNotIn("## Root cause", record)
        for name, text in (("review.md", pack), ("delivery.md", record)):
            layout = (ROOT / "skills/factory/templates" / name).read_text()
            headings = re.findall(r"^##+ .+$", text, re.M)
            order = [h for h in re.findall(r"^##+ .+$", layout, re.M) if h in headings]
            self.assertEqual(headings, order, name)
        self.assertEqual(w.run("publish", "local", "PAY-1")["state"], "published")
        self.assertIn("None.", self.read(w, "delivery.md"))

    def test_a_marker_left_stops_in_review_and_publish(self):
        w = self.ready()
        w.write("review.md", "# Review Pack\n\n<!-- fill: what test_x checks -->\n")
        self.assertIn("review.md still has a part to fill in: what test_x checks",
                      w.run("intent", "advance", "PAY-1", "in-review", ok=False)["error"])
        self.assertEqual(w.run("draft", "PAY-1", "review")["fill"], [])  # not the helper's own: replaced
        self.merge(w)
        w.write("delivery.md", "# Delivery Record\n\n<!-- fill: the root cause -->\n")
        self.assertIn("delivery.md still has a part to fill in", w.run("publish", "plan", "PAY-1", ok=False)["error"])

    def test_after_a_reject_the_pack_asks_what_changed(self):
        w = self.ready()
        w.run("draft", "PAY-1", "review")
        w.run("intent", "advance", "PAY-1", "in-review")
        w.run("verdict", "PAY-1", "reject", "--reason", "retry fires twice\nthe error is unclear")
        w.change("tests/test_more.py", "def test_one_retry():\n    assert True\n")
        w.change("tests/more.rb", "it 'retries' do end\n")
        w.run("finding", "resolve", "PAY-1", "F-001", "--note", "retries once, abc1234")
        w.run("finding", "resolve", "PAY-1", "F-002")
        w.run("gate", "run", "PAY-1")
        w.run("proof", "run", "PAY-1")
        w.run("proof", "none", "PAY-1", "AC-3", "--reason", "nothing to see")
        asked = w.run("draft", "PAY-1", "review")["fill"]  # another gate round: no --again
        self.assertEqual(asked, ["F-002: what changed because of this reject, and its commit", "what test_one_retry checks",
                                 "the tests pay-api/tests/more.rb adds that no matrix row names, each with what it checks, or None"])
        pack = self.read(w, "review.md")
        self.assertIn('- F-001 "retry fires twice" → retries once, abc1234', pack)
        self.assertIn("Gate round 2 passed", pack)
        self.assertIn("rejections so far: 1", pack)

    def test_a_thai_workspace_gets_thai_sentences_and_english_headings(self):
        w = self.passed()
        cfg = w.ws / ".software-factory" / "factory.toml"
        cfg.write_text(cfg.read_text().replace('name = "pay"\n', 'name = "pay"\nlanguage = "th"\n', 1))
        w.run("proof", "run", "PAY-1")
        w.run("proof", "none", "PAY-1", "AC-3", "--reason", "x")
        w.run("draft", "PAY-1", "review")
        self.assertIn("## For PO", self.read(w, "review.md"))
        self.assertIn("เป็นการ review ครั้งแรก", self.read(w, "review.md"))
        from factoryctl import drafts
        self.assertEqual({k: set(re.findall(r"{(\w+)", v)) for k, v in drafts.TEXT["en"].items()},
                         {k: set(re.findall(r"{(\w+)", v)) for k, v in drafts.TEXT["th"].items()})

    def test_a_superseded_row_shows_both_outcomes(self):
        w = Workspace(self.tmp)
        self.published_pay1(w)
        self.start(w)
        w.to_approved("PAY-2")
        w.run("branch", "create", "PAY-2")
        w.change("tests/test_app.py", "def test_fails_twice_first():\n    assert True\n")
        w.write("coverage.json", json.dumps({"EC-1": [{"repo": "pay-api", "file": "tests/test_app.py",
                                                       "test": "test_fails_twice_first"}]}), "PAY-2")
        w.plan("PAY-2", tasks=[task(1, status="done")])
        self.assertTrue(w.run("gate", "run", "PAY-2")["passed"])
        w.run("proof", "run", "PAY-2")
        w.run("draft", "PAY-2", "review")
        pack = self.read(w, "review.md", "PAY-2")
        self.assertIn("### Behaviour this changes", pack)
        self.assertIn('- PAY-1/EC-1: Given a payment, when it is retried: was "AC-1 holds", now EC-1 "', pack)
        self.assertIn("| PAY-1/EC-1 | Given a payment, when it is retried | AC-1 holds | EC-1 |", pack)
        self.assertIn("`pay-api/tests/test_app.py` test_run (gone)", pack)

    def test_a_reopen_adds_its_change_history_row_and_counts_its_own_cycle(self):
        from factoryctl import drafts
        w = self.ready()
        w.run("draft", "PAY-1", "review")
        state = json.loads(self.read(w, "state.json"))
        state["reopens"] = [{"n": 1, "reported_by": "Audit", "reason": "breaks | TG-12", "decision": "sync callback",
                             "at": "2026-12-01T00:00:00+00:00", "files": {}, "design": {}}]
        state["deliveries"] = [{"cycle": 0, "repos": {"pay-api": {"pr": "https://x/1"}}, "last_gate_round": 1}]
        old = self.read(w, "review.md")
        text = drafts._history(state, old, "written again")
        self.assertIn("| 1 | 2026-12-01 | Audit | breaks \\| TG-12 | written again |", text)
        self.assertEqual(drafts._history(state, text, "written again").count("| Audit |"), 1)
        t = Trail(cfgmod.load(w.ws), "PAY-1")
        draft = drafts._Review(t, t.load())
        draft.state = state
        self.assertIn("**The decision that proved wrong:** sync callback; <!-- fill:", draft._reopen())
        self.assertEqual(draft.failed_rounds(), 0)
        self.assertEqual(draft.reopen_line(), "0: https://x/1")


class E2ETemplateTests(unittest.TestCase):
    """v2.20, ADR-0023: /factory init copies the End-to-End Suite's Playwright scaffold from templates/e2e/.
    These read the files only; listing the tests with Playwright needs Node.js and is checked by hand."""

    E2E = ROOT / "skills" / "factory" / "templates" / "e2e"

    def test_the_scaffold_has_every_file(self):
        for name in ("package.json", "playwright.config.ts", ".gitignore", "api/smoke.spec.ts", "ui/smoke.spec.ts",
                     "support/proof.ts", "support/proof-reporter.ts"):
            self.assertTrue((self.E2E / name).is_file(), name)
        package = json.loads((self.E2E / "package.json").read_text())
        self.assertIn("@playwright/test", package["devDependencies"])
        self.assertEqual((self.E2E / ".gitignore").read_text().split(),
                         ["node_modules/", "test-results/", "playwright-report/"])

    def test_the_config_loads_with_no_environment(self):
        config = (self.E2E / "playwright.config.ts").read_text()
        code = "\n".join(line for line in config.splitlines() if not line.lstrip().startswith("//"))
        # Both URLs fall back to localhost: the editor's Playwright extension loads the config without [e2e] env.
        self.assertRegex(code, r'process\.env\.BASE_URL \?\? "http://localhost:\d+"')
        self.assertRegex(code, r'process\.env\.API_BASE_URL \?\? "http://localhost:\d+"')
        for fail_fast in ("throw", "process.exit", "console.error"):
            self.assertNotIn(fail_fast, code)
        self.assertRegex(code, r'name: "api",\s*testDir: "api",\s*use: \{ baseURL: API_BASE_URL \}')
        self.assertRegex(code, r'name: "ui",\s*testDir: "ui",\s*use: \{[^}]*baseURL: BASE_URL \}')
        self.assertIn('existsSync(join(__dirname, "ui"))', code)  # no ui project for a workspace without tests/ui/

    def test_recording_is_on_only_for_a_proof_run(self):
        config = (self.E2E / "playwright.config.ts").read_text()
        self.assertIn("const PROOF = !!process.env.FACTORY_PROOF_DIR;", config)
        self.assertIn('trace: PROOF ? "on" : "retain-on-failure"', config)
        self.assertIn('video: PROOF ? "on" : "off"', config)
        self.assertIn("if (!RECORDING) return;", (self.E2E / "support" / "proof.ts").read_text())
        for spec in ("api/smoke.spec.ts", "ui/smoke.spec.ts"):
            self.assertIn('from "../support/proof"', (self.E2E / spec).read_text())

    def test_the_factorys_runs_have_no_retries_and_can_narrow(self):  # v2.28
        config = (self.E2E / "playwright.config.ts").read_text()
        self.assertIn("retries: PROOF || process.env.FACTORY_NO_RETRIES ? 0", config)
        self.assertIn("process.env.FACTORY_SUITE_FILES", config)

    def test_the_skill_copies_the_scaffold(self):
        skill = (ROOT / "skills" / "factory" / "references" / "init.md").read_text()
        self.assertIn("from `templates/e2e/` to `tests/`", skill)
        self.assertIn("playwright test --config tests/playwright.config.ts --list", skill)


class ControllerTests(TempCase):
    """v2.31.1, ADR-0036: what a program that drives the factory can rely on (spec §7), and that nothing here needs one."""
    deliver, with_spec = TechnicalRecordTests.deliver, TechnicalRecordTests.with_spec
    PAGE = {"key", "title", "parent_id", "page_id", "html"}

    def everything(self, w: Workspace) -> dict[str, object]:
        """The workspace outside the cache, with its commits and branches."""
        files = {p.relative_to(w.ws).as_posix(): p.read_bytes() for p in w.ws.rglob("*") if p.is_file()
                 and not {".git", "cache", "__pycache__"} & set(p.relative_to(w.ws).parts)}
        return {"files": files, "refs": git(w.ws, "for-each-ref"), "head": git(w.ws, "rev-parse", "HEAD"),
                "status": git(w.ws, "status", "--porcelain")}

    def test_the_commands_a_controller_reads_record_nothing_and_keep_their_fields(self):
        w = TechnicalRecordTests.on_confluence(self)
        before = self.everything(w)

        def read(*args: str, ok: bool = True) -> dict:
            result = w.run(*args, ok=ok)
            self.assertEqual(self.everything(w), before, args)
            return result
        intent = {"id", "title", "kind", "state", "parent", "epic", "waiting_on", "workspace_branch", "created_at",
                  "updated_at", "history", "repos"}
        full = read("status")
        self.assertLessEqual({"ok", "message", "intents", "in_progress", "branch", "factory_version", "language"}, set(full))
        self.assertLessEqual(intent, set(full["intents"][0]))
        self.assertLessEqual({"branch", "base_branch", "pr"}, set(full["intents"][0]["repos"]["pay-api"]))
        brief = read("status", "--brief")
        self.assertLessEqual({"intents", "in_progress", "published", "factory_version", "language"}, set(brief))
        self.assertLessEqual({"id", "state", "waiting_on"}, set(brief["intents"][0]))
        self.assertLessEqual(intent | {"trail"}, set(read("status", "PAY-1")))
        self.assertLessEqual({"done", "app", "remaining", "pages"}, set(given := read("publish", "pages", "PAY-1", "PAY")))
        for page in given["pages"]:
            self.assertLessEqual(self.PAGE | {"space", "adopt"}, set(page))
        page = read("publish", "next", "PAY-1", "PAY")
        self.assertLessEqual(self.PAGE | {"done", "app", "remaining", "space", "adopt"}, set(page))
        self.assertEqual({k: page[k] for k in self.PAGE}, {k: given["pages"][0][k] for k in self.PAGE})
        ready = read("preflight")
        self.assertLessEqual({"ready", "checks"}, set(ready))
        for check in ready["checks"]:
            self.assertLessEqual({"id", "status", "detail", "fix"}, set(check))
            self.assertIn(check["status"], ("ok", "warn", "fail", "skip"))
        self.assertIn("error", read("publish", "comment", "PAY-1", ok=False))  # a markdown Story: refused

    def test_only_the_listed_commands_push(self):
        """Every function that pushes, and those that call it, up to the commands spec §7 lists for a controller."""
        calls: dict[str, set[str]] = {}  # function → the names it uses
        pushing = set()
        for path in (ROOT / "skills" / "factory" / "factoryctl").glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.FunctionDef):
                    parts = list(ast.walk(node))
                    calls[f"{path.stem}.{node.name}"] = {n.id for n in parts if isinstance(n, ast.Name)} | {
                        n.attr for n in parts if isinstance(n, ast.Attribute)}
                    if any(isinstance(n, ast.Constant) and n.value == "push" for n in parts):
                        pushing.add(f"{path.stem}.{node.name}")
        self.assertEqual(pushing, {"housekeeping._do_moves", "prs.open_prs", "prs._open_backfill",
                                               "prs.open_workspace", "sds._pull_request"})
        self.assertEqual({f for f, used in calls.items() if "_pull_request" in used}, {"sds._record", "sds._record_children"})
        self.assertEqual({f for f, used in calls.items() if "_record_children" in used}, {"sds.mark_children"})

    def test_waiting_on_starts_the_same_at_each_stop(self):
        def starts(text: str, **state: object) -> None:
            self.assertTrue((got := trail.waiting_on(None, state)).startswith(text), got)
        starts("DEV approval of breakdown.md", state="verified", complexity="complicated")
        starts("DEV", state="solution-approved", drift_found=True)
        starts("DEV", state="escalated", escalation={"ask": "409?"})
        starts("DEV", state="escalated", history=[{"from": "building", "to": "escalated"}])
        starts("DEV accept or reject", state="in-review")
        starts("publish (DEV yes)", state="merged")
        w = Workspace(self.tmp)
        self.deliver(w, "PAY-1")
        self.assertIn("publish (DEV yes)", w.run("status", "PAY-1")["waiting_on"])

    def test_the_skills_name_no_controller(self):
        for path in (ROOT / "skills").rglob("*"):
            if path.is_file() and path.suffix in (".md", ".py", ".toml", ".ts", ".json", ""):
                self.assertNotRegex(path.read_text(errors="ignore"), r"\bHQ\b|(?i:factory[- ]hq)", path)


class SkillPartsTests(unittest.TestCase):  # v2.30: parts few runs need are read only when a SKILL.md says so
    PART = re.compile(r"(?<![\w/])references/([a-z-]+\.md)")

    def test_every_part_is_named_by_its_skill_and_exists(self):
        for skill in sorted((ROOT / "skills").glob("*/SKILL.md")):
            folder = skill.parent / "references"
            parts = {p.name for p in folder.glob("*.md") if p.read_text().startswith(f"> Part of `{skill.parent.name}`")}
            named = set(self.PART.findall(skill.read_text()))
            self.assertLessEqual(parts, named, skill)
            for part in [skill, *(folder / p for p in parts)]:
                for name in self.PART.findall(part.read_text()):
                    self.assertTrue((folder / name).is_file(), f"{part}: references/{name}")

    def test_a_skill_stays_short(self):  # its text is in the context of every later call
        for skill in sorted((ROOT / "skills").glob("*/SKILL.md")):
            self.assertLess(len(skill.read_bytes()), 36_000, skill)


class ImplementingReferenceTests(unittest.TestCase):  # v2.26
    def test_both_implementer_prompts_name_it(self):
        skills = ROOT / "skills"
        self.assertTrue((skills / "factory" / "references" / "implementing.md").is_file())
        prompts = [line for line in (skills / "factory-build" / "SKILL.md").read_text().splitlines()
                   if "> You are implementing Intent" in line or "> You are fixing Findings" in line]
        self.assertEqual(len(prompts), 2)
        for prompt in prompts:
            self.assertIn("`<inputs file>` whole, first. It holds `implementing.md`", prompt)  # v2.30


if __name__ == "__main__":
    unittest.main()
