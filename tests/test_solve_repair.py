import pytest
from dataclasses import replace

from smd.config import Config
from smd.model import Mod, Diagnosis, DanglingRef
from smd.solve import repair, priority


def mk(tmp, name, files, deps=(), supported="v4.4.*"):
    root = tmp / name.replace(" ", "_")
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    root.mkdir(parents=True, exist_ok=True)
    return Mod(mod_id=name, descriptor=f"mod/{name}.mod", name=name, path=str(root),
               archive=None, supported_version=supported, dependencies=deps,
               replace_paths=(), tags=(), position=0, enabled=True)


def cfg_for(tmp, anchors=frozenset(), weights=None, max_enables=25):
    game = tmp / "game"
    game.mkdir(exist_ok=True)
    return Config(user_dir=tmp, game_dir=game, playset_id="x", game_version="4.4.6",
                  anchors=anchors, fatal_fields=("prerequisites",),
                  fatal_scalar_fields=("technology",),
                  weights=weights if weights is not None else {},
                  max_enables=max_enables)


def test_clean_playset_disables_nothing(tmp_path):
    cfg = cfg_for(tmp_path)
    mods = [mk(tmp_path, "A", {"common/technology/t.txt": "tech_a = {}\n"}),
            mk(tmp_path, "B", {"common/b/b.txt": "x = { prerequisites = { tech_a } }\n"})]
    plan = repair(mods, cfg)
    assert plan.disabled == ()
    assert set(plan.order) == {"A", "B"}


def test_mod_with_fatal_reference_is_disabled(tmp_path):
    cfg = cfg_for(tmp_path)
    mods = [mk(tmp_path, "Good", {"common/technology/t.txt": "tech_a = {}\n"}),
            mk(tmp_path, "Bad", {"common/b/b.txt": "x = { prerequisites = { tech_ghost } }\n"})]
    plan = repair(mods, cfg)
    assert plan.disabled == ("Bad",)
    assert "Good" in plan.order
    assert "Bad" not in plan.order


def test_anchor_is_never_disabled(tmp_path):
    cfg = cfg_for(tmp_path, anchors=frozenset({"Anchor"}))
    mods = [mk(tmp_path, "Anchor",
               {"common/b/b.txt": "x = { prerequisites = { tech_ghost } }\n"})]
    plan = repair(mods, cfg)
    assert plan.disabled == ()
    assert "Anchor" in plan.order
    assert "anchor" in plan.rationale.get("__unresolved__", "").lower()


def test_repair_terminates_and_converges(tmp_path):
    """After repair, re-diagnosing the surviving set must yield zero fatal."""
    from smd.overlay import build_overlay
    from smd.diagnose import diagnose
    cfg = cfg_for(tmp_path)
    mods = [mk(tmp_path, "B1", {"common/b/b1.txt": "x = { prerequisites = { g1 } }\n"}),
            mk(tmp_path, "B2", {"common/b/b2.txt": "y = { prerequisites = { g2 } }\n"}),
            mk(tmp_path, "OK", {"common/technology/t.txt": "tech_a = {}\n"})]
    plan = repair(mods, cfg)
    survivors = [m for m in mods if m.name in plan.order]
    rep = diagnose(build_overlay(survivors, cfg.game_dir), survivors, cfg)
    assert rep.is_clean
    assert sorted(plan.disabled) == ["B1", "B2"]


def test_rationale_names_the_offending_key(tmp_path):
    cfg = cfg_for(tmp_path)
    mods = [mk(tmp_path, "Bad", {"common/b/b.txt": "x = { prerequisites = { tech_ghost } }\n"})]
    plan = repair(mods, cfg)
    assert "tech_ghost" in plan.rationale["Bad"]


def test_priority_is_generic_and_returns_a_number(tmp_path):
    """priority() is now generic code reading weights over normalized signals."""
    m = Mod(mod_id="i", descriptor="d", name="n", path="/tmp", archive=None,
            supported_version="v4.4.*", dependencies=(), replace_paths=(),
            tags=(), position=0, enabled=True)
    d = Diagnosis(mod_name="n")
    cfg = cfg_for(tmp_path, weights={"files_added": 1.0, "fatal_count": -1.0})
    assert isinstance(priority(m, d, cfg, [d]), (int, float))


