"""Where an Intent Trail lives (v2.7): at the top of intents/, or once Housekeeping has archived it, under
intents/_archive/ (ADR-0014). Every caller finds a trail here, never by building the path itself."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import Config

ARCHIVE = "_archive"
# The same folders, relative to the workspace root, as git paths.
INTENTS = ".software-factory/intents"


def intents_dir(cfg: "Config") -> Path:
    return cfg.factory_dir / "intents"


def archive_dir(cfg: "Config") -> Path:
    return intents_dir(cfg) / ARCHIVE


def trail_dir(cfg: "Config", iid: str) -> Path:
    """The trail folder of `iid`: at the top level, else in the archive when it is there, else where a new trail
    goes (the top level)."""
    top = intents_dir(cfg) / iid
    if (top / "state.json").exists():
        return top
    archived = archive_dir(cfg) / iid
    return archived if (archived / "state.json").exists() else top


def is_archived(cfg: "Config", iid: str) -> bool:
    return trail_dir(cfg, iid).parent == archive_dir(cfg)


def git_paths(iid: str) -> list[str]:
    """The trail folder of `iid` as git paths, the top level first: where to look for it in another commit."""
    return [f"{INTENTS}/{iid}", f"{INTENTS}/{ARCHIVE}/{iid}"]
