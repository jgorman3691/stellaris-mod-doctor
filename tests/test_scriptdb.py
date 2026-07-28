# tests/test_scriptdb.py
from smd.config import Config
from smd.scriptdb import strip_comments, scan_definitions, scan_references


CFG = Config(user_dir=".", game_dir=".", playset_id="x", game_version="4.4.6",
             anchors=frozenset(), fatal_fields=("prerequisites",),
             fatal_scalar_fields=("has_technology", "technology"))


class FakeOverlay:
    """Minimal Overlay stand-in: relpath -> (provider, content)."""
    def __init__(self, files):
        self._f = files
        self.tree = {k: (v[0], None) for k, v in files.items()}

    def read(self, rel):
        return self._f[rel][1]

    def winner(self, rel):
        return self._f[rel][0]


def test_strip_comments_removes_hash_to_end_of_line():
    assert strip_comments("a = 1 # note\nb = 2\n") == "a = 1 \nb = 2\n"


def test_strip_comments_preserves_hash_inside_quotes():
    assert strip_comments('key = "a#b" # real\n') == 'key = "a#b" \n'


def test_definitions_found_at_brace_depth_zero():
    ov = FakeOverlay({"common/technology/t.txt": ("ModA", "tech_a = {\n  cost = 1\n}\n")})
    assert scan_definitions(ov) == {"tech_a": "ModA"}


def test_nested_keys_are_not_definitions():
    """`cost` is inside tech_a's braces and must not register as a top-level key."""
    ov = FakeOverlay({"common/technology/t.txt": (
        "ModA", "tech_a = {\n  prereq = {\n    inner = {}\n  }\n}\n")})
    assert scan_definitions(ov) == {"tech_a": "ModA"}


def test_commented_out_definition_is_not_counted():
    ov = FakeOverlay({"common/technology/t.txt": ("ModA", "# tech_ghost = {}\ntech_a = {}\n")})
    assert scan_definitions(ov) == {"tech_a": "ModA"}


def test_references_from_prerequisites_block():
    ov = FakeOverlay({"common/buildings/b.txt": (
        "ModB", "bld_x = {\n  prerequisites = { tech_alpha tech_beta }\n}\n")})
    refs = scan_references(ov, CFG)
    keys = {r[0] for r in refs}
    assert keys == {"tech_alpha", "tech_beta"}
    assert all(r[2] == "ModB" and r[3] == "prerequisites" for r in refs)


def test_references_from_quoted_prerequisites():
    ov = FakeOverlay({"common/buildings/b.txt": (
        "ModB", 'bld_x = {\n  prerequisites = { "tech_alpha" }\n}\n')})
    assert {r[0] for r in scan_references(ov, CFG)} == {"tech_alpha"}


def test_references_from_scalar_technology_field():
    ov = FakeOverlay({"common/x/x.txt": ("ModC", "thing = {\n  technology = tech_gamma\n}\n")})
    refs = scan_references(ov, CFG)
    assert refs[0][0] == "tech_gamma"
    assert refs[0][3] == "technology"


def test_multiline_prerequisites_block():
    ov = FakeOverlay({"common/b/b.txt": (
        "ModD", "x = {\n prerequisites = {\n   tech_a\n   tech_b\n }\n}\n")})
    assert {r[0] for r in scan_references(ov, CFG)} == {"tech_a", "tech_b"}


def test_commented_reference_is_ignored():
    ov = FakeOverlay({"common/b/b.txt": (
        "ModE", "x = {\n prerequisites = { tech_a } # prerequisites = { tech_ghost }\n}\n")})
    assert {r[0] for r in scan_references(ov, CFG)} == {"tech_a"}


def test_nested_braces_do_not_leak_trigger_syntax_as_tech_keys():
    """Lazy `{(.*?)}` truncates at the first `}` and emits OR/has_technology/yes."""
    ov = FakeOverlay({"common/b/b.txt": (
        "ModB", "x = {\n prerequisites = { OR = { has_technology = tech_a } }\n}\n")})
    assert {r[0] for r in scan_references(ov, CFG)} == {"tech_a"}


def test_has_technology_scalar_is_captured():
    """The construct that actually crashes the live game."""
    ov = FakeOverlay({"common/b/b.txt": (
        "ModB", "x = { potential = { has_technology = tech_agrarian_goods } }\n")})
    refs = scan_references(ov, CFG)
    assert ("tech_agrarian_goods", "common/b/b.txt", "ModB", "has_technology") in refs


def test_inline_script_parameters_are_not_treated_as_keys():
    ov = FakeOverlay({"common/b/b.txt": (
        "ModB", "x = { prerequisites = { $PREREQUISITES$ tech_real } }\n")})
    assert {r[0] for r in scan_references(ov, CFG)} == {"tech_real"}


def test_inline_scripts_directory_is_skipped_entirely():
    ov = FakeOverlay({"common/inline_scripts/t.txt": (
        "ModB", "x = { prerequisites = { tech_template_$TIER$ } }\n")})
    assert scan_references(ov, CFG) == []
    assert scan_definitions(ov) == {}


def test_boolean_literals_are_not_tech_keys():
    ov = FakeOverlay({"common/b/b.txt": (
        "ModB", "x = { prerequisites = { always = yes tech_a } }\n")})
    assert {r[0] for r in scan_references(ov, CFG)} == {"tech_a"}
