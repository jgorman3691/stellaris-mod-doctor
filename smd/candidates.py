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


def build_definition_index(mods: list[Mod]) -> dict[str, list[str]]:
    """key -> names of NOT-ENABLED mods that define it.

    Built once per run (~21s over 367 mods, ~64k keys). The old code re-scanned
    every mod on every repair round, making the loop cost rounds x 35s.

    Same scanning rules as `find_enable_candidates` used before this existed:
    only mods where `not mod.enabled`; paths not under `common/` are skipped;
    `/inline_scripts/` is skipped; text is passed through `strip_comments`
    before `definitions_in_text`; names are deduped per key while preserving
    the order of `mods`; unreadable sources are tolerated and skipped.
    """
    index: dict[str, list[str]] = {}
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
                names = index.setdefault(key, [])
                if mod.name not in names:
                    names.append(mod.name)
    return index


def find_enable_candidates(
    missing: set[str], mods: list[Mod], index: dict[str, list[str]] | None = None
) -> dict[str, list[str]]:
    """missing key -> names of DISABLED mods whose files define that key.

    `mods` is the FULL playset (enabled and disabled). Only disabled mods are
    scanned: an enabled mod already contributed to the merged tree, so if a key
    is still missing, that mod does not supply it.

    If `index` (from `build_definition_index`) is supplied, this does pure
    dict lookups and touches no files -- callers that already built the index
    should always pass it. Behaviour and result are identical either way.
    """
    if not missing:
        return {}

    if index is None:
        index = build_definition_index(mods)

    return {key: names for key, names in index.items() if key in missing}
