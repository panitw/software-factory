"""Small shared helpers: errors, time, JSON files, ids, globs."""
from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


class FactoryError(Exception):
    """A refused or failed operation (exit code 1)."""

    exit_code = 1


class ConfigError(FactoryError):
    """Invalid or missing configuration (exit code 2)."""

    exit_code = 2


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def today() -> str:
    """The date where the DEV works (v2.30): documents that people read carry local dates, and JSON keeps UTC times."""
    return datetime.now().date().isoformat()


def local_time(at: str) -> datetime | None:
    """A stored UTC time on this machine's clock; None when it isn't a time, or is a date alone."""
    try:
        return datetime.fromisoformat(at).astimezone() if "T" in at else None
    except ValueError:
        return None


def local_date(at: str) -> str:
    """The local date of a stored time; a date alone stays as it is."""
    when = local_time(at or "")
    return when.date().isoformat() if when else (at or "")[:10]


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise FactoryError(f"{path} is not valid JSON: {exc}") from exc


def write_json(path: Path, data: Any) -> None:
    write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


@contextlib.contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """Hold `path` for this process alone, waiting for whoever has it. The operating system lets go of it when the
    process ends, however it ends, so the file stays behind but never the lock (v2.29)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as fh:
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
        else:
            import fcntl
            fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fh, fcntl.LOCK_UN)


def write_text(path: Path, text: str) -> None:
    """Atomic write: readers never see a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,48}(\.[0-9]{1,3})*$")


def check_id(value: str) -> str:
    if not ID_RE.match(value):
        raise FactoryError(
            f"'{value}' is not a valid Intent ID (letters, digits, '-', '_'; children as KEY.1)"
        )
    return value


EPIC_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,48}$")


def check_epic_key(value: str) -> str:
    """An Epic's key names a trail folder (v2.18): an Intent ID without a Child's ".n", so never "_archive" or
    "_no-epic", nor a path."""
    if not EPIC_KEY_RE.match(value):
        raise FactoryError(f"'{value}' is not a valid Epic key (letters, digits, '-', '_', such as PAY-100)")
    return value


def slugify(text: str, limit: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    slug = slug[:limit].rstrip("-")
    return slug or "change"


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Path glob: '**' spans directories, '*' and '?' stay within one segment."""
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def path_matches(path: str, patterns: list[str]) -> bool:
    return any(glob_to_regex(p).match(path) for p in patterns)


def safe_relative(value: str) -> bool:
    p = Path(value)
    return bool(value) and not p.is_absolute() and ".." not in p.parts


def url_path(value: str) -> str:
    """A repo path or branch as it goes in a link's URL (v2.21): spaces, brackets and non-ASCII characters
    percent-encoded, so that `[label](url)` stays one link. The slashes stay."""
    from urllib.parse import quote
    return quote(value, safe="/")
