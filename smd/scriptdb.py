# smd/scriptdb.py
"""Targeted scanning of merged Stellaris script.

Deliberately NOT a general Clausewitz parser. It recognises exactly two things:
top-level definitions, and the reference constructs the config declares fatal.
Widen this only when a new crash proves a new fatal class.
"""
from __future__ import annotations

import re

from .config import Config

# NOTE: do NOT add a line-anchored definition regex here. `definitions_in_text`
# below deliberately uses an UNANCHORED finditer that tracks brace depth. That is
# what makes a UTF-8 BOM harmless: the BOM sits before the first identifier and
# never participates in the match. A `^`-anchored pattern would silently drop the
# first definition of every BOM'd file -- 84 such files exist in vanilla alone.
_IDENT = re.compile(r'[A-Za-z_][\w.\-]*')
_BOOL = frozenset({"yes", "no"})

# common/inline_scripts/ holds templates whose $PARAM$ placeholders the game
# resolves at load time (via `@inline_script`). Scanning them yields phantom
# keys that never appear in any concrete script -- skip the directory whole.
_INLINE_SCRIPTS = "common/inline_scripts/"


def strip_comments(text: str) -> str:
    """Remove `#` to end of line, except inside double quotes."""
    out = []
    in_quote = False
    for line in text.splitlines(keepends=True):
        buf = []
        i = 0
        while i < len(line):
            ch = line[i]
            if ch == '"':
                in_quote = not in_quote
            elif ch == "#" and not in_quote:
                nl = "\n" if line.endswith("\n") else ""
                buf.append(nl)
                break
            buf.append(ch)
            i += 1
        out.append("".join(buf))
        in_quote = False          # quotes do not span lines in practice
    return "".join(out)


def definitions_in_text(text: str) -> list[str]:
    """Top-level keys only: a `key = {` occurring at brace depth 0.

    Deliberately UNANCHORED (see the note at the top of this module) so a
    UTF-8 BOM cannot hide the first definition in a file.
    """
    keys = []
    depth = 0
    for m in re.finditer(r'([A-Za-z_][\w.\-]*)\s*=\s*\{|\{|\}', text):
        tok = m.group(0)
        if tok == "}":
            depth = max(0, depth - 1)
        elif tok == "{":
            depth += 1
        else:
            if depth == 0:
                keys.append(m.group(1))
            depth += 1
    return keys


def _balanced(text: str, start: int) -> tuple[str, int]:
    """Contents of the {...} whose opening brace is at text[start]."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == '{':
            depth += 1
        elif text[i] == '}':
            depth -= 1
            if depth == 0:
                return text[start + 1:i], i
    return text[start + 1:], len(text)


def _refs_in_block(block: str) -> list[str]:
    """Identifiers in VALUE position: not a key, not yes/no, not a $macro$."""
    out = []
    for m in _IDENT.finditer(block):
        if block[m.end():].lstrip().startswith('='):   # it's a key
            continue
        if m.group(0) in _BOOL:
            continue
        if block[max(0, m.start() - 1):m.start()] == '$' or block[m.end():m.end() + 1] == '$':
            continue
        out.append(m.group(0))
    return out


def scan_definitions(overlay) -> dict[str, str]:
    """key -> name of the mod whose winning file defines it."""
    defs: dict[str, str] = {}
    for rel in overlay.tree:
        if not rel.startswith("common/") or rel.startswith(_INLINE_SCRIPTS):
            continue
        text = strip_comments(overlay.read(rel))
        for key in definitions_in_text(text):
            defs.setdefault(key, overlay.winner(rel))
    return defs


def scan_references(overlay, cfg: Config) -> list[tuple[str, str, str, str]]:
    """(key, relpath, provider, field) for every fatal-class reference."""
    refs: list[tuple[str, str, str, str]] = []
    block_res = {
        f: re.compile(r'(?<![\w.\-])' + re.escape(f) + r'\s*=\s*')
        for f in cfg.fatal_fields
    }
    scalar_res = {
        f: re.compile(r'(?<![\w.\-])' + re.escape(f) + r'\s*=\s*"?([A-Za-z_][\w.\-]*)"?')
        for f in cfg.fatal_scalar_fields
    }

    for rel in overlay.tree:
        if not rel.startswith("common/") or rel.startswith(_INLINE_SCRIPTS):
            continue
        text = strip_comments(overlay.read(rel))
        provider = overlay.winner(rel)
        for fname, rx in block_res.items():
            for m in rx.finditer(text):
                i = text.find('{', m.end())
                if i < 0 or i - m.end() > 3:
                    continue
                block, _ = _balanced(text, i)
                for ident in _refs_in_block(block):
                    refs.append((ident, rel, provider, fname))
        for fname, rx in scalar_res.items():
            for m in rx.finditer(text):
                if text[m.end(1):m.end(1) + 1] == '$':
                    continue
                refs.append((m.group(1), rel, provider, fname))
    return refs