def test_enabling_is_preferred_over_disabling(tmp_path):
    """The live case: a disabled mod defines the key a live mod references.
    Enabling adds content; disabling removes it. Enabling must win."""
    cfg = cfg_for(tmp_path)
    referencer = mk(tmp_path, "Referencer",
                    {"common/b/b.txt": "x = { prerequisites = { tech_x } }\n"})
    definer = mk(tmp_path, "Definer", {"common/technology/t.txt": "tech_x = {}\n"})
    definer = replace(definer, enabled=False)
    plan = repair([referencer, definer], cfg)
    assert plan.enabled == ("Definer",)
    assert plan.disabled == ()
    assert "Definer" in plan.order


def test_enable_that_locally_worsens_is_still_taken_by_the_closure(tmp_path):
    """REWRITTEN for 11D, then again for the alternation follow-on. The
    revert-if-worse guard is gone: a candidate that fixes one key but drags
    in new undefined ones is still enabled by the closure -- traversing a
    locally-worse state is the point (`__rejected_enable__`/"did not reduce"
    no longer exists). Nothing else in the library supplies the new key, so
    the alternation eventually disables `Definer` again, and since it started
    disabled, that nets to NO CHANGE: `Definer` ends up in NEITHER
    plan.enabled NOR plan.disabled. `Referencer` -- which started enabled and
    has no other way to get tech_x -- is the one that ends up genuinely
    disabled."""
    cfg = cfg_for(tmp_path)
    referencer = mk(tmp_path, "Referencer",
                    {"common/b/b.txt": "x = { prerequisites = { tech_x } }\n"})
    # Defines tech_x but drags in a NEW undefined key nothing else supplies.
    definer = mk(tmp_path, "Definer",
                 {"common/technology/t.txt": "tech_x = {}\n",
                  "common/c/c.txt": "y = { prerequisites = { tech_worse tech_worse2 } }\n"})
    definer = replace(definer, enabled=False)
    plan = repair([referencer, definer], cfg)
    assert "Definer" not in plan.enabled
    assert "Definer" not in plan.disabled
    assert "Definer" in plan.rationale, "the attempt is still recorded"
    assert plan.disabled == ("Referencer",)
    assert set(plan.enabled) & set(plan.disabled) == set()


def test_disabled_mods_are_not_merged_into_the_working_set(tmp_path):
    """repair() derives its working set from .enabled; a disabled mod must not
    contribute files unless the loop deliberately enables it."""
    cfg = cfg_for(tmp_path)
    live = mk(tmp_path, "Live", {"common/technology/a.txt": "tech_a = {}\n"})
    off = mk(tmp_path, "Off", {"common/b/b.txt": "x = { prerequisites = { tech_ghost } }\n"})
    off = replace(off, enabled=False)
    plan = repair([live, off], cfg)
    assert plan.disabled == (), "the disabled mod's broken reference must not be seen"
    assert plan.enabled == ()
    assert set(plan.order) == {"Live"}


# --- priority(): normalization and weight semantics --------------------------

def _diag(name, **kw):
    return Diagnosis(mod_name=name, **kw)


def test_unknown_weight_key_raises(tmp_path):
    m = Mod(mod_id="i", descriptor="d", name="n", path="/tmp", archive=None,
            supported_version="v4.4.*", dependencies=(), replace_paths=(),
            tags=(), position=0, enabled=True)
    d = _diag("n")
    cfg = cfg_for(tmp_path, weights={"not_a_real_signal": 1.0})
    with pytest.raises(ValueError):
        priority(m, d, cfg, [d])


