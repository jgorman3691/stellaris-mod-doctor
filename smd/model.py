"""Shared record types. No logic lives here."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Mod:
    mod_id: str                       # sqlite playsets_mods.modId
    descriptor: str                   # "mod/ugc_1595876588.mod" (= mods.gameRegistryId)
    name: str                         # from the descriptor; sqlite mods.name is NULL
    path: str | None                  # directory form
    archive: str | None               # zip form
    supported_version: str | None     # absent for at least one live mod
    dependencies: tuple[str, ...]     # soft load-after hints, matched by display name
    replace_paths: tuple[str, ...]
    tags: tuple[str, ...]
    position: int
    enabled: bool
    in_playset: bool = True     # False: subscribed but no playsets_mods row

    @property
    def is_archive(self) -> bool:
        return self.path is None and self.archive is not None


@dataclass(frozen=True)
class DanglingRef:
    key: str        # e.g. "tech_agrarian_goods"
    file: str       # relative path within the merged tree
    provider: str   # name of the mod whose copy of `file` won the merge
    field: str      # "prerequisites" | "technology" | ...


@dataclass(frozen=True)
class Diagnosis:
    """Per-mod findings."""
    mod_name: str
    fatal: tuple[DanglingRef, ...] = ()
    stale_version: bool = False
    stale_patch: bool = False
    orphaned_deps: tuple[str, ...] = ()
    dependent_count: int = 0
    file_count: int = 0

    # Structural profile, derived from Overlay. "How much" a mod breaks is
    # len(fatal); these describe WHAT KIND of thing it is doing to the load
    # order. A purely additive mod cannot break ordering -- there is nothing
    # for the ordering to arbitrate.
    files_added: int = 0          # paths this mod introduced (no prior provider)
    overrides_vanilla: int = 0    # paths where it replaced vanilla's copy
    overrides_mod: int = 0        # paths where it replaced another mod's copy
    replace_path_count: int = 0   # directory-level replacements it declared
    load_position: int = 0        # index in the resolved load order

    provides_resolved: int = 0    # references BY OTHER MODS satisfied by this mod's
                                  # definitions. The counterweight to fatal_count:
                                  # what breaks if this mod is removed.


@dataclass(frozen=True)
class Report:
    """Whole-playset findings."""
    fatal: tuple[DanglingRef, ...]
    resolved_refs: int          # fatal-class references that resolved correctly.
                                # NOT the game's "cosmetic" log errors — see spec §4.4.
    per_mod: dict[str, Diagnosis] = field(default_factory=dict)
    nuked: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def is_clean(self) -> bool:
        return len(self.fatal) == 0


@dataclass(frozen=True)
class Plan:
    order: tuple[str, ...]                  # mod names, load order
    disabled: tuple[str, ...]               # mod names turned off
    enabled: tuple[str, ...] = ()      # mods this plan turns ON
    rationale: dict[str, str] = field(default_factory=dict)
