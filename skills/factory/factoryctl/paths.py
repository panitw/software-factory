"""Where an Intent Trail lives. From v2.18 (ADR-0021) a trail is in the folder of its Epic,
intents/<EPIC>/<ID>/, and a Child Intent beside its parent; once Housekeeping has archived it (v2.7, ADR-0014),
under intents/_archive/<EPIC>/<ID>/. A trail from before v2.18 that Housekeeping hasn't moved yet is still at
intents/<ID>/ or intents/_archive/<ID>/, and one recorded with no Epic is in intents/_no-epic/. The record of the
Epic is state.json's `epic`: the folder only follows it. Every caller finds a trail here, never by building the
path itself."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .config import Config

ARCHIVE = "_archive"
NO_EPIC = "_no-epic"
# The same folders, relative to the workspace root, as git paths.
INTENTS = ".software-factory/intents"


def intents_dir(cfg: "Config") -> Path:
    return cfg.factory_dir / "intents"


def archive_dir(cfg: "Config") -> Path:
    return intents_dir(cfg) / ARCHIVE


def epic_folder(epic: dict[str, Any] | None) -> str:
    """The folder of a recorded Epic: its key, or _no-epic for a trail recorded with none."""
    return epic["key"] if epic else NO_EPIC


def _is_trail(path: Path) -> bool:
    """A trail folder: its state.json is there. A folder inside another trail, such as its design/, never counts."""
    return (path / "state.json").is_file() and not (path.parent / "state.json").is_file()


def find(cfg: "Config", iid: str) -> Path | None:
    """The trail folder of `iid` in this checkout, wherever it is, or None."""
    top, archive = intents_dir(cfg), archive_dir(cfg)
    for path in (top / iid, *sorted(top.glob(f"*/{iid}")), *sorted(archive.glob(f"*/{iid}"))):
        if _is_trail(path):
            return path
    return None


def trail_dir(cfg: "Config", iid: str, home: Path | None = None) -> Path:
    """The trail folder of `iid`: where it is, else `home` (where a new trail goes), else the top level, which only
    error messages show."""
    return find(cfg, iid) or home or intents_dir(cfg) / iid


def all_trails(cfg: "Config") -> list[Path]:
    """Every trail folder in this checkout, in every layout, sorted by ID."""
    found: dict[str, Path] = {}
    for depth in ("*", "*/*", f"{ARCHIVE}/*/*"):  # <ID>; <EPIC>/<ID> or _archive/<ID>; _archive/<EPIC>/<ID>
        for path in sorted(intents_dir(cfg).glob(depth)):
            if path.name not in found and path.is_dir() and _is_trail(path):
                found[path.name] = path
    return [found[k] for k in sorted(found)]


def is_archived(cfg: "Config", iid: str) -> bool:
    return archive_dir(cfg) in trail_dir(cfg, iid).parents


def is_legacy(cfg: "Config", path: Path) -> bool:
    """A trail still in the layout from before v2.18: straight under intents/ or intents/_archive/."""
    return path.parent in (intents_dir(cfg), archive_dir(cfg))


def trails_in_tree(names: list[str]) -> dict[str, str]:
    """From `git ls-tree -r --name-only <ref> -- .software-factory/intents`, each trail's folder as a git path,
    by ID. In every layout: <ID>, <EPIC>/<ID>, _archive/<ID> and _archive/<EPIC>/<ID>."""
    out: dict[str, str] = {}
    prefix = INTENTS + "/"
    folders = {n[len(prefix):-len("/state.json")] for n in names
               if n.startswith(prefix) and n.endswith("/state.json")}
    for rel in sorted(folders, key=lambda r: (r.count("/"), r)):  # the shallowest first: never a folder in a trail
        parts = rel.split("/")
        inside = any("/".join(parts[:i]) in folders for i in range(1, len(parts)))
        if inside or len(parts) > 3 or (len(parts) == 3 and parts[0] != ARCHIVE):
            continue
        out.setdefault(parts[-1], f"{INTENTS}/{rel}")
    return out
