"""Classify the merged tree: what is fatal, what is merely noisy, what is stale."""
from __future__ import annotations

import re

from .config import Config
from .model import DanglingRef, Diagnosis, Mod, Report
from .overlay import VANILLA
from .scriptdb import scan_definitions, scan_references

_MAJOR = re.compile(r'v?(\d+)')


def major_of(supported_version: str | None) -> int | None:
    """Leading major version number, or None when undeclared."""
    if not supported_version:
        return None
    m = _MAJOR.match(supported_version.strip())
    return int(m.group(1)) if m else None


def diagnose(overlay, mods: list[Mod], cfg: Config) -> Report:
    defs = scan_definitions(overlay)
    refs = scan_references(overlay, cfg)

    # Blame comes from the reference tuple's provider -- the mod whose winning
    # file contains the reference -- never from scan_definitions' provider,
    # which is only meaningful for membership testing (`if key not in defs`).
    #
    # Single pass over refs also credits provides_resolved: for a reference
    # that DOES resolve, the mod that defines the key gets credit for
    # satisfying it -- unless the definer is also the referencer, since a mod
    # referencing its own definitions supplies nothing to anyone else.
    fatal_list: list[DanglingRef] = []
    provides_resolved: dict[str, int] = {}
    for key, rel, provider, field in refs:
        definer = defs.get(key)
        if definer is None:
            fatal_list.append(DanglingRef(key=key, file=rel, provider=provider, field=field))
        elif definer != provider:
            provides_resolved[definer] = provides_resolved.get(definer, 0) + 1
    fatal = tuple(fatal_list)

    # Fatal-class references that resolved correctly. This is NOT the game's
    # "cosmetic" error count -- computing that would need a general Clausewitz
    # parser, an explicit non-goal. It exists as a sanity guard: if the
    # classifier ever starts calling everything fatal, this collapses to zero.
    resolved_refs = len(refs) - len(fatal)

    game_major = major_of(cfg.game_version)
    installed = {m.name for m in mods}

    fatal_by_mod: dict[str, list[DanglingRef]] = {}
    for d in fatal:
        fatal_by_mod.setdefault(d.provider, []).append(d)

    dependents: dict[str, int] = {m.name: 0 for m in mods}
    for m in mods:
        for dep in m.dependencies:
            if dep in dependents:
                dependents[dep] += 1

    # Structural profile: one pass over overlay.providers, not one pass per
    # mod (that would be O(mods x paths) over thousands of paths).
    files_added: dict[str, int] = {}
    overrides_vanilla: dict[str, int] = {}
    overrides_mod: dict[str, int] = {}
    for providers in getattr(overlay, "providers", {}).values():
        for i, name in enumerate(providers):
            if i == 0:
                files_added[name] = files_added.get(name, 0) + 1
            elif providers[i - 1] == VANILLA:
                overrides_vanilla[name] = overrides_vanilla.get(name, 0) + 1
            else:
                overrides_mod[name] = overrides_mod.get(name, 0) + 1

    per_mod: dict[str, Diagnosis] = {}
    for position, m in enumerate(mods):
        mod_major = major_of(m.supported_version)
        resolved = [d for d in m.dependencies if d in installed]
        per_mod[m.name] = Diagnosis(
            mod_name=m.name,
            fatal=tuple(fatal_by_mod.get(m.name, ())),
            stale_version=(mod_major is not None
                           and game_major is not None
                           and mod_major < game_major),
            stale_patch=bool(m.dependencies) and not resolved,
            orphaned_deps=tuple(d for d in m.dependencies if d not in installed),
            dependent_count=dependents.get(m.name, 0),
            files_added=files_added.get(m.name, 0),
            overrides_vanilla=overrides_vanilla.get(m.name, 0),
            overrides_mod=overrides_mod.get(m.name, 0),
            replace_path_count=len(m.replace_paths),
            load_position=position,
            provides_resolved=provides_resolved.get(m.name, 0),
        )

    return Report(
        fatal=fatal,
        resolved_refs=resolved_refs,
        per_mod=per_mod,
        nuked={k: tuple(v) for k, v in getattr(overlay, "nuked", {}).items()},
    )
