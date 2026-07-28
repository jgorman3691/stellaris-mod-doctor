# smd/candidates.py
"""Find subscribed-but-disabled mods that would supply a missing definition.

The repair loop's first instinct should be to ENABLE a mod that provides a
missing key rather than DISABLE the mod that references it: enabling adds
content, disabling removes it. Both fix the crash; only one of them costs the
user something.
"""
from __future__ import annotations

from .model import Mod
from .scriptdb import definitions_in_text, strip_comments
from .source import open_source


def find_enable_candidates(missing: set[str], mods: list[Mod]) -> dict[str, list[str]]:
    """missing key -> names of DISABLED mods whose files define that key.

    `mods` is the FULL playset (enabled and disabled). Only disabled mods are
    scanned: an enabled mod already contributed to the merged tree, so if a key
    is still missing, that mod does not supply it.
    """
    out: dict[str, list[str]] = {}
    if not missing:
        return out

    for mod in mods:
        if mod.enabled:
            continue
        source = open_source(mod)
        for rel in source.files():
            if not rel.startswith("common/") or "/inline_scripts/" in rel:
                continue
            try:
                text = strip_comments(source.read(rel))
            except (OSError, KeyError, ValueError):
                continue
            for key in definitions_in_text(text):
                if key in missing:
                    names = out.setdefault(key, [])
                    if mod.name not in names:
                        names.append(mod.name)
    return out
