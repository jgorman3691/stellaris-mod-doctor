from smd.config import Config
from smd.model import Mod
from smd.diagnose import diagnose, major_of
from smd.overlay import VANILLA

CFG = Config(user_dir=".", game_dir=".", playset_id="x", game_version="4.4.6",
             anchors=frozenset(), fatal_fields=("prerequisites",),
             fatal_scalar_fields=("has_technology", "technology"))


class FakeOverlay:
    def __init__(self, files):
        self._f = files
        self.tree = {k: (v[0], None) for k, v in files.items()}
        self.nuked = {}
        self.providers = {}

    def read(self, rel):
        return self._f[rel][1]

    def winner(self, rel):
        return self._f[rel][0]


def mk(name, **kw):
    base = dict(mod_id=name, descriptor=f"mod/{name}.mod", name=name, path="/tmp",
                archive=None, supported_version="v4.4.*", dependencies=(),
                replace_paths=(), tags=(), position=0, enabled=True)
    base.update(kw)
    return Mod(**base)


def test_major_of_handles_the_live_version_string_forms():
    assert major_of("v4.4.*") == 4
    assert major_of("4.4.*") == 4
    assert major_of("v4.*.*") == 4
    assert major_of("3.0.*") == 3
    assert major_of("2.8.1") == 2
    assert major_of("v3.14.*") == 3
    assert major_of(None) is None


def test_undefined_prerequisite_is_fatal():
    ov = FakeOverlay({"common/b/b.txt": ("ModB", "x = { prerequisites = { tech_ghost } }\n")})
    rep = diagnose(ov, [mk("ModB")], CFG)
    assert len(rep.fatal) == 1
    assert rep.fatal[0].key == "tech_ghost"
    assert rep.fatal[0].provider == "ModB"
    assert not rep.is_clean


def test_defined_prerequisite_is_not_fatal():
    ov = FakeOverlay({
        "common/technology/t.txt": ("ModA", "tech_real = {}\n"),
        "common/b/b.txt": ("ModB", "x = { prerequisites = { tech_real } }\n"),
    })
    rep = diagnose(ov, [mk("ModA"), mk("ModB")], CFG)
    assert rep.fatal == ()
    assert rep.is_clean


def test_definitions_from_any_mod_satisfy_references_from_any_other():
    """The merged tree is flat; provenance does not restrict resolution."""
    ov = FakeOverlay({
        "common/z/z.txt": ("ModZ", "tech_real = {}\n"),
        "common/a/a.txt": ("ModA", "x = { prerequisites = { tech_real } }\n"),
    })
    assert diagnose(ov, [mk("ModA"), mk("ModZ")], CFG).is_clean


def test_fatal_is_attributed_to_the_winning_provider_not_the_definer():
    ov = FakeOverlay({"common/b/b.txt": ("Expanded Starbases",
                                         "x = { prerequisites = { tech_agrarian_goods } }\n")})
    rep = diagnose(ov, [mk("Expanded Starbases")], CFG)
    assert rep.fatal[0].provider == "Expanded Starbases"


def test_stale_version_flagged_for_pre_4_mods():
    ov = FakeOverlay({})
    rep = diagnose(ov, [mk("Old", supported_version="3.0.*")], CFG)
    assert rep.per_mod["Old"].stale_version is True


def test_current_version_mod_not_flagged_stale():
    ov = FakeOverlay({})
    rep = diagnose(ov, [mk("New", supported_version="v4.4.*")], CFG)
    assert rep.per_mod["New"].stale_version is False


def test_missing_supported_version_is_not_flagged_stale():
    """Absent is unknown, not old. Do not punish on absence of evidence."""
    ov = FakeOverlay({})
    rep = diagnose(ov, [mk("Unknown", supported_version=None)], CFG)
    assert rep.per_mod["Unknown"].stale_version is False


def test_stale_patch_when_no_dependency_resolves():
    """Live case: UIOD Multi-Patcher depends on Giga (3.13)/(3.14); only (4.4) exists."""
    ov = FakeOverlay({})
    mods = [mk("Patch", dependencies=("Giga (3.13)", "Giga (3.14)")),
            mk("Giga (4.4)")]
    rep = diagnose(ov, mods, CFG)
    assert rep.per_mod["Patch"].stale_patch is True


def test_not_stale_patch_when_any_dependency_resolves():
    ov = FakeOverlay({})
    mods = [mk("Patch", dependencies=("Missing Mod", "Giga (4.4)")), mk("Giga (4.4)")]
    rep = diagnose(ov, mods, CFG)
    assert rep.per_mod["Patch"].stale_patch is False


