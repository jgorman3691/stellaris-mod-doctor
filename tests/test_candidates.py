from smd.model import Mod
from smd.candidates import find_enable_candidates


def mk(tmp, name, files, enabled):
    root = tmp / name.replace(" ", "_")
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    root.mkdir(parents=True, exist_ok=True)
    return Mod(mod_id=name, descriptor=f"mod/{name}.mod", name=name, path=str(root),
               archive=None, supported_version="v4.4.*", dependencies=(),
               replace_paths=(), tags=(), position=0, enabled=enabled)


def test_finds_a_disabled_mod_that_defines_a_missing_key(tmp_path):
    mods = [mk(tmp_path, "Referencer", {}, True),
            mk(tmp_path, "Definer", {"common/technology/t.txt": "tech_x = {}\n"}, False)]
    assert find_enable_candidates({"tech_x"}, mods) == {"tech_x": ["Definer"]}


def test_enabled_mods_are_never_candidates(tmp_path):
    """An enabled mod already contributed to the merged tree; if the key is still
    missing, enabling it again is meaningless."""
    mods = [mk(tmp_path, "Definer", {"common/technology/t.txt": "tech_x = {}\n"}, True)]
    assert find_enable_candidates({"tech_x"}, mods) == {}


def test_keys_not_requested_are_ignored(tmp_path):
    mods = [mk(tmp_path, "Definer",
               {"common/technology/t.txt": "tech_x = {}\ntech_other = {}\n"}, False)]
    assert find_enable_candidates({"tech_x"}, mods) == {"tech_x": ["Definer"]}


def test_empty_missing_set_scans_nothing(tmp_path):
    mods = [mk(tmp_path, "Definer", {"common/technology/t.txt": "tech_x = {}\n"}, False)]
    assert find_enable_candidates(set(), mods) == {}


def test_inline_scripts_are_not_a_source_of_definitions(tmp_path):
    """Templates with $PARAM$ placeholders define nothing the game will load."""
    mods = [mk(tmp_path, "Definer",
               {"common/inline_scripts/t.txt": "tech_x = {}\n"}, False)]
    assert find_enable_candidates({"tech_x"}, mods) == {}


def test_several_disabled_mods_defining_the_same_key_are_all_listed(tmp_path):
    mods = [mk(tmp_path, "A", {"common/technology/a.txt": "tech_x = {}\n"}, False),
            mk(tmp_path, "B", {"common/technology/b.txt": "tech_x = {}\n"}, False)]
    assert sorted(find_enable_candidates({"tech_x"}, mods)["tech_x"]) == ["A", "B"]


def test_commented_out_definition_is_not_a_candidate(tmp_path):
    mods = [mk(tmp_path, "Definer",
               {"common/technology/t.txt": "# tech_x = {}\n"}, False)]
    assert find_enable_candidates({"tech_x"}, mods) == {}
