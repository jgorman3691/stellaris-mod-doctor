"""Read the launcher playset and mod descriptors into Mod records."""
from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import replace

from .config import Config
from .descriptor import parse_descriptor
from .model import Mod

_QUERY = """
SELECT m.id, m.gameRegistryId, pm.enabled, pm.position
FROM mods m
LEFT JOIN playsets_mods pm
       ON pm.modId = m.id AND pm.playsetId = ?
"""


def load_inventory(cfg: Config) -> list[Mod]:
    """Every subscribed mod. Playset members first (ordered by position), then
    non-members (ordered by name). Members and non-members are distinguished by
    `in_playset`: a non-member has no playsets_mods row, is never enabled, and
    carries position -1 (meaningless for it; `apply` rewrites every position)."""
    uri = f"file:{cfg.launcher_db}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        rows = conn.execute(_QUERY, (cfg.playset_id,)).fetchall()

    members: list[Mod] = []
    non_members: list[Mod] = []
    for mod_id, registry_id, enabled, position in rows:
        if not registry_id:
            continue
        descriptor_file = cfg.user_dir / registry_id
        if not descriptor_file.exists():
            continue
        d = parse_descriptor(descriptor_file.read_text(encoding="utf-8", errors="replace"))
        in_playset = position is not None
        mod = Mod(
            mod_id=mod_id,
            descriptor=registry_id,
            name=d["name"],
            path=d["path"],
            archive=d["archive"],
            supported_version=d["supported_version"],
            dependencies=d["dependencies"],
            replace_paths=d["replace_paths"],
            tags=d["tags"],
            position=position if in_playset else -1,
            enabled=bool(enabled) if in_playset else False,
            in_playset=in_playset,
        )
        (members if in_playset else non_members).append(mod)

    members.sort(key=lambda m: m.position)
    non_members.sort(key=lambda m: m.name)
    mods = members + non_members

    # Disambiguate collisions at the boundary: a name->mod lookup must be a
    # function. Only the colliding names get suffixed with their descriptor
    # (already unique, and matchable to a real file via dlc_load.json); the
    # rest stay clean for user-facing output.
    counts = Counter(m.name for m in mods)
    mods = [
        replace(m, name=f"{m.name} [{m.descriptor}]") if counts[m.name] > 1 else m
        for m in mods
    ]
    return mods
