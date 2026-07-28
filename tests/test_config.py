import json
from pathlib import Path
from smd.config import load_config


def test_load_config_reads_anchors_and_paths(tmp_path):
    cfg_file = tmp_path / "smd.json"
    cfg_file.write_text(json.dumps({
        "user_dir": "/u",
        "game_dir": "/g",
        "playset_id": "abc-123",
        "game_version": "4.4.6",
        "anchors": ["Real Space 4.0", "Gigastructural Engineering & More (4.4)"],
        "fatal_fields": ["prerequisites"],
        "fatal_scalar_fields": ["technology"],
    }))
    cfg = load_config(cfg_file)
    assert cfg.user_dir == Path("/u")
    assert cfg.game_dir == Path("/g")
    assert cfg.playset_id == "abc-123"
    assert cfg.game_version == "4.4.6"
    assert "Real Space 4.0" in cfg.anchors
    assert cfg.fatal_fields == ("prerequisites",)
    assert cfg.fatal_scalar_fields == ("technology",)


def test_anchors_are_a_frozenset_not_a_list(tmp_path):
    """Anchors are membership-tested in hot loops; must be hashable and O(1)."""
    cfg_file = tmp_path / "smd.json"
    cfg_file.write_text(json.dumps({
        "user_dir": "/u", "game_dir": "/g", "playset_id": "x",
        "game_version": "4.4.6", "anchors": ["A"],
        "fatal_fields": [], "fatal_scalar_fields": [],
    }))
    cfg = load_config(cfg_file)
    assert isinstance(cfg.anchors, frozenset)


def test_shipped_config_is_valid_and_lists_nine_anchors():
    """The real config must load and match the spec's anchor decision."""
    cfg = load_config()
    assert len(cfg.anchors) == 9
    assert "Gigastructural Engineering & More (4.4)" in cfg.anchors
    assert not any("Ancient Cache" in a for a in cfg.anchors), "ACOT is not an anchor"
