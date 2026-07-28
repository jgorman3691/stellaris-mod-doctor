"""Read the launcher playset and mod descriptors into Mod records."""
from __future__ import annotations

import sqlite3

from .config import Config
from .descriptor import parse_descriptor
from .model import Mod

_QUERY = """
SELECT pm.modId, pm.enabled, pm.position, m.gameRegistryId
FROM playsets_mods pm
JOIN mods m ON m.id = pm.modId
WHERE pm.playsetId = ?
ORDER BY pm.position
"""


def load_inventory(cfg: Config) -> list[Mod]:
    """All rows of the playset, enabled and disabled, ordered by position."""
    uri = f"file:{cfg.launcher_db}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        rows = conn.execute(_QUERY, (cfg.playset_id,)).fetchall()

    mods: list[Mod] = []
    for mod_id, enabled, position, registry_id in rows:
        if not registry_id:
            continue
        descriptor_file = cfg.user_dir / registry_id
        if not descriptor_file.exists():
            continue
        d = parse_descriptor(descriptor_file.read_text(encoding="utf-8", errors="replace"))
        mods.append(Mod(
            mod_id=mod_id,
            descriptor=registry_id,
            name=d["name"],
            path=d["path"],
            archive=d["archive"],
            supported_version=d["supported_version"],
            dependencies=d["dependencies"],
            replace_paths=d["replace_paths"],
            tags=d["tags"],
            position=position if position is not None else 0,
            enabled=bool(enabled),
        ))
    return mods