def test_candidates_differing_only_in_files_added_rank_by_it(tmp_path):
    m_lo = Mod(mod_id="lo", descriptor="d", name="Lo", path="/tmp", archive=None,
               supported_version="v4.4.*", dependencies=(), replace_paths=(),
               tags=(), position=0, enabled=True)
    m_hi = Mod(mod_id="hi", descriptor="d", name="Hi", path="/tmp", archive=None,
               supported_version="v4.4.*", dependencies=(), replace_paths=(),
               tags=(), position=0, enabled=True)
    d_lo = _diag("Lo", files_added=1)
    d_hi = _diag("Hi", files_added=100)
    pop = [d_lo, d_hi]

    cfg = cfg_for(tmp_path, weights={"files_added": 1.0})
    p_lo = priority(m_lo, d_lo, cfg, pop)
    p_hi = priority(m_hi, d_hi, cfg, pop)
    assert p_hi > p_lo

    cfg_zero = cfg_for(tmp_path, weights={"files_added": 0.0})
    assert priority(m_lo, d_lo, cfg_zero, pop) == priority(m_hi, d_hi, cfg_zero, pop)

    cfg_neg = cfg_for(tmp_path, weights={"files_added": -1.0})
    p_lo_neg = priority(m_lo, d_lo, cfg_neg, pop)
    p_hi_neg = priority(m_hi, d_hi, cfg_neg, pop)
    assert p_hi_neg < p_lo_neg, "flipping the weight's sign must reverse the order"


def test_single_candidate_population_no_div_by_zero(tmp_path):
    m = Mod(mod_id="i", descriptor="d", name="Solo", path="/tmp", archive=None,
            supported_version="v4.4.*", dependencies=(), replace_paths=(),
            tags=(), position=0, enabled=True)
    d = _diag("Solo", files_added=42, overrides_vanilla=3, overrides_mod=2,
              replace_path_count=1, dependent_count=2, provides_resolved=5)
    cfg = cfg_for(tmp_path, weights={
        "override_ratio": -3.0, "files_added": 1.0, "dependent_count": 1.5,
        "fatal_count": -1.0, "stale_version": -2.0, "stale_patch": -2.0,
        "overrides_vanilla": 0.0, "overrides_mod": 0.0, "replace_path_count": -1.0,
        "provides_resolved": 3.0,
    })
    score = priority(m, d, cfg, [d])
    assert score == 0.0
    assert isinstance(score, float)


def test_a_net_provider_outranks_a_net_consumer(tmp_path):
    """The 11D follow-on's motivating case: a mod that carries one fatal
    reference but satisfies several for others (the Expanded Governments
    shape) must outrank a mod that carries FEWER fatal references and
    satisfies none. On fatal_count alone the consumer would win (0 < 1);
    provides_resolved is what flips it. Constructed so the assertion
    genuinely fails if provides_resolved is dropped from the weights."""
    provider = Mod(mod_id="p", descriptor="d", name="Provider", path="/tmp", archive=None,
                   supported_version="v4.4.*", dependencies=(), replace_paths=(),
                   tags=(), position=0, enabled=True)
    consumer = Mod(mod_id="c", descriptor="d", name="Consumer", path="/tmp", archive=None,
                   supported_version="v4.4.*", dependencies=(), replace_paths=(),
                   tags=(), position=0, enabled=True)
    one_fatal = (DanglingRef(key="k1", file="common/x/x.txt", provider="Provider",
                              field="prerequisites"),)
    d_provider = _diag("Provider", fatal=one_fatal, provides_resolved=5)
    d_consumer = _diag("Consumer", fatal=(), provides_resolved=0)
    pop = [d_provider, d_consumer]

    cfg = cfg_for(tmp_path, weights={"fatal_count": -1.0, "provides_resolved": 3.0})
    assert priority(provider, d_provider, cfg, pop) > priority(consumer, d_consumer, cfg, pop)

    # Same diagnoses, provides_resolved dropped from the weights: the
    # ranking flips back to what fatal_count alone would say.
    cfg_without = cfg_for(tmp_path, weights={"fatal_count": -1.0})
    assert priority(provider, d_provider, cfg_without, pop) < priority(consumer, d_consumer, cfg_without, pop)


