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


def test_loads_every_subscribed_mod_not_just_playset_rows(sandbox):
    # mods holds 421 subscribed rows, but 4 are unresolvable and must be
    # skipped per spec ("skip rows whose gameRegistryId is null or whose
    # descriptor file is missing"): 3 have status in
    # {installation_failed, invalid_mod} and a NULL gameRegistryId, and 1
    # (status=unsubscribed) has a gameRegistryId whose .mod file no longer
    # exists on disk. None of the 4 belong to the active playset, so the
    # resolvable total is 421 - 4 = 417. See task-4-report.md Task 4B section
    # for the verbatim evidence query.
    mods = load_inventory(sandbox)
    assert len(mods) == 417, "421 subscribed mods minus 4 unresolvable rows"
    assert sum(1 for m in mods if m.in_playset) == 175
    assert sum(1 for m in mods if m.enabled) == 50


def test_names_come_from_descriptors_because_sqlite_name_is_null(sandbox):
    mods = load_inventory(sandbox)
    assert all(m.name for m in mods), "every mod must have a non-empty name"
    names = {m.name for m in mods}
    assert "Gigastructural Engineering & More (4.4)" in names


def test_playset_members_come_first_ordered_by_position(sandbox):
    mods = load_inventory(sandbox)
    members = [m for m in mods if m.in_playset]
    assert mods[:len(members)] == members, "members must precede non-members"
    assert [m.position for m in members] == sorted(m.position for m in members)


def test_non_playset_mods_are_flagged_and_not_enabled(sandbox):
    """Expanded Governments is ready_to_play on disk with zero playset rows."""
    mods = load_inventory(sandbox)
    eg = next(m for m in mods if m.name == "Expanded Governments")
    assert eg.in_playset is False
    assert eg.enabled is False
    assert eg.position == -1
    assert eg.path, "it is on disk and must resolve to a content path"


def test_a_disabled_playset_member_is_distinguishable_from_a_non_member(sandbox):
    """Two different states needing two different SQL writes downstream."""
    mods = load_inventory(sandbox)
    aot = next(m for m in mods if m.name == "Acquisition of Technology")
    assert aot.in_playset is True and aot.enabled is False


def test_colliding_display_names_are_disambiguated(sandbox):
    """Two distinct Steam mods both named 'Pantheons of the Void' exist in the
    live library. A name->mod lookup that is not a function would let the repair
    loop enable the wrong mod and then permanently mark the candidate as failed."""
    mods = load_inventory(sandbox)
    names = [m.name for m in mods]
    assert len(names) == len(set(names)), "every loaded mod must have a unique name"
    pantheons = [m for m in mods if m.name.startswith("Pantheons of the Void")]
    assert len(pantheons) == 2
    assert all(m.descriptor in m.name for m in pantheons)


def test_non_colliding_names_are_left_untouched(sandbox):
    """Only ambiguous names get a suffix -- output stays readable.

    NOTE: the live library has 21 mods whose ORIGINAL author-chosen name
    already contains a literal "[...]" (e.g. "A Deadly Tempest [3.14.☠]",
    "[4.2] Empires Expanded") -- brackets are common in Stellaris mod titles
    for version tags. A bare `"[" in m.name` substring check collides with
    those and counts 23, not 2. The disambiguation suffix has a specific,
    checkable shape: it is exactly `f"[{m.descriptor}]"` appended to the end
    of the name. Checking for that exact suffix is what actually verifies
    "only the 2 colliding mods were touched."
    """
    mods = load_inventory(sandbox)
    giga = next(m for m in mods if m.name == "Gigastructural Engineering & More (4.4)")
    assert not giga.name.endswith(f"[{giga.descriptor}]")
    suffixed = [m for m in mods if m.name.endswith(f"[{m.descriptor}]")]
    assert len(suffixed) == 2
    assert {m.name for m in suffixed} == {
        "Pantheons of the Void [mod/ugc_2052636859.mod]",
        "Pantheons of the Void [mod/ugc_2586720278.mod]",
    }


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
