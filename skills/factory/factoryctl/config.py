"""Load and validate `.software-factory/factory.toml`; compute effective Gate Rules."""
from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path
from typing import Any

from .util import ConfigError, safe_relative, slugify

FACTORY_DIR = ".software-factory"
CONFIG_NAME = "factory.toml"
BUNDLED_GATE_RULES = Path(__file__).resolve().parent.parent / "references" / "gate-rules.default.toml"
BUNDLED_CHECKLIST = Path(__file__).resolve().parent.parent / "references" / "definition-of-ready.md"

KNOWN_CHECKS = {"repo-gates", "scope", "secrets", "dependencies", "coverage", "findings", "up-to-date"}
LIST_RULES = ("required_checks", "required_gate_kinds", "dependency_manifests", "secret_patterns")
NUMBER_RULES = ("max_repair_rounds", "gate_timeout_seconds", "max_file_bytes")

SECTIONS: dict[str, dict[str, type]] = {
    "workspace": {"name": str, "git_host": str, "git_org": str, "base_branch": str,
                  "branch_pattern": str, "language": str},
    "sources": {"tracker": str, "atlassian_site": str, "jira_ac_field": str, "jira_reopen_status": str,
                "jira_issue_types": dict, "jira_status": dict},
    "knowledge": {"tech_gov": list, "existing_apps": str, "gate_rules": dict},
    "readiness": {"checklist": str},
    "loop": {"confirm_solution": bool, "max_review_rounds": int, "max_repair_rounds": int, "code_review": str},
    "gates": {
        "required_checks": list,
        "required_gate_kinds": list,
        "dependency_manifests": list,
        "secret_patterns": list,
        "gate_timeout_seconds": int,
        "max_file_bytes": int,
    },
    "publish": {"target": str, "diagrams": str, "local_dir": str, "mermaid_extension": str},
    "housekeeping": {"keep_published": int},
}
CHOICES = {
    ("workspace", "git_host"): {"github", "none"},
    ("sources", "tracker"): {"jira", "markdown"},
    ("knowledge", "existing_apps"): {"confluence", "local"},
    ("publish", "target"): {"confluence", "local"},
    ("publish", "diagrams"): {"mermaid-macro", "image"},
    ("loop", "code_review"): {"auto", "quick", "thorough"},
}
DEFAULTS: dict[str, dict[str, Any]] = {
    "workspace": {"git_host": "none", "git_org": "", "base_branch": "",
                  "branch_pattern": "feature/{key}-{slug}", "language": "en"},
    "sources": {"tracker": "markdown", "atlassian_site": "", "jira_ac_field": "", "jira_reopen_status": "",
                "jira_issue_types": {}, "jira_status": {}},
    "knowledge": {"tech_gov": [], "existing_apps": "local"},
    "readiness": {"checklist": "default"},
    "loop": {"confirm_solution": True, "max_review_rounds": 2, "code_review": "auto"},
    "gates": {},
    "publish": {"target": "local", "diagrams": "mermaid-macro", "local_dir": "published", "mermaid_extension": ""},
    "housekeeping": {"keep_published": 5},
}
# The kinds of Source Issue (v2.8), and the Jira issue types a workspace takes as one of them by default. A
# workspace's [sources] jira_issue_types adds types, or changes a default's kind; a Jira issue of any other type is
# not a Source Issue.
KINDS = ("story", "jira-task", "bug")
DEFAULT_ISSUE_TYPES = {"Story": "story", "Task": "jira-task", "Bug": "bug"}
# The gate kind that validates a repo's API spec (api_spec), required wherever one is set.
API_SPEC_GATE = "api-spec"
# The language of what people read (questions, escalations, review packs): a code such as en, th or pt-BR.
LANGUAGE_RE = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
PAGE_ID_RE = re.compile(r"^\d+$")
PAGE_URL_RE = re.compile(r"/pages/(?:[^/]*/)*?(\d+)(?:[/?#]|$)|[?&]pageId=(\d+)")


def page_id(value: str) -> str:
    """The Confluence page ID in a page ID or a page link; "" when there is none."""
    value = value.strip()
    if PAGE_ID_RE.match(value):
        return value
    m = PAGE_URL_RE.search(value) if value.startswith(("http://", "https://")) else None
    return (m.group(1) or m.group(2)) if m else ""
