"""Parse a single .mod descriptor file.

Pure text -> dict. No I/O, no validation, no judgment: callers decide what a
missing field means.
"""
from __future__ import annotations

import re

_SCALAR = r'^[ \t]*{key}\s*=\s*"(?P<v>[^"]*)"'
_BLOCK = r'^[ \t]*{key}\s*=\s*\{{(?P<v>.*?)\}}'


def _scalar(text: str, key: str) -> str | None:
    m = re.search(_SCALAR.format(key=re.escape(key)), text, re.M)
    return m.group("v") if m else None


def _scalar_all(text: str, key: str) -> tuple[str, ...]:
    return tuple(
        m.group("v")
        for m in re.finditer(_SCALAR.format(key=re.escape(key)), text, re.M)
    )


def _block(text: str, key: str) -> tuple[str, ...]:
    m = re.search(_BLOCK.format(key=re.escape(key)), text, re.M | re.S)
    if not m:
        return ()
    return tuple(re.findall(r'"([^"]*)"', m.group("v")))


def parse_descriptor(text: str) -> dict:
    return {
        "name": _scalar(text, "name") or "",
        "path": _scalar(text, "path"),
        "archive": _scalar(text, "archive"),
        "supported_version": _scalar(text, "supported_version"),
        "dependencies": _block(text, "dependencies"),
        "replace_paths": _scalar_all(text, "replace_path"),
        "tags": _block(text, "tags"),
        "remote_file_id": _scalar(text, "remote_file_id"),
    }
