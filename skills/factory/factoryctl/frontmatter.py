"""Flat `key: value` front matter, the only structure the helper reads from markdown."""
from __future__ import annotations


def parse(text: str) -> tuple[dict[str, str], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    meta: dict[str, str] = {}
    for idx in range(1, len(lines)):
        line = lines[idx]
        if line.strip() == "---":
            return meta, "\n".join(lines[idx + 1 :])
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        meta[key.strip()] = value
    return {}, text  # unterminated front matter is treated as none


def render(meta: dict[str, str], body: str) -> str:
    head = "\n".join(f"{k}: {v}".rstrip() for k, v in meta.items())
    return f"---\n{head}\n---\n{body}" + ("" if body.endswith("\n") else "\n")