# Paths counted as tests when sizing a diff; [repos.<name>] tests replaces them for one repo.
DEFAULT_TEST_GLOBS = ["tests/**", "test/**", "**/tests/**", "**/test_*.py", "**/*_test.py", "**/*_test.go",
                      "**/*.test.*", "**/*.spec.*", "**/__tests__/**", "src/test/**"]


def _is(value: Any, kind: type) -> bool:
    if kind is int:
        return type(value) is int
    return isinstance(value, kind)


def find_workspace(start: Path) -> Path:
    here = start.resolve()
    for candidate in (here, *here.parents):
        if (candidate / FACTORY_DIR / CONFIG_NAME).is_file():
            return candidate
    raise ConfigError(
        f"no {FACTORY_DIR}/{CONFIG_NAME} found from {here} upwards; run 'factoryctl workspace init' in the Factory Workspace"
    )


class Config:
    def __init__(self, root: Path, data: dict[str, Any]):
        self.root = root
        self.data = data
        self._rules: dict[str, Any] | None = None

    # --- accessors -----------------------------------------------------
    def get(self, section: str, key: str) -> Any:
        return self.data[section][key]

    @property
    def factory_dir(self) -> Path:
        return self.root / FACTORY_DIR

    @property
    def apps(self) -> list[dict[str, Any]]:
        return self.data.get("apps", [])

    @property
    def repos(self) -> dict[str, dict[str, Any]]:
        return self.data.get("repos", {})

    def repo(self, name: str) -> dict[str, Any]:
        if name not in self.repos:
            raise ConfigError(f"repo '{name}' is not configured in {CONFIG_NAME}")
        return self.repos[name]

    def repo_path(self, name: str) -> Path:
        return self.root / name  # App repos are submodules at the workspace's top level

    def app_of(self, repo: str) -> str:
        return self.repo(repo)["app"]

    def root_page(self, app: str) -> str:
        """The page ID of the App's Technical Record root (ADR-0009)."""
        return next((page_id(a["confluence_root"]) for a in self.apps if a["name"] == app), "")

    @property
    def checklist(self) -> Path:
        value = self.get("readiness", "checklist")
        return BUNDLED_CHECKLIST if value == "default" else (self.root / value).resolve()

    def issue_kind(self, issue_type: str) -> str:
        """The kind of Source Issue a Jira issue type is, or '' when the workspace doesn't take that type."""
        types = self.get("sources", "jira_issue_types") or DEFAULT_ISSUE_TYPES
        return next((k for name, k in types.items() if name.casefold() == issue_type.strip().casefold()), "")

    def branch_name(self, key: str, title: str) -> str:
        return self.get("workspace", "branch_pattern").format(key=key, slug=slugify(title))

    # --- gate rules ------------------------------------------------------
    def gate_rules(self, refresh: bool = False) -> dict[str, Any]:
        if self._rules is None or refresh:
            spec = self.data["knowledge"].get("gate_rules")
            base_file = resolve_file(self, spec, refresh) if spec else BUNDLED_GATE_RULES
            base = load_rules(base_file)
            self._rules = merge_rules(base, self.data["gates"], self.data["loop"])
            self._rules["source"] = str(base_file)
            check_repo_gate_kinds(self, self._rules)
        return self._rules


def load(root: Path) -> Config:
    path = root / FACTORY_DIR / CONFIG_NAME
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    return Config(root, validate(raw))


