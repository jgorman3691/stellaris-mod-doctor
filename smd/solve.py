"""Ordering and repair.

Ordering is a deterministic topological sort over the resolvable dependency
edges. Repair is a bounded loop that disables the lowest-priority non-anchor
mod implicated in a fatal reference, until none remain.
"""
from __future__ import annotations

import heapq

from .candidates import find_enable_candidates
from .config import Config
from .diagnose import diagnose
from .model import Diagnosis, Mod, Plan
from .overlay import build_overlay


def topo_sort(mods: list[Mod], cfg: Config) -> list[Mod]:
    """Kahn's algorithm, ties broken by name for reproducibility.

    Unresolvable dependency names are dropped: in Stellaris they are soft
    "load after this, if present" hints, not requirements.
    """
    by_name = {m.name: m for m in mods}
    edges: dict[str, set[str]] = {m.name: set() for m in mods}   # name -> prereqs
    for m in mods:
        for dep in m.dependencies:
            if dep in by_name and dep != m.name:
                edges[m.name].add(dep)

    indegree = {n: len(p) for n, p in edges.items()}
    dependents: dict[str, list[str]] = {n: [] for n in edges}
    for name, prereqs in edges.items():
        for p in prereqs:
            dependents[p].append(name)

    ready = [n for n, d in indegree.items() if d == 0]
    heapq.heapify(ready)
    out: list[str] = []
    while ready:
        n = heapq.heappop(ready)
        out.append(n)
        for d in dependents[n]:
            indegree[d] -= 1
            if indegree[d] == 0:
                heapq.heappush(ready, d)

    # Cycle remnant: append deterministically rather than dropping mods.
    remaining = sorted(n for n in edges if n not in out)
    out.extend(remaining)
    return [by_name[n] for n in out]


def priority(mod: Mod, diag: Diagnosis) -> float:
    """Higher = more worth keeping. The lowest scorer is sacrificed first.

    Called only for mods implicated in a FATAL reference and not protected as
    anchors. Whatever this returns decides which of your mods dies.

    Signals available on `mod`:
        mod.supported_version   str | None  e.g. "v4.4.*", "3.0.*", None
        mod.dependencies        tuple[str, ...]
        mod.tags                tuple[str, ...]
        mod.is_archive          bool

    Signals available on `diag`:
        diag.stale_version      bool  declared major below the game's major
        diag.stale_patch        bool  declares dependencies, none installed
        diag.orphaned_deps      tuple[str, ...]
        diag.dependent_count    int   how many enabled mods name this one
        diag.fatal              tuple[DanglingRef, ...]
    """
    raise NotImplementedError(
        "priority() is authored by the user — see the plan, Task 11"
    )


def repair(mods: list[Mod], cfg: Config) -> Plan:
    """Repair the playset until no fatal references remain.

    Each round tries the CHEAPEST repair first:

    1. ENABLE a subscribed-but-disabled mod that supplies a missing definition.
       This fixes the crash while ADDING content, so it is always preferred.
       If enabling makes the diagnosis worse, it is reverted and never retried.
    2. Otherwise DISABLE the lowest-priority non-anchor mod carrying a fatal
       reference.

    `mods` is the FULL playset (enabled and disabled).

    Termination: each round either enables a mod (each at most once -- `tried`
    is never cleared) or disables one from a finite non-anchor set. Both
    quantities are bounded and monotonic, so the loop cannot cycle.
    """
    working = [m for m in mods if m.enabled]
    enabled_extra: list[str] = []
    disabled: list[str] = []
    rationale: dict[str, str] = {}
    tried: set[str] = set()          # enable-candidates already attempted

    def assess(candidate_set):
        ordered = topo_sort(candidate_set, cfg)
        return ordered, diagnose(build_overlay(ordered, cfg.game_dir), ordered, cfg)

    while True:
        ordered, report = assess(working)
        if report.is_clean:
            return Plan(order=tuple(m.name for m in ordered),
                        enabled=tuple(enabled_extra),
                        disabled=tuple(disabled), rationale=rationale)

        missing = {d.key for d in report.fatal}
        candidates = find_enable_candidates(missing, mods)
        live = {m.name for m in working}

        pick = None
        for key in sorted(candidates):
            for name in candidates[key]:
                if name not in tried and name not in live:
                    pick = (key, name)
                    break
            if pick:
                break

        if pick:
            key, name = pick
            tried.add(name)
            mod = next(m for m in mods if m.name == name)
            trial = working + [mod]
            _, trial_report = assess(trial)
            if len(trial_report.fatal) < len(report.fatal):
                working = trial
                enabled_extra.append(name)
                rationale[name] = (
                    f"enabled: defines {key}, which was referenced but undefined. "
                    "Enabling adds content where disabling the referencing mod "
                    "would have removed it."
                )
            else:
                rationale[f"__rejected_enable__{name}"] = (
                    f"enabling {name} for {key} did not reduce fatal references "
                    f"({len(report.fatal)} -> {len(trial_report.fatal)}); reverted"
                )
            continue

        culprits = {d.provider for d in report.fatal}
        eligible = [m for m in working
                    if m.name in culprits and m.name not in cfg.anchors]
        if not eligible:
            rationale["__unresolved__"] = (
                "Remaining fatal references are all provided by anchor mods and no "
                "disabled mod in the library defines the missing keys; a human must "
                "choose. Offending: "
                + ", ".join(sorted({f"{d.provider}:{d.key}" for d in report.fatal}))
            )
            return Plan(order=tuple(m.name for m in ordered),
                        enabled=tuple(enabled_extra),
                        disabled=tuple(disabled), rationale=rationale)

        victim = min(eligible,
                     key=lambda m: (priority(m, report.per_mod[m.name]), m.name))
        keys = sorted({d.key for d in report.fatal if d.provider == victim.name})
        rationale[victim.name] = (
            "disabled: provides files with undefined technology references "
            + ", ".join(keys)
        )
        disabled.append(victim.name)
        working = [m for m in working if m.name != victim.name]
