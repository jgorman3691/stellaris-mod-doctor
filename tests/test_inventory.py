import shutil
import sqlite3
import pytest
from pathlib import Path
from smd.config import load_config, Config
from smd.inventory import load_inventory

LIVE = load_config()


@pytest.fixture
def sandbox(tmp_path):
    """A writable copy of the live user dir's DB. Never touch the original."""
    shutil.copy(LIVE.launcher_db, tmp_path / "launcher-v2.sqlite")
    shutil.copy(LIVE.dlc_load, tmp_path / "dlc_load.json")
    (tmp_path / "mod").mkdir()
    for f in LIVE.descriptor_dir.glob("*.mod"):
        shutil.copy(f, tmp_path / "mod" / f.name)
    return Config(
        user_dir=tmp_path, game_dir=LIVE.game_dir, playset_id=LIVE.playset_id,
        game_version=LIVE.game_version, anchors=LIVE.anchors,
        fatal_fields=LIVE.fatal_fields, fatal_scalar_fields=LIVE.fatal_scalar_fields,
    )


def test_loads_all_playset_rows_not_just_enabled(sandbox):
    mods = load_inventory(sandbox)
    assert len(mods) == 175, "playset has 175 rows; disabled ones matter for writing"
    assert sum(1 for m in mods if m.enabled) == 50


def test_names_come_from_descriptors_because_sqlite_name_is_null(sandbox):
    mods = load_inventory(sandbox)
    assert all(m.name for m in mods), "every mod must have a non-empty name"
    names = {m.name for m in mods}
    assert "Gigastructural Engineering & More (4.4)" in names


def test_sorted_by_position(sandbox):
    mods = load_inventory(sandbox)
    positions = [m.position for m in mods]
    assert positions == sorted(positions)


def test_handles_archive_only_mod(sandbox):
    mods = load_inventory(sandbox)
    hse = next(m for m in mods if m.name == "Hypothetical Stellar Energy")
    assert hse.is_archive
    assert hse.archive.endswith(".zip")


def test_handles_mod_without_supported_version(sandbox):
    mods = load_inventory(sandbox)
    bu = next(m for m in mods if m.name == "Beautiful Universe v2.0")
    assert bu.supported_version is None


def test_does_not_write_to_the_database(sandbox):
    before = (sandbox.launcher_db).read_bytes()
    load_inventory(sandbox)
    assert (sandbox.launcher_db).read_bytes() == before