def test_closure_traverses_locally_worse_state(tmp_path):
    """The 11D motivating case, minimized: A references k1. Enabling B defines
    k1 but references k2 and k3 -- a strictly worse fatal count than before B
    was enabled. Enabling C defines both k2 and k3. A one-step greedy guard
    would have rejected B (fatal count went up); the closure must enable both
    B and C, and disable nothing."""
    cfg = cfg_for(tmp_path)
    a = mk(tmp_path, "A", {"common/b/b.txt": "x = { prerequisites = { k1 } }\n"})
    b = mk(tmp_path, "B",
           {"common/technology/b.txt": "k1 = {}\n",
            "common/c/c.txt": "y = { prerequisites = { k2 k3 } }\n"})
    b = replace(b, enabled=False)
    c = mk(tmp_path, "C", {"common/technology/c.txt": "k2 = {}\nk3 = {}\n"})
    c = replace(c, enabled=False)

    plan = repair([a, b, c], cfg)
    assert sorted(plan.enabled) == ["B", "C"]
    assert plan.disabled == ()


def test_closure_terminates_and_leaves_remainder_for_phase_two(tmp_path):
    """No mod in the library defines the missing key, so the closure adds
    nothing in round 1 and phase 2's disable loop handles it -- same outcome
    as before 11D for the case with no enable candidate at all."""
    cfg = cfg_for(tmp_path)
    mods = [mk(tmp_path, "Good", {"common/technology/t.txt": "tech_a = {}\n"}),
            mk(tmp_path, "Bad", {"common/b/b.txt": "x = { prerequisites = { tech_ghost } }\n"})]
    plan = repair(mods, cfg)
    assert plan.enabled == ()
    assert plan.disabled == ("Bad",)


def test_max_enables_stops_the_closure_and_records_the_bound(tmp_path):
    """A chain of three enable-worthy candidates (B -> C -> D) with
    max_enables=2: the closure enables B then C, and when D would push the
    total to 3 it stops instead, recording __enable_bound__ rather than
    silently enabling half the library."""
    cfg = cfg_for(tmp_path, max_enables=2)

    a = mk(tmp_path, "A", {"common/b/b.txt": "x = { prerequisites = { k1 } }\n"})
    b = mk(tmp_path, "B",
           {"common/technology/b.txt": "k1 = {}\n",
            "common/c/c.txt": "y = { prerequisites = { k2 } }\n"})
    b = replace(b, enabled=False)
    c = mk(tmp_path, "C",
           {"common/technology/c.txt": "k2 = {}\n",
            "common/d/d.txt": "z = { prerequisites = { k3 } }\n"})
    c = replace(c, enabled=False)
    d = mk(tmp_path, "D", {"common/technology/d.txt": "k3 = {}\n"})
    d = replace(d, enabled=False)

    plan = repair([a, b, c, d], cfg)
    assert "D" not in plan.enabled
    assert "D" not in plan.disabled, "D was never a candidate that got applied at all"
    assert "__enable_bound__" in plan.rationale
    assert "2" in plan.rationale["__enable_bound__"]
    # B and C were attempted (the bound blocked D, not them) -- the attempt
    # is on record. Once D is out of reach, C's own residual key (k3) is
    # unresolvable, but removing C would just trade it for B's k2 (which C
    # itself supplies) becoming dangling again -- a wash, not a strict
    # reduction, so the disable law refuses it and B/C both survive.
    assert "B" in plan.rationale and "C" in plan.rationale
    assert set(plan.enabled) & set(plan.disabled) == set()


# --- alternation to a joint fixpoint (11D follow-on) --------------------------

