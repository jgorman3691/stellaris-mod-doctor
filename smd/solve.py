"""Ordering and repair.

Ordering is a deterministic topological sort over the resolvable dependency
edges.

Repair is NOT a two-pass pipeline (enable-once, then disable-once). It is an
iterative solver relaxing a residual, where the residual is the set of
unresolved (fatal) references: enabling and disabling alternate, each
disable re-running the enable-closure, until the residual stops changing.
The earlier one-step "did the count drop this round" revert-if-worse guard
was a governor throttling on that residual's error signal -- it discarded a
locally-worse state instead of letting the system pass through it, which is
precisely why it could not reach the better fixpoint that lay on the other
side. A disable also does not compose safely with a closure computed before
it: removing a mod removes every definition-to-reference arrow through it,
which can re-open a key an earlier round resolved and make a *different*
disabled mod newly worth enabling. Only re-running the closure after each
disable can see that -- see `repair()`. The solver converges to a residual,
not necessarily to zero; reporting that residual honestly (`__unresolved__`)
is the correct terminal behaviour, not an error.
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
    "stale_version", "stale_patch", "provides_resolved",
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
    """Repair the playset until the residual (fatal references) stops changing.

    Alternates two moves to a JOINT fixpoint -- not a two-pass pipeline:

        enable_closure()                  # to fixpoint
        loop:
            if no fatal refs remain:          -> done
            rank eligible non-anchor culprits by priority(), worst first
            victim = the FIRST one whose removal strictly reduces len(fatal)
            if no candidate reduces it:       -> __unresolved__, done, nothing disabled
            disable(victim); never_enable.add(victim)
            enable_closure()                  # RE-RUN after every disable

    ENABLE-CLOSURE (`enable_closure`, phase 1's move): each round, every
    currently-missing key is matched against a not-live, not-`never_enable`
    mod that defines it, and every match is added at once. This traverses
    locally-worse states on purpose: a round that adds a mod introducing new
    fatal references is not reverted, on the premise that a later round may
    resolve them (a one-step "did the count drop" guard cannot see through
    that). Bounded by `cfg.max_enables` across the WHOLE run (the count is
    never reset between closure calls): a round whose additions would push
    the cumulative total past that bound is not applied, and a
    `__enable_bound__` rationale is recorded instead, naming the bound and
    how many candidates were left unapplied.

    DISABLE (phase 2's move): `priority()` ranks eligible non-anchor culprits
    (worst first) -- that is taste, not law. The LAW is enforced separately:
    a candidate is walked in that order and trial-removed (one overlay+
    diagnose each; the eligible set is small and the definition index is
    already built, so this is cheap and deliberately not optimized away);
    the first candidate whose removal strictly reduces the total fatal count
    is accepted. Disabling a mod does not just delete its own dangling
    reference -- it deletes every definition it supplied, which can re-open
    references other mods were relying on. Taking the lowest-priority
    candidate unconditionally (the pre-this-law behaviour) could trade away
    several satisfied references to remove a single dangling one, making the
    residual WORSE while reporting success. If no eligible candidate passes
    the strict-decrease test, nothing is disabled and `__unresolved__` says
    so explicitly, naming the offending `provider:key` pairs.

    On acceptance this is followed by another `enable_closure()` call, not a
    return to the top of the same loop: disabling a mod can re-open a key an
    earlier round resolved (re-breaking a survivor) and can make a
    *different*, previously-not-worthwhile disabled mod newly worth
    enabling. Only re-running the closure can see either.

    Termination: `never_enable` is monotone -- only ever added to, by an
    accepted disable, and a mod in it is excluded from every subsequent
    closure. So a mod disabled by the disable-move can never be re-enabled:
    each mod therefore enters the working set at most once (guarded by
    `live` inside the closure) and leaves it at most once (guarded by
    `never_enable`) -- the finite-mod-set argument alone would already rule
    out cycling. But it is now stronger than that: every ACCEPTED disable
    strictly decreases `len(report.fatal)`, a non-negative integer, so phase
    2 cannot loop even setting the finite set aside. The loop converges to a
    residual, not necessarily to zero; `__unresolved__` reports that
    residual honestly rather than treating it as a failure of the loop.

    `mods` is the FULL playset (enabled and disabled). The definition index
    (key -> not-enabled mods defining it) is built once, up front, instead
    of being rescanned every round.
    """
    index = build_definition_index(mods)
    by_name = {m.name: m for m in mods}
    originally_enabled = {m.name for m in mods if m.enabled}

    working = [m for m in mods if m.enabled]
    enabled_extra: list[str] = []   # every name the closure has EVER added, in add order
    disabled: list[str] = []        # every name the disable-move has EVER removed, in order
    rationale: dict[str, str] = {}
    never_enable: set[str] = set()   # mods the disable-move has rejected, permanently

    def finalize(ordered) -> Plan:
        """`enabled`/`disabled` are the NET change from the playset's original
        state, not a history of every move tried -- a mod the closure enabled
        and the disable-move later reverted nets to unchanged and belongs in
        NEITHER list (this is what makes `set(enabled) & set(disabled)`
        always empty: a name lives in `enabled` only while `working` still
        holds it, and in `disabled` only if it started enabled and does not).
        `rationale` keeps the full history regardless -- it explains moves,
        it does not enumerate the plan's required actions.
        """
        final_live = {m.name for m in working}
        return Plan(
            order=tuple(m.name for m in ordered),
            enabled=tuple(n for n in enabled_extra if n in final_live),
            disabled=tuple(n for n in disabled if n in originally_enabled),
            rationale=rationale,
        )

    def assess(candidate_set):
        ordered = topo_sort(candidate_set, cfg)
        return ordered, diagnose(build_overlay(ordered, cfg.game_dir), ordered, cfg)

    def enable_closure():
        """Enable to fixpoint, mutating `working` in place. Returns the
        latest (ordered, report). Never re-adds a `never_enable` mod."""
        while True:
            live = {m.name for m in working}
            ordered, report = assess(working)
            if report.is_clean:
                return ordered, report

            missing = {d.key for d in report.fatal}
            candidates = find_enable_candidates(missing, mods, index)

            additions: list[tuple[str, str]] = []   # (name, key), in pick order
            queued: set[str] = set()
            for key in sorted(candidates):
                for name in candidates[key]:
                    if name in live or name in queued or name in never_enable:
                        continue
                    additions.append((name, key))
                    queued.add(name)
                    break

            if not additions:
                return ordered, report

            if len(enabled_extra) + len(additions) > cfg.max_enables:
                rationale["__enable_bound__"] = (
                    f"enable-closure stopped at max_enables={cfg.max_enables} "
                    f"({len(enabled_extra)} already enabled); "
                    f"{len(additions)} more candidate(s) remained: "
                    + ", ".join(name for name, _ in additions)
                )
                return ordered, report

            for name, key in additions:
                working.append(by_name[name])
                enabled_extra.append(name)
                rationale[name] = (
                    f"enabled: defines {key}, which was referenced but undefined. "
                    "Enabling adds content where disabling the referencing mod "
                    "would have removed it."
                )

    ordered, report = enable_closure()

    while True:
        if report.is_clean:
            return finalize(ordered)

        culprits = {d.provider for d in report.fatal}
        eligible = [m for m in working
                    if m.name in culprits and m.name not in cfg.anchors]

        # priority() sets the WALK order (worst first, same "taste" ranking
        # as always); the residual is what decides ELIGIBILITY. A candidate
        # is only accepted if removing it strictly reduces len(report.fatal)
        # -- disabling a mod does not just delete its own dangling
        # reference, it also deletes every definition it supplied, which can
        # re-open references other mods were relying on. A removal that
        # trades those away for fewer gained than lost (or even a wash) is
        # not a repair.
        elig_diags = [report.per_mod[m.name] for m in eligible]
        ranked = sorted(
            eligible,
            key=lambda m: (priority(m, report.per_mod[m.name], cfg, elig_diags), m.name),
        )
        current_fatal = len(report.fatal)

        victim = None
        for candidate in ranked:
            trial = [m for m in working if m.name != candidate.name]
            _, trial_report = assess(trial)
            if len(trial_report.fatal) < current_fatal:
                victim = candidate
                break

        if victim is None:
            rationale["__unresolved__"] = (
                "No eligible non-anchor removal reduces the fatal-reference count -- "
                "every disable candidate is either anchor-protected or trades away at "
                "least as many resolved references as it removes dangling ones, so "
                "nothing is disabled. Offending: "
                + ", ".join(sorted({f"{d.provider}:{d.key}" for d in report.fatal}))
            )
            return finalize(ordered)

        keys = sorted({d.key for d in report.fatal if d.provider == victim.name})
        rationale[victim.name] = (
            "disabled: provides files with undefined technology references "
            + ", ".join(keys)
        )
        disabled.append(victim.name)
        never_enable.add(victim.name)
        working = [m for m in working if m.name != victim.name]

        ordered, report = enable_closure()
