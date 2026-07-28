# tests/test_overlay_replace_path.py
from smd.model import Mod
from smd.overlay import build_overlay


def mk(tmp, name, files, position=0, replace_paths=()):
    root = tmp / name.replace(" ", "_")
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    root.mkdir(parents=True, exist_ok=True)
    return Mod(mod_id=name, descriptor=f"mod/{name}.mod", name=name, path=str(root),
               archive=None, supported_version="v4.4.*", dependencies=(),
               replace_paths=replace_paths, tags=(), position=position, enabled=True)


def test_replace_path_discards_earlier_files_in_that_directory(tmp_path):
    game = tmp_path / "game"
    (game / "common" / "technology").mkdir(parents=True)
    (game / "common" / "technology" / "vanilla.txt").write_text("tech_v = {}\n")
    a = mk(tmp_path, "A", {"common/technology/a.txt": "tech_a = {}\n"}, 0)
    b = mk(tmp_path, "B", {"common/technology/b.txt": "tech_b = {}\n"}, 1,
           replace_paths=("common/technology",))
    ov = build_overlay([a, b], game)
    assert set(ov.tree) == {"common/technology/b.txt"}


def test_replace_path_does_not_touch_other_directories(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    a = mk(tmp_path, "A", {"common/technology/a.txt": "x\n",
                           "common/buildings/a.txt": "y\n"}, 0)
    b = mk(tmp_path, "B", {"common/technology/b.txt": "z\n"}, 1,
           replace_paths=("common/technology",))
    ov = build_overlay([a, b], game)
    assert "common/buildings/a.txt" in ov.tree
    assert "common/technology/a.txt" not in ov.tree


def test_replace_path_does_not_discard_later_mods(tmp_path):
    """Only earlier layers are nuked; a mod loading after keeps its files."""
    game = tmp_path / "game"
    game.mkdir()
    a = mk(tmp_path, "A", {"common/technology/a.txt": "x\n"}, 0,
           replace_paths=("common/technology",))
    b = mk(tmp_path, "B", {"common/technology/b.txt": "y\n"}, 1)
    ov = build_overlay([a, b], game)
    assert set(ov.tree) == {"common/technology/a.txt", "common/technology/b.txt"}


def test_nuked_records_what_was_discarded_and_by_whom(tmp_path):
    game = tmp_path / "game"
    (game / "common" / "technology").mkdir(parents=True)
    (game / "common" / "technology" / "v.txt").write_text("x\n")
    b = mk(tmp_path, "B", {"common/technology/b.txt": "y\n"}, 0,
           replace_paths=("common/technology",))
    ov = build_overlay([b], game)
    assert ov.nuked["common/technology"] == ["B"]


def test_trailing_slash_in_replace_path_is_tolerated(tmp_path):
    game = tmp_path / "game"
    (game / "common" / "technology").mkdir(parents=True)
    (game / "common" / "technology" / "v.txt").write_text("x\n")
    b = mk(tmp_path, "B", {"common/technology/b.txt": "y\n"}, 0,
           replace_paths=("common/technology/",))
    ov = build_overlay([b], game)
    assert "common/technology/v.txt" not in ov.tree