def test_disabling_reopens_keys_and_the_closure_re_runs(tmp_path):
    """Disabling a mod removes every arrow through it, which can re-open a
    resolved key and make a different disabled mod newly worth enabling. A
    single non-alternating pass cannot see this. A references k1. X defines
    k1 but also carries TWO unresolvable references (k_bad1, k_bad2 --
    nothing supplies either), so removing X is a strict improvement (2
    dangling -> 1, once k1 reopens) and the disable law accepts it. Z is a
    second, clean definer of k1 that the closure only reaches AFTER X is
    disabled and k1 re-opens. Without re-running the closure, A would be
    left broken (or sacrificed) even though a perfectly good supplier (Z)
    was sitting right there, disabled, the whole time."""
    cfg = cfg_for(tmp_path)
    a = mk(tmp_path, "A", {"common/b/b.txt": "x = { prerequisites = { k1 } }\n"})
    x = mk(tmp_path, "X",
           {"common/technology/x.txt": "k1 = {}\n",
            "common/c/c.txt": "y = { prerequisites = { k_bad1 k_bad2 } }\n"})
    x = replace(x, enabled=False)
    z = mk(tmp_path, "Z", {"common/technology/z.txt": "k1 = {}\n"})
    z = replace(z, enabled=False)

    plan = repair([a, x, z], cfg)
    assert "Z" in plan.enabled, "the re-run closure must discover Z once X reopens k1"
    assert plan.disabled == (), "A must survive -- Z rescues it, it never needed sacrificing"
    assert "X" not in plan.enabled and "X" not in plan.disabled, (
        "X was validly disabled (2 dangling -> 1 is a strict improvement) but it "
        "started disabled, so that nets to unchanged from its original state"
    )


def test_a_mod_disabled_by_phase_two_is_never_re_enabled(tmp_path):
    """never_enable is the monotone quantity that makes alternation
    terminate. X is the ONLY mod in the whole library that defines k1, and
    the single live mod A needs it. X also carries TWO of its own
    unresolvable references, so disabling X is a strict improvement (2
    dangling -> 1, once A's k1 reopens) and it gets validly disabled. Once
    excluded via never_enable, A's k1 need can never be met again -- not
    because the algorithm forgot X exists, but because it is structurally
    barred from reconsidering it -- so A itself is sacrificed next instead
    of X being resurrected. (If X were ever re-added, this run would
    oscillate forever; the test completing at all is part of the proof.)"""
    cfg = cfg_for(tmp_path)
    a = mk(tmp_path, "A", {"common/a/a.txt": "p = { prerequisites = { k1 } }\n"})
    x = mk(tmp_path, "X",
           {"common/technology/x.txt": "k1 = {}\n",
            "common/c/c.txt": "y = { prerequisites = { k_bad1 k_bad2 } }\n"})
    x = replace(x, enabled=False)

    plan = repair([a, x], cfg)
    assert "X" not in plan.enabled
    assert "X" not in plan.disabled, "X started disabled -- validly disabled nets to unchanged"
    assert plan.disabled == ("A",), (
        "with X permanently excluded once disabled, A is sacrificed instead of X returning"
    )


def test_alternation_reaches_a_joint_fixpoint_not_a_contradictory_plan(tmp_path):
    """The regression that motivated this whole change: no mod may appear in
    BOTH plan.enabled and plan.disabled. Reuses the Definer/Referencer shape
    that, under earlier code, produced exactly that contradiction (Definer
    enabled by the closure, then disabled again for its own unresolvable
    residual key). Under the current disable law, removing Definer here is
    only a lateral trade (1 dangling for 1 different dangling), not a strict
    improvement, so it is refused and Definer simply survives -- a different
    route to the same non-contradictory guarantee."""
    cfg = cfg_for(tmp_path)
    referencer = mk(tmp_path, "Referencer",
                    {"common/b/b.txt": "x = { prerequisites = { tech_x } }\n"})
    definer = mk(tmp_path, "Definer",
                 {"common/technology/t.txt": "tech_x = {}\n",
                  "common/c/c.txt": "y = { prerequisites = { tech_worse } }\n"})
    definer = replace(definer, enabled=False)

    plan = repair([referencer, definer], cfg)
    assert set(plan.enabled) & set(plan.disabled) == set()


# --- disable must strictly reduce the residual (11D final round) -------------

