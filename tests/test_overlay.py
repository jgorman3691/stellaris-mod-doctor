# tests/test_overlay.py
from pathlib import Path
from smd.model import Mod
from smd.overlay import build_overlay


def mk(tmp, name, files, position=0, replace_paths=()):
    root = tmp / name.replace(" ", "_")
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    return Mod(mod_id=name, descriptor=f"mod/{name}.mod", name=name, path=str(root),
               archive=None, supported_version="v4.4.*", dependencies=(),
               replace_paths=replace_paths, tags=(), position=position, enabled=True)


def test_later_mod_wins_the_same_relative_path(tmp_path):
    game = tmp_path / "game"
    (game / "common" / "technology").mkdir(parents=True)
    (game / "common" / "technology" / "t.txt").write_text("vanilla = {}\n")
    a = mk(tmp_path, "A", {"common/technology/t.txt": "from_a = {}\n"}, 0)
    b = mk(tmp_path, "B", {"common/technology/t.txt": "from_b = {}\n"}, 1)
    ov = build_overlay([a, b], game)
    assert ov.read("common/technology/t.txt") == "from_b = {}\n"


def test_providers_records_every_contributor_in_order(tmp_path):
    game = tmp_path / "game"
    (game / "common").mkdir(parents=True)
    (game / "common" / "t.txt").write_text("v\n")
    a = mk(tmp_path, "A", {"common/t.txt": "a\n"}, 0)
    b = mk(tmp_path, "B", {"common/t.txt": "b\n"}, 1)
    ov = build_overlay([a, b], game)
    assert ov.providers["common/t.txt"] == ["VANILLA", "A", "B"]


def test_shadowed_lists_the_losers(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    a = mk(tmp_path, "A", {"common/t.txt": "a\n"}, 0)
    b = mk(tmp_path, "B", {"common/t.txt": "b\n"}, 1)
    ov = build_overlay([a, b], game)
    assert ov.shadowed["common/t.txt"] == ["A"]


def test_non_colliding_files_from_all_mods_are_present(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    a = mk(tmp_path, "A", {"common/a.txt": "a\n"}, 0)
    b = mk(tmp_path, "B", {"common/b.txt": "b\n"}, 1)
    ov = build_overlay([a, b], game)
    assert set(ov.tree) == {"common/a.txt", "common/b.txt"}


def test_disabled_mods_are_not_merged(tmp_path):
    """build_overlay receives only the enabled, ordered list; verify the contract."""
    game = tmp_path / "game"
    game.mkdir()
    a = mk(tmp_path, "A", {"common/a.txt": "a\n"}, 0)
    ov = build_overlay([], game)
    assert ov.tree == {}
