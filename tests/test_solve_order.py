from smd.config import Config
from smd.model import Mod
from smd.solve import topo_sort

CFG = Config(user_dir=".", game_dir=".", playset_id="x", game_version="4.4.6",
             anchors=frozenset({"Anchor"}), fatal_fields=("prerequisites",),
             fatal_scalar_fields=("technology",))


def mk(name, deps=(), position=0):
    return Mod(mod_id=name, descriptor=f"mod/{name}.mod", name=name, path="/tmp",
               archive=None, supported_version="v4.4.*", dependencies=deps,
               replace_paths=(), tags=(), position=position, enabled=True)


def names(mods):
    return [m.name for m in mods]


def test_dependency_loads_before_dependent():
    out = names(topo_sort([mk("Patch", deps=("Base",)), mk("Base")], CFG))
    assert out.index("Base") < out.index("Patch")


def test_unresolvable_dependency_is_ignored_not_an_error():
    """Live data: patches name mods that are not installed. Must not raise."""
    out = names(topo_sort([mk("Patch", deps=("Nonexistent Mod",)), mk("Base")], CFG))
    assert set(out) == {"Patch", "Base"}


def test_transitive_chain_is_respected():
    mods = [mk("C", deps=("B",)), mk("B", deps=("A",)), mk("A")]
    out = names(topo_sort(mods, CFG))
    assert out.index("A") < out.index("B") < out.index("C")


def test_output_is_deterministic_across_input_orderings():
    a = topo_sort([mk("X"), mk("Y"), mk("Z")], CFG)
    b = topo_sort([mk("Z"), mk("Y"), mk("X")], CFG)
    assert names(a) == names(b)


def test_every_input_mod_appears_exactly_once():
    mods = [mk("A"), mk("B", deps=("A",)), mk("C", deps=("A", "B"))]
    out = names(topo_sort(mods, CFG))
    assert sorted(out) == ["A", "B", "C"]


def test_cycle_does_not_hang_and_returns_all_mods():
    mods = [mk("A", deps=("B",)), mk("B", deps=("A",))]
    out = names(topo_sort(mods, CFG))
    assert sorted(out) == ["A", "B"]


def test_anchor_ordering_still_obeys_its_own_dependencies():
    """Anchors are protected from removal, not exempt from ordering."""
    mods = [mk("Anchor", deps=("Lib",)), mk("Lib")]
    out = names(topo_sort(mods, CFG))
    assert out.index("Lib") < out.index("Anchor")