def test_a_disable_that_would_increase_the_residual_is_refused(tmp_path):
    """The live case: Expanded Governments carries 1 dangling key and supplies 4
    references for another mod. Removing it is net +3. It must survive."""
    cfg = cfg_for(tmp_path)
    consumer = mk(tmp_path, "Consumer", {
        "common/b/b.txt": (
            "x = { prerequisites = { k_a } }\n"
            "y = { prerequisites = { k_b } }\n"
            "z = { prerequisites = { k_c } }\n"
            "w = { prerequisites = { k_d } }\n"
        ),
    })
    provider = mk(tmp_path, "Provider", {
        "common/technology/t.txt": "k_a = {}\nk_b = {}\nk_c = {}\nk_d = {}\n",
        "common/c/c.txt": "q = { prerequisites = { k_bad } }\n",
    })
    provider = replace(provider, enabled=False)

    plan = repair([consumer, provider], cfg)
    assert "Provider" in plan.enabled, "removing it would be net +3 -- it must survive"
    assert "Provider" not in plan.disabled
    assert "__unresolved__" in plan.rationale
    assert "k_bad" in plan.rationale["__unresolved__"]


def test_the_first_net_positive_candidate_in_priority_order_is_chosen(tmp_path):
    """priority() still decides the ORDER; the residual test decides
    ELIGIBILITY. AAA (alphabetically first, so tried first under the tied
    default weights) has the Expanded-Governments shape -- disabling it
    would be net negative, so it is skipped even though it is checked
    first. ZZZ, tried second, is a clean isolated dangling reference whose
    removal is unambiguously net positive, so it is the one accepted."""
    cfg = cfg_for(tmp_path)
    consumer = mk(tmp_path, "Consumer", {
        "common/b/b.txt": (
            "x = { prerequisites = { k_a } }\n"
            "y = { prerequisites = { k_b } }\n"
            "z = { prerequisites = { k_c } }\n"
            "w = { prerequisites = { k_d } }\n"
        ),
    })
    aaa = mk(tmp_path, "AAA", {
        "common/technology/t.txt": "k_a = {}\nk_b = {}\nk_c = {}\nk_d = {}\n",
        "common/c/c.txt": "q = { prerequisites = { k_bad } }\n",
    })
    aaa = replace(aaa, enabled=False)
    zzz = mk(tmp_path, "ZZZ", {"common/z/z.txt": "r = { prerequisites = { k2 } }\n"})

    plan = repair([consumer, aaa, zzz], cfg)
    assert "AAA" in plan.enabled, "AAA is checked first but rejected (net negative)"
    assert "AAA" not in plan.disabled
    assert plan.disabled == ("ZZZ",), "ZZZ is the first candidate that actually improves things"


def test_when_no_removal_improves_the_residual_nothing_is_disabled(tmp_path):
    """__unresolved__ must be recorded and plan.disabled must stay empty."""
    cfg = cfg_for(tmp_path)
    a = mk(tmp_path, "A", {"common/a/a.txt": "p = { prerequisites = { k1 } }\n"})
    a2 = mk(tmp_path, "A2", {"common/a2/a2.txt": "q = { prerequisites = { k1 } }\n"})
    provider = mk(tmp_path, "Provider", {
        "common/technology/t.txt": "k1 = {}\n",
        "common/c/c.txt": "y = { prerequisites = { k_bad } }\n",
    })
    provider = replace(provider, enabled=False)

    plan = repair([a, a2, provider], cfg)
    assert plan.disabled == (), "removing Provider would trade 1 dangling ref for 2"
    assert "__unresolved__" in plan.rationale
    assert "k_bad" in plan.rationale["__unresolved__"]


def test_degenerate_signal_contributes_zero_even_with_nonzero_weight(tmp_path):
    """Every candidate tied on a signal -> that signal must not sway the score."""
    m1 = Mod(mod_id="1", descriptor="d", name="A", path="/tmp", archive=None,
             supported_version="v4.4.*", dependencies=(), replace_paths=(),
             tags=(), position=0, enabled=True)
    m2 = Mod(mod_id="2", descriptor="d", name="B", path="/tmp", archive=None,
             supported_version="v4.4.*", dependencies=(), replace_paths=(),
             tags=(), position=0, enabled=True)
    d1 = _diag("A", stale_version=True)
    d2 = _diag("B", stale_version=True)
    cfg = cfg_for(tmp_path, weights={"stale_version": -2.0})
    assert priority(m1, d1, cfg, [d1, d2]) == 0.0
    assert priority(m2, d2, cfg, [d1, d2]) == 0.0
