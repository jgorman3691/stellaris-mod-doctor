"""Merge vanilla + ordered mods into one virtual file tree.

Stellaris merges by relative path, last writer wins. Vanilla is position -1.
"""
from __future__ import annotations

from pathlib import Path

from .model import Mod
from .source import ModSource, open_source, open_vanilla

VANILLA = "VANILLA"


class Overlay:
    def __init__(self):
        self.tree: dict[str, tuple[str, ModSource]] = {}
        self.providers: dict[str, list[str]] = {}
        self.shadowed: dict[str, list[str]] = {}
        self.nuked: dict[str, list[str]] = {}

    def read(self, relpath: str) -> str:
        _, source = self.tree[relpath]
        return source.read(relpath)

    def winner(self, relpath: str) -> str:
        return self.tree[relpath][0]


def build_overlay(mods: list[Mod], game_dir: Path) -> Overlay:
    """`mods` must already be the enabled subset, in load order."""
    ov = Overlay()
    layers: list[tuple[str, ModSource, tuple[str, ...]]] = [
        (VANILLA, open_vanilla(game_dir), ())
    ]
    layers += [(m.name, open_source(m), m.replace_paths) for m in mods]

    for name, source, replace_paths in layers:
        for raw in replace_paths:
            prefix = raw.rstrip("/") + "/"
            doomed = [rel for rel in ov.tree if rel.startswith(prefix)]
            for rel in doomed:
                del ov.tree[rel]
                ov.providers.pop(rel, None)
                ov.shadowed.pop(rel, None)
            ov.nuked.setdefault(raw.rstrip("/"), []).append(name)

        for rel in source.files():
            if rel in ov.tree:
                ov.shadowed.setdefault(rel, []).append(ov.tree[rel][0])
            ov.tree[rel] = (name, source)
            ov.providers.setdefault(rel, []).append(name)
    return ov
