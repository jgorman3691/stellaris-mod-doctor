"""Ordering and repair.

Ordering is a deterministic topological sort over the resolvable dependency
edges. Repair is a bounded loop that disables the lowest-priority non-anchor
mod implicated in a fatal reference, until none remain.
"""
from __future__ import annotations

import heapq

from .candidates import build_definition_index, find_enable_candidates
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


# Signals a playset's `weights` config may name. An unknown key is a typo,
# not an intentional no-op -- it must fail loudly (see priority()).
_SIGNALS = frozenset({
    "override_ratio", "files_added", "overrides_vanilla", "overrides_mod",
    "replace_path_count", "dependent_count", "fatal_count",
    "stale_version", "stale_patch",
})


def _raw_signal(diag: Diagnosis, name: str) -> float:
    """The un-normalized value of one named signal for one diagnosis."""
    if name == "override_ratio":
        touched = diag.files_added + diag.overrides_vanilla + diag.overrides_mod
        return (diag.overrides_vanilla + diag.overrides_mod) / max(1, touched)
    if name == "fatal_count":
        return float(len(diag.fatal))
    if name == "stale_version":
        return 1.0 if diag.stale_version else 0.0
    if name == "stale_patch":
        return 1.0 if diag.stale_patch else 0.0
    # files_added, overrides_vanilla, overrides_mod, replace_path_count,
    # dependent_count are plain int fields on Diagnosis, same name.
    return float(getattr(diag, name))


def priority(mod: Mod, diag: Diagnosis, cfg: Config, population: list[Diagnosis]) -> float:
    """Higher = more worth keeping. The lowest scorer is sacrificed first.

    Called only for mods implicated in a FATAL reference and not protected as
    anchors. Whatever this returns decides which of your mods dies.

    score = sum(weight_i * normalized_signal_i), weights from cfg.weights
    (per-playset config -- see config/smd.json). Each signal is min-max
    scaled to [0, 1] across `population` (the Diagnosis objects for the
    round's eligible candidates), because normalization is relative to what
    is actually being compared. A degenerate range (population of one, or
    every candidate tied on that signal) maps to 0.0 -- a signal that does
    not discriminate must not influence the ranking, and must never divide
    by zero.

    An unknown key in cfg.weights is an error: a typo'd weight name must
    fail loudly rather than silently do nothing.
    """
    unknown = set(cfg.weights) - _SIGNALS
    if unknown:
        raise ValueError(
            f"unknown weight signal(s) {sorted(unknown)}; "
            f"valid signals are {sorted(_SIGNALS)}"
        )

    score = 0.0
    for name, weight in cfg.weights.items():
        values = [_raw_signal(d, name) for d in population]
        lo, hi = min(values), max(values)
        target = _raw_signal(diag, name)
        normalized = 0.0 if hi == lo else (target - lo) / (hi - lo)
        score += weight * normalized
    return score


def repair(mods: list[Mod], cfg: Config) -> Plan:
    """Repair the playset until no fatal references remain.

    Two phases, run in order:

    1. ENABLE-CLOSURE to fixpoint. Each round, every currently-missing key is
       matched against a not-live mod that defines it, and every match is
       added at once. This traverses locally-worse states on purpose: a round
       that adds a mod introducing new fatal references is not reverted, on
       the premise that a later round may resolve them (a one-step "did the
       count drop" guard cannot see through that). Enabling ADDS content;
       disabling REMOVES it, so the closure always runs first.

       Termination: a mod can enter the working set at most once, guarded by
       the `live` check -- there is no `tried`/retry bookkeeping to reason
       about, `live` alone bounds phase 1 by `len(mods)`. It is additionally
       bounded by `cfg.max_enables`: a round whose additions would push the
       total past that bound is not applied, and a `__enable_bound__`
       rationale is recorded instead, naming the bound and how many
       candidates were left unapplied.

    2. DISABLE the lowest-priority non-anchor mod carrying a fatal reference,
       looping over whatever fatal references survive the closure. Unchanged
       from before this task.

    `mods` is the FULL playset (enabled and disabled). The definition index
    (key -> not-enabled mods defining it) is built once, up front, instead of
    being rescanned every round.
    """
    index = build_definition_index(mods)
    by_name = {m.name: m for m in mods}

    working = [m for m in mods if m.enabled]
    live = {m.name for m in working}
    enabled_extra: list[str] = []
    disabled: list[str] = []
    rationale: dict[str, str] = {}

    def assess(candidate_set):
        ordered = topo_sort(candidate_set, cfg)
        return ordered, diagnose(build_overlay(ordered, cfg.game_dir), ordered, cfg)

    # --- Phase 1: enable-closure to fixpoint -------------------------------
    while True:
        ordered, report = assess(working)
        if report.is_clean:
            break

        missing = {d.key for d in report.fatal}
        candidates = find_enable_candidates(missing, mods, index)

        additions: list[tuple[str, str]] = []   # (name, key), in pick order
        queued: set[str] = set()
        for key in sorted(candidates):
            for name in candidates[key]:
                if name in live or name in queued:
                    continue
                additions.append((name, key))
                queued.add(name)
                break

        if not additions:
            break

        if len(enabled_extra) + len(additions) > cfg.max_enables:
            rationale["__enable_bound__"] = (
                f"enable-closure stopped at max_enables={cfg.max_enables} "
                f"({len(enabled_extra)} already enabled); "
                f"{len(additions)} more candidate(s) remained: "
                + ", ".join(name for name, _ in additions)
            )
            break

        for name, key in additions:
            mod = by_name[name]
            working.append(mod)
            live.add(name)
            enabled_extra.append(name)
            rationale[name] = (
                f"enabled: defines {key}, which was referenced but undefined. "
                "Enabling adds content where disabling the referencing mod "
                "would have removed it."
            )

    # --- Phase 2: disable the lowest-priority non-anchor culprit ----------
    while True:
        ordered, report = assess(working)
        if report.is_clean:
            return Plan(order=tuple(m.name for m in ordered),
                        enabled=tuple(enabled_extra),
                        disabled=tuple(disabled), rationale=rationale)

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

        elig_diags = [report.per_mod[m.name] for m in eligible]
        victim = min(eligible,
                     key=lambda m: (priority(m, report.per_mod[m.name], cfg, elig_diags),
                                     m.name))
        keys = sorted({d.key for d in report.fatal if d.provider == victim.name})
        rationale[victim.name] = (
            "disabled: provides files with undefined technology references "
            + ", ".join(keys)
        )
        disabled.append(victim.name)
        working = [m for m in working if m.name != victim.name]
