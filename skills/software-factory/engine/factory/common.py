"""Small, explicit contracts shared by the factory components."""
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from jsonschema import Draft202012Validator

# The engine (code, schemas, Docker build files) ships inside the skill bundle.
# Everything project-specific lives under <project>/.software-factory/.
ENGINE = Path(__file__).resolve().parents[1]
CONFIG_DIR = ".software-factory"
ENTERPRISE_POLICY = "policies/enterprise.json"


class FactoryError(Exception):
    pass


class Blocked(FactoryError):
    pass


def config_dir(root):
    """Trusted project configuration: policies, intents and verification gates."""
    return Path(root) / CONFIG_DIR


def outputs_dir(root):
    """Plans, run state and evidence. Created on demand and ignored by Git."""
    return config_dir(root) / "outputs"


def find_project(start):
    """Walk up from start to the nearest directory holding a Factory configuration."""
    start = Path(start).resolve()
    for folder in (start, *start.parents):
        if (folder / CONFIG_DIR / ENTERPRISE_POLICY).is_file():
            return folder
    raise FactoryError(f"No {CONFIG_DIR}/{ENTERPRISE_POLICY} found in {start} or its parents; "
                       "pass --project or set FACTORY_PROJECT")


def now():
    return datetime.now(timezone.utc).isoformat()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode()).hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".factory-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def validate(value, schema_name):
    schema = read_json(ENGINE / "schemas" / f"{schema_name}.schema.json")
    errors = sorted(Draft202012Validator(schema).iter_errors(value), key=lambda e: str(e.path))
    if errors:
        error = errors[0]
        raise FactoryError(f"Invalid {schema_name} at {'.'.join(map(str, error.path)) or '<root>'}: {error.message}")


def relative_path(value):
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        raise FactoryError("Expected a nonempty portable relative path")
    path = PurePosixPath(value)
    if path.is_absolute() or any(p in (".", "..", "") for p in value.split("/")):
        raise FactoryError(f"Unsafe path: {value}")
    if any(p.startswith(".") for p in path.parts):
        raise FactoryError(f"Hidden paths are not supported: {value}")
    return path


def safe_path(root, value):
    path = Path(root).joinpath(*relative_path(value).parts)
    current = Path(root)
    if current.is_symlink():
        raise FactoryError("Symlink roots are not supported")
    for part in relative_path(value).parts:
        current /= part
        if current.is_symlink():
            raise FactoryError(f"Symlinks are not supported: {value}")
    if not path.resolve().is_relative_to(Path(root).resolve()):
        raise FactoryError(f"Path escaped root: {value}")
    return path


def in_scope(path, patterns):
    relative_path(path)
    return any(path == p or (p.endswith("/**") and path.startswith(p[:-3] + "/")) for p in patterns)


def scan_tree(root, workspace, policy):
    """Inventory regular files before copying; never follow links or copy secrets."""
    folder = safe_path(root, workspace)
    if not folder.is_dir():
        raise FactoryError(f"Missing workspace: {workspace}")
    files = {}
    for item in sorted(folder.rglob("*")):
        rel = item.relative_to(root).as_posix()
        if item.is_symlink():
            raise FactoryError(f"Symlink rejected: {rel}")
        if "__pycache__" in item.parts or item.suffix == ".pyc":
            continue
        if item.is_dir():
            continue
        relative_path(rel)
        if not item.is_file() or item.stat().st_nlink != 1:
            raise FactoryError(f"Non-regular or hard-linked file: {rel}")
        if item.stat().st_size > policy["max_file_bytes"]:
            raise FactoryError(f"File exceeds policy size limit: {rel}")
        content = item.read_text(encoding="utf-8")
        if any(re.search(pattern, content) for pattern in policy["forbidden_patterns"]):
            raise FactoryError(f"Forbidden secret pattern in {rel} (value withheld)")
        files[rel] = content
        if len(files) > 200 or sum(len(c.encode()) for c in files.values()) > 2_000_000:
            raise FactoryError("Workspace exceeds PoC input budget")
    return files