def validate(raw: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    for key in raw:
        if key not in SECTIONS and key not in ("apps", "repos"):
            errors.append(f"unknown section [{key}]")
    data: dict[str, Any] = {}
    for section, fields in SECTIONS.items():
        given = raw.get(section, {})
        if not isinstance(given, dict):
            errors.append(f"[{section}] must be a table")
            given = {}
        merged = dict(DEFAULTS[section])
        for key, value in given.items():
            if key not in fields:
                errors.append(f"unknown key {section}.{key}")
            elif not _is(value, fields[key]):
                errors.append(f"{section}.{key} must be {fields[key].__name__}")
            elif (section, key) in CHOICES and value not in CHOICES[(section, key)]:
                errors.append(f"{section}.{key} must be one of {sorted(CHOICES[(section, key)])}")
            else:
                merged[key] = value
        data[section] = merged

    pattern = data["workspace"]["branch_pattern"]
    if "{key}" not in pattern or re.sub(r"\{key\}|\{slug\}", "", pattern).count("{"):
        errors.append("workspace.branch_pattern must contain {key} and may only use {key} and {slug}")
    if not LANGUAGE_RE.match(data["workspace"]["language"]):
        errors.append("workspace.language must be a language code, such as en, th or pt-BR")
    if data["workspace"]["git_host"] == "github" and not data["workspace"]["git_org"]:
        errors.append("workspace.git_org is required when git_host = 'github'")
    if (data["publish"]["target"] == "confluence" and data["publish"]["diagrams"] == "mermaid-macro"
            and not data["publish"]["mermaid_extension"].strip()):
        errors.append("publish.mermaid_extension is required when diagrams = 'mermaid-macro' and target = 'confluence': "
                      "the extension key of the site's Mermaid app (/factory init finds it), or use diagrams = 'image'")
    if not safe_relative(data["publish"]["local_dir"]):
        errors.append("publish.local_dir must be a relative path inside the workspace")
    types = data["sources"]["jira_issue_types"]
    for name, kind in types.items():
        if not name.strip() or kind not in KINDS:
            errors.append(f"sources.jira_issue_types.{name} = {kind!r} must be one of {list(KINDS)}")
    named = {n.casefold() for n in types}  # a workspace entry replaces the default of the same name, in any case
    data["sources"]["jira_issue_types"] = {**{n: k for n, k in DEFAULT_ISSUE_TYPES.items() if n.casefold() not in named},
                                           **types}
    if data["sources"]["jira_status"]:
        from .jirasync import config_problems  # here: jirasync reads the lifecycle, which needs this module
        errors.extend(config_problems(data["sources"]["jira_status"], data["sources"]["jira_issue_types"]))
    if type(data["housekeeping"]["keep_published"]) is int and data["housekeeping"]["keep_published"] < 0:
        errors.append("housekeeping.keep_published must be 0 or more")
    if type(data["loop"]["max_review_rounds"]) is int and data["loop"]["max_review_rounds"] < 1:
        errors.append("loop.max_review_rounds must be at least 1")

    for idx, entry in enumerate(data["knowledge"]["tech_gov"]):
        errors.extend(_check_location(entry, f"knowledge.tech_gov[{idx}]", {"skill", "git", "path"}))
    if "gate_rules" in data["knowledge"]:
        errors.extend(_check_location(data["knowledge"]["gate_rules"], "knowledge.gate_rules", {"git", "path"}, need_file=True))

    apps = raw.get("apps", [])
    app_names: set[str] = set()
    if not isinstance(apps, list):
        errors.append("[[apps]] must be an array of tables")
        apps = []
    for app in apps:
        name = app.get("name", "")
        for key in app:
            if key == "confluence_page_id":
                errors.append(f"apps.confluence_page_id (app '{name}') was replaced by confluence_root in v2.1: set it "
                              "to the page that is the root of the App's Technical Record, as a link or an ID (ADR-0009)")
            elif key not in ("name", "prefix", "confluence_root"):
                errors.append(f"unknown key apps.{key} (app '{name}')")
        if not isinstance(name, str) or not NAME_RE.match(name):
            errors.append(f"app name '{name}' is invalid")
            continue
        if name in app_names:
            errors.append(f"app '{name}' is defined twice")
        app_names.add(name)
        app.setdefault("prefix", name.lower() + "-")
        app.setdefault("confluence_root", "")
        root = app["confluence_root"]
        if not isinstance(root, str):
            errors.append(f"apps.confluence_root (app '{name}') must be a string: a page link or ID")
        elif root.strip() and not page_id(root):
            errors.append(f"apps.confluence_root (app '{name}') must be a Confluence page link or ID, not {root!r}")
        elif data["publish"]["target"] == "confluence" and not root.strip():
            errors.append(f"app '{name}' needs confluence_root, the root page of its Technical Record, when "
                          "publish.target = 'confluence'")
    data["apps"] = apps

    repos = raw.get("repos", {})
    if not isinstance(repos, dict):
        errors.append("[repos.<name>] must be tables")
        repos = {}
    for name, repo in repos.items():
        if not NAME_RE.match(name):
            errors.append(f"repo name '{name}' is invalid")
            continue
        for key in repo:
            if key not in ("app", "mode", "api_spec", "gates", "tests"):
                errors.append(f"unknown key repos.{name}.{key}")
        repo.setdefault("mode", "read")
        repo.setdefault("gates", [])
        tests = repo.setdefault("tests", list(DEFAULT_TEST_GLOBS))
        if not (isinstance(tests, list) and all(isinstance(g, str) and safe_relative(g) for g in tests)):
            errors.append(f"repos.{name}.tests must be a list of relative globs inside the repo")
        if repo.get("app") not in app_names:
            errors.append(f"repo '{name}' must name a configured app (got {repo.get('app')!r})")
        if repo["mode"] not in ("read", "write"):
            errors.append(f"repos.{name}.mode must be 'read' or 'write'")
        if "api_spec" in repo and not (isinstance(repo["api_spec"], str) and safe_relative(repo["api_spec"])):
            errors.append(f"repos.{name}.api_spec must be a relative path inside the repo")
        for gidx, gate in enumerate(repo["gates"]):
            where = f"repos.{name}.gates[{gidx}]"
            if not isinstance(gate, dict):
                errors.append(f"{where} must be a table")
                continue
            for key in gate:
                if key not in ("kind", "run", "timeout_seconds"):
                    errors.append(f"unknown key {where}.{key}")
            if not isinstance(gate.get("kind"), str) or not gate.get("kind"):
                errors.append(f"{where}.kind is required")
            run = gate.get("run")
            if not (isinstance(run, list) and run and all(isinstance(a, str) and a for a in run)):
                errors.append(f"{where}.run must be a non-empty array of strings (argv, no shell)")
            if "timeout_seconds" in gate and not (type(gate["timeout_seconds"]) is int and gate["timeout_seconds"] > 0):
                errors.append(f"{where}.timeout_seconds must be a positive integer")
    data["repos"] = repos

    if errors:
        raise ConfigError("invalid factory.toml:\n  - " + "\n  - ".join(errors))
    return data


def _check_location(entry: Any, where: str, kinds: set[str], need_file: bool = False) -> list[str]:
    if not isinstance(entry, dict):
        return [f"{where} must be a table"]
    kind = entry.get("kind")
    if kind not in kinds:
        return [f"{where}.kind must be one of {sorted(kinds)}"]
    allowed = {"skill": {"kind", "name", "source"}, "git": {"kind", "url", "ref", "path"}, "path": {"kind", "path"}}[kind]
    errors = [f"unknown key {where}.{k}" for k in entry if k not in allowed]
    if kind == "skill" and not entry.get("name"):
        errors.append(f"{where}.name is required for a skill")
    if kind == "skill" and "source" in entry and not isinstance(entry["source"], str):
        errors.append(f"{where}.source must be a string: where to get the skill (a link or install instructions)")
    if kind == "git" and not entry.get("url"):
        errors.append(f"{where}.url is required for git")
    if kind == "path" and not entry.get("path"):
        errors.append(f"{where}.path is required")
    if need_file and kind == "git" and not entry.get("path"):
        errors.append(f"{where}.path (file inside the repo) is required")
    return errors


def resolve_location(cfg: Config, entry: dict[str, Any], refresh: bool = False) -> Path:
    """Return a local directory (or file) for a path/git location; git is cloned into the cache."""
    if entry["kind"] == "path":
        return (cfg.root / entry["path"]).resolve()
    if entry["kind"] != "git":
        raise ConfigError(f"location kind '{entry['kind']}' has no local files")
    ref = entry.get("ref", "")
    target = cfg.factory_dir / "cache" / slugify(f"{entry['url']}-{ref}", 80)
    if not target.exists():
        cmd = ["git", "clone", "--quiet", "--depth", "1"]
        if ref:
            cmd += ["--branch", ref]
        _run(cmd + [entry["url"], str(target)])
    elif refresh:
        _run(["git", "-C", str(target), "pull", "--quiet", "--ff-only"])
    return target


def resolve_file(cfg: Config, entry: dict[str, Any], refresh: bool = False) -> Path:
    base = resolve_location(cfg, entry, refresh)
    path = base / entry["path"] if entry["kind"] == "git" else base
    if not path.is_file():
        raise ConfigError(f"Gate Rules file not found: {path}")
    return path


def _run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise ConfigError(f"{' '.join(cmd[:3])} failed: {proc.stderr.strip()[:500]}")


def load_rules(path: Path) -> dict[str, Any]:
    try:
        rules = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read Gate Rules {path}: {exc}") from exc
    errors = [f"unknown Gate Rules key '{k}'" for k in rules if k not in LIST_RULES + NUMBER_RULES]
    for key in LIST_RULES:
        value = rules.get(key)
        if not (isinstance(value, list) and all(isinstance(x, str) for x in value)):
            errors.append(f"Gate Rules '{key}' must be an array of strings")
    for key in NUMBER_RULES:
        if not (type(rules.get(key)) is int and rules[key] > 0):
            errors.append(f"Gate Rules '{key}' must be a positive integer")
    unknown = set(rules.get("required_checks", [])) - KNOWN_CHECKS
    if unknown:
        errors.append(f"unknown required_checks {sorted(unknown)}")
    if errors:
        raise ConfigError(f"invalid Gate Rules {path}:\n  - " + "\n  - ".join(errors))
    for pattern in rules["secret_patterns"]:
        _compile(pattern)
    return rules


def merge_rules(base: dict[str, Any], gates: dict[str, Any], loop: dict[str, Any]) -> dict[str, Any]:
    """Workspace settings may only tighten the enterprise Gate Rules."""
    eff = {k: (list(v) if isinstance(v, list) else v) for k, v in base.items()}
    errors = []
    for key in LIST_RULES:
        for item in gates.get(key, []):
            if not isinstance(item, str):
                errors.append(f"gates.{key} must contain strings")
            elif item not in eff[key]:
                eff[key].append(item)
    listed = gates.get("required_checks")
    if isinstance(listed, list):
        dropped = [c for c in base["required_checks"] if c not in listed]
        if dropped:
            errors.append(f"gates.required_checks leaves out {dropped}, which the enterprise Gate Rules require; "
                          "a workspace may add checks but never remove one (list them all, or leave the key out)")
    unknown = set(eff["required_checks"]) - KNOWN_CHECKS
    if unknown:
        errors.append(f"unknown required_checks {sorted(unknown)}")
    overrides = {k: gates[k] for k in ("gate_timeout_seconds", "max_file_bytes") if k in gates}
    if "max_repair_rounds" in loop:
        overrides["max_repair_rounds"] = loop["max_repair_rounds"]
    for key, value in overrides.items():
        if value < 1:
            errors.append(f"{key} must be at least 1")
        elif value > base[key]:
            errors.append(f"{key} = {value} would loosen the enterprise Gate Rules (max {base[key]})")
        else:
            eff[key] = value
    for pattern in eff["secret_patterns"]:
        _compile(pattern)
    if errors:
        raise ConfigError("Gate Rules cannot be loosened:\n  - " + "\n  - ".join(errors))
    return eff


def missing_gate_kinds(repo: dict[str, Any], rules: dict[str, Any]) -> list[str]:
    """The gate kinds a repo needs before the factory may change it, and lacks: the required kinds, plus
    api-spec when it has an api_spec."""
    kinds = {g["kind"] for g in repo["gates"]}
    needed = list(rules["required_gate_kinds"]) + ([API_SPEC_GATE] if repo.get("api_spec") else [])
    return [k for k in needed if k not in kinds]


def check_repo_gate_kinds(cfg: Config, rules: dict[str, Any]) -> None:
    missing = []
    for name, repo in cfg.repos.items():
        if repo["mode"] != "write":
            continue
        lacking = [k for k in missing_gate_kinds(repo, rules) if k != API_SPEC_GATE]
        if lacking:
            missing.append(f"write repo '{name}' has no gate of kind {lacking}")
        if repo.get("api_spec") and API_SPEC_GATE in missing_gate_kinds(repo, rules):
            missing.append(f"{name} has api_spec = {repo['api_spec']!r} but no gate of kind '{API_SPEC_GATE}': add one "
                           "that runs the repo's own spec validator on that file, so the Quality Gate checks the spec")
    if missing:
        raise ConfigError("missing required gates:\n  - " + "\n  - ".join(missing))


def _compile(pattern: str) -> re.Pattern[str]:
    try:
        return re.compile(pattern)
    except re.error as exc:
        raise ConfigError(f"invalid secret pattern {pattern!r}: {exc}") from exc