def test_no_dependencies_means_not_a_stale_patch():
    ov = FakeOverlay({})
    rep = diagnose(ov, [mk("Standalone")], CFG)
    assert rep.per_mod["Standalone"].stale_patch is False


def test_dependent_count_counts_mods_naming_this_one():
    ov = FakeOverlay({})
    mods = [mk("UIOD"), mk("P1", dependencies=("UIOD",)), mk("P2", dependencies=("UIOD",))]
    rep = diagnose(ov, mods, CFG)
    assert rep.per_mod["UIOD"].dependent_count == 2


def test_files_added_counts_paths_the_mod_introduced():
    ov = FakeOverlay({"common/a/a.txt": ("ModA", "tech_x = {}\n")})
    ov.providers = {"common/a/a.txt": ["ModA"]}
    rep = diagnose(ov, [mk("ModA")], CFG)
    assert rep.per_mod["ModA"].files_added == 1
    assert rep.per_mod["ModA"].overrides_vanilla == 0


def test_overriding_vanilla_is_counted_separately_from_adding():
    """The signal that separates a replacement mod from an additive one."""
    ov = FakeOverlay({"common/a/a.txt": ("ModA", "tech_x = {}\n")})
    ov.providers = {"common/a/a.txt": [VANILLA, "ModA"]}
    rep = diagnose(ov, [mk("ModA")], CFG)
    assert rep.per_mod["ModA"].overrides_vanilla == 1
    assert rep.per_mod["ModA"].files_added == 0


def test_overriding_another_mod_is_counted_separately_from_vanilla():
    ov = FakeOverlay({"common/a/a.txt": ("ModB", "tech_x = {}\n")})
    ov.providers = {"common/a/a.txt": [VANILLA, "ModA", "ModB"]}
    rep = diagnose(ov, [mk("ModA"), mk("ModB")], CFG)
    assert rep.per_mod["ModB"].overrides_mod == 1
    assert rep.per_mod["ModB"].overrides_vanilla == 0
    assert rep.per_mod["ModA"].overrides_vanilla == 1


def test_replace_path_count_and_load_position_are_recorded():
    ov = FakeOverlay({})
    ov.providers = {}
    mods = [mk("First"), mk("Second", replace_paths=("common/technology",))]
    rep = diagnose(ov, mods, CFG)
    assert rep.per_mod["First"].load_position == 0
    assert rep.per_mod["Second"].load_position == 1
    assert rep.per_mod["Second"].replace_path_count == 1
    assert rep.per_mod["First"].replace_path_count == 0


# --- provides_resolved --------------------------------------------------------

def test_provides_resolved_credits_the_definer_not_the_referencer():
    ov = FakeOverlay({
        "common/technology/t.txt": ("A", "tech_x = {}\n"),
        "common/b/b.txt": ("B", "x = { prerequisites = { tech_x } }\n"),
    })
    rep = diagnose(ov, [mk("A"), mk("B")], CFG)
    assert rep.per_mod["A"].provides_resolved == 1
    assert rep.per_mod["B"].provides_resolved == 0


def test_provides_resolved_ignores_self_references():
    """A mod that both defines and references the same key supplies nothing
    to anyone else -- it must not inflate its own score."""
    ov = FakeOverlay({
        "common/technology/t.txt": ("A", "tech_x = {}\n"
                                          "y = { prerequisites = { tech_x } }\n"),
    })
    rep = diagnose(ov, [mk("A")], CFG)
    assert rep.per_mod["A"].provides_resolved == 0


def test_unresolved_references_credit_nobody():
    ov = FakeOverlay({"common/b/b.txt": ("B", "x = { prerequisites = { tech_ghost } }\n")})
    rep = diagnose(ov, [mk("B")], CFG)
    assert rep.per_mod["B"].provides_resolved == 0


def test_provides_resolved_counts_every_satisfied_reference():
    ov = FakeOverlay({
        "common/technology/t.txt": ("A", "tech_x = {}\n"),
        "common/b/b.txt": ("B", "x = { prerequisites = { tech_x } }\n"),
        "common/c/c.txt": ("C", "y = { prerequisites = { tech_x } }\n"),
    })
    rep = diagnose(ov, [mk("A"), mk("B"), mk("C")], CFG)
    assert rep.per_mod["A"].provides_resolved == 2
