import pytest
from dataclasses import replace

from smd.config import Config
from smd.model import Mod, Diagnosis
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
    """REWRITTEN for 11D: the revert-if-worse guard is gone. A candidate that
    fixes one key but drags in new undefined ones is still enabled by the
    closure -- traversing a locally-worse state is the point. Nothing else in
    the library supplies the new keys, so phase 2 ends up disabling the mod
    that introduced them, but `Definer` must still appear in plan.enabled:
    the closure attempted it."""
    cfg = cfg_for(tmp_path)
    referencer = mk(tmp_path, "Referencer",
                    {"common/b/b.txt": "x = { prerequisites = { tech_x } }\n"})
    # Defines tech_x but drags in a NEW undefined key nothing else supplies.
    definer = mk(tmp_path, "Definer",
                 {"common/technology/t.txt": "tech_x = {}\n",
                  "common/c/c.txt": "y = { prerequisites = { tech_worse tech_worse2 } }\n"})
    definer = replace(definer, enabled=False)
    plan = repair([referencer, definer], cfg)
    assert "Definer" in plan.enabled
    assert not any("did not reduce" in v for v in plan.rationale.values())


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
              replace_path_count=1, dependent_count=2)
    cfg = cfg_for(tmp_path, weights={
        "override_ratio": -3.0, "files_added": 1.0, "dependent_count": 1.5,
        "fatal_count": -1.0, "stale_version": -2.0, "stale_patch": -2.0,
        "overrides_vanilla": 0.0, "overrides_mod": 0.0, "replace_path_count": -1.0,
    })
    score = priority(m, d, cfg, [d])
    assert score == 0.0
    assert isinstance(score, float)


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
    assert "__enable_bound__" in plan.rationale
    assert "2" in plan.rationale["__enable_bound__"]
    assert "B" in plan.enabled and "C" in plan.enabled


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
