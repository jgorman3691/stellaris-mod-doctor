import json
import shutil
import sqlite3
import uuid
import pytest
from pathlib import Path

from smd.config import load_config, Config
from smd.inventory import load_inventory
from smd.model import Plan
from smd import apply as apply_mod
from smd.apply import apply_plan, revert, backup, check_invariant, launcher_running

LIVE = load_config()


def unique_stamp() -> str:
    """A stamp that cannot collide with backups left by earlier test runs
    under the real BACKUP_ROOT, so tests never rely on 'the latest backup'
    resolving to something another test (or a previous session) wrote."""
    return f"TEST-{uuid.uuid4().hex}"


@pytest.fixture
def sandbox(tmp_path):
    """A writable copy of the live user dir's DB. Never touch the original."""
    shutil.copy(LIVE.launcher_db, tmp_path / "launcher-v2.sqlite")
    shutil.copy(LIVE.dlc_load, tmp_path / "dlc_load.json")
    (tmp_path / "mod").mkdir()
    for f in LIVE.descriptor_dir.glob("*.mod"):
        shutil.copy(f, tmp_path / "mod" / f.name)
    return Config(user_dir=tmp_path, game_dir=LIVE.game_dir,
                  playset_id=LIVE.playset_id, game_version=LIVE.game_version,
                  anchors=LIVE.anchors, fatal_fields=LIVE.fatal_fields,
                  fatal_scalar_fields=LIVE.fatal_scalar_fields)


def read_rows(cfg):
    with sqlite3.connect(cfg.launcher_db) as c:
        return {r[0]: (r[1], r[2]) for r in c.execute(
            "select modId, position, enabled from playsets_mods where playsetId=?",
            (cfg.playset_id,))}


# ---------------------------------------------------------------------------
# backup
# ---------------------------------------------------------------------------

def test_backup_copies_both_files(sandbox):
    d = backup(sandbox, unique_stamp())
    assert (d / "launcher-v2.sqlite").exists()
    assert (d / "dlc_load.json").exists()
    assert (d / "launcher-v2.sqlite").read_bytes() == sandbox.launcher_db.read_bytes()


# ---------------------------------------------------------------------------
# apply_plan: positions, row survival, disable
# ---------------------------------------------------------------------------

def test_apply_writes_new_positions_contiguously(sandbox):
    mods = load_inventory(sandbox)
    enabled = [m for m in mods if m.enabled]
    plan = Plan(order=tuple(m.name for m in reversed(enabled)), disabled=())
    apply_plan(sandbox, mods, plan, unique_stamp())
    rows = read_rows(sandbox)
    positions = sorted(p for p, _ in rows.values())
    assert positions == list(range(len(rows))), "all rows renumbered, no gaps"


def test_apply_preserves_all_playset_rows(sandbox):
    mods = load_inventory(sandbox)
    before = len(read_rows(sandbox))
    plan = Plan(order=tuple(m.name for m in mods if m.enabled), disabled=())
    apply_plan(sandbox, mods, plan, unique_stamp())
    assert len(read_rows(sandbox)) == before == 175


def test_apply_disables_the_named_mods(sandbox):
    mods = load_inventory(sandbox)
    enabled = [m for m in mods if m.enabled]
    victim = next(m for m in enabled if m.name == "Expanded Starbases")
    plan = Plan(order=tuple(m.name for m in enabled if m.name != victim.name),
                disabled=("Expanded Starbases",))
    apply_plan(sandbox, mods, plan, unique_stamp())
    rows = read_rows(sandbox)
    assert rows[victim.mod_id][1] == 0, "victim must be disabled"
    assert sum(1 for _, e in rows.values() if e) == 49


def test_apply_rewrites_dlc_load_json_to_match(sandbox):
    mods = load_inventory(sandbox)
    enabled = [m for m in mods if m.enabled]
    plan = Plan(order=tuple(m.name for m in enabled if m.name != "Expanded Starbases"),
                disabled=("Expanded Starbases",))
    apply_plan(sandbox, mods, plan, unique_stamp())
    data = json.loads(sandbox.dlc_load.read_text())
    assert len(data["enabled_mods"]) == 49
    es = next(m for m in mods if m.name == "Expanded Starbases")
    assert es.descriptor not in data["enabled_mods"]


# ---------------------------------------------------------------------------
# apply_plan: the two enable classes
# ---------------------------------------------------------------------------

def test_class1_enable_flips_existing_row_via_update(sandbox):
    """A mod already in the playset with enabled=0: the UPDATE must succeed
    (rowcount > 0) and no new row may be inserted."""
    mods = load_inventory(sandbox)
    aot = next(m for m in mods if m.name == "Acquisition of Technology")
    assert aot.in_playset is True and aot.enabled is False
    before_count = len(read_rows(sandbox))

    enabled_names = [m.name for m in mods if m.enabled]
    plan = Plan(order=tuple(enabled_names + [aot.name]), disabled=())
    apply_plan(sandbox, mods, plan, unique_stamp())

    rows = read_rows(sandbox)
    assert len(rows) == before_count, "class-1 enable must UPDATE, not INSERT"
    assert rows[aot.mod_id][1] == 1


def test_class2_enable_inserts_new_row(sandbox):
    """A subscribed mod with NO playsets_mods row at all: the UPDATE matches
    nothing so the INSERT must fire, and the row count grows by exactly one."""
    mods = load_inventory(sandbox)
    eg = next(m for m in mods if m.name == "Expanded Governments")
    assert eg.in_playset is False
    before_count = len(read_rows(sandbox))
    assert eg.mod_id not in read_rows(sandbox)

    enabled_names = [m.name for m in mods if m.enabled]
    plan = Plan(order=tuple(enabled_names + [eg.name]), disabled=())
    apply_plan(sandbox, mods, plan, unique_stamp())

    rows = read_rows(sandbox)
    assert len(rows) == before_count + 1
    assert rows[eg.mod_id][1] == 1, "newly inserted row must be enabled"


# ---------------------------------------------------------------------------
# revert
# ---------------------------------------------------------------------------

def test_revert_restores_the_previous_state(sandbox):
    before_rows = read_rows(sandbox)
    before_json = sandbox.dlc_load.read_text()
    mods = load_inventory(sandbox)
    enabled_names = tuple(m.name for m in mods if m.enabled)
    plan = Plan(order=enabled_names[:10], disabled=enabled_names[10:])
    d = apply_plan(sandbox, mods, plan, unique_stamp())
    assert read_rows(sandbox) != before_rows
    revert(sandbox, d)
    assert read_rows(sandbox) == before_rows
    assert sandbox.dlc_load.read_text() == before_json


def test_revert_json_records_prior_state(sandbox):
    mods = load_inventory(sandbox)
    plan = Plan(order=tuple(m.name for m in mods if m.enabled), disabled=())
    d = apply_plan(sandbox, mods, plan, unique_stamp())
    rj = json.loads((d / "revert.json").read_text())
    assert len(rj["rows"]) == 175


def test_revert_without_explicit_dir_picks_the_latest_by_stamp(sandbox, monkeypatch, tmp_path):
    """Default resolution (no backup_dir) must pick the lexicographically
    latest stamp. Isolated to a tmp BACKUP_ROOT so it cannot be confused by
    backups left over from other test runs in the real backup directory."""
    root = tmp_path / "backups"
    monkeypatch.setattr(apply_mod, "BACKUP_ROOT", root)

    before_rows = read_rows(sandbox)
    backup(sandbox, "2026-01-01T00-00-00")  # older, must NOT be picked
    (root / "2026-01-01T00-00-00" / "dlc_load.json").write_text("STALE")

    mods = load_inventory(sandbox)
    enabled_names = tuple(m.name for m in mods if m.enabled)
    plan = Plan(order=enabled_names[:5], disabled=enabled_names[5:])
    apply_plan(sandbox, mods, plan, "2026-01-02T00-00-00")  # newer

    assert read_rows(sandbox) != before_rows
    revert(sandbox)  # no explicit dir -> must pick 2026-01-02, not the stale one
    assert read_rows(sandbox) == before_rows
    assert sandbox.dlc_load.read_text() != "STALE"


# ---------------------------------------------------------------------------
# check_invariant
# ---------------------------------------------------------------------------

def test_check_invariant_passes_on_a_clean_sandbox(sandbox):
    check_invariant(sandbox)  # must not raise


def test_check_invariant_raises_on_duplicate_pair(sandbox):
    with sqlite3.connect(sandbox.launcher_db) as conn:
        row = conn.execute(
            "select modId, position, enabled from playsets_mods where playsetId=? limit 1",
            (sandbox.playset_id,)).fetchone()
        conn.execute(
            "insert into playsets_mods (playsetId, modId, enabled, position) values (?,?,?,?)",
            (sandbox.playset_id, row[0], row[2], row[1]))
        conn.commit()
    with pytest.raises(RuntimeError, match="duplicate"):
        check_invariant(sandbox)


def test_check_invariant_raises_on_colliding_positions(sandbox):
    with sqlite3.connect(sandbox.launcher_db) as conn:
        ids = [r[0] for r in conn.execute(
            "select modId from playsets_mods where playsetId=? limit 2",
            (sandbox.playset_id,))]
        conn.execute(
            "update playsets_mods set position=0 where playsetId=? and modId=?",
            (sandbox.playset_id, ids[0]))
        conn.execute(
            "update playsets_mods set position=0 where playsetId=? and modId=?",
            (sandbox.playset_id, ids[1]))
        conn.commit()
    with pytest.raises(RuntimeError, match="colliding"):
        check_invariant(sandbox)


def test_check_invariant_raises_on_null_position(sandbox):
    with sqlite3.connect(sandbox.launcher_db) as conn:
        row = conn.execute(
            "select modId from playsets_mods where playsetId=? limit 1",
            (sandbox.playset_id,)).fetchone()
        conn.execute(
            "update playsets_mods set position=NULL where playsetId=? and modId=?",
            (sandbox.playset_id, row[0]))
        conn.commit()
    with pytest.raises(RuntimeError, match="NULL"):
        check_invariant(sandbox)


def test_apply_refuses_a_playset_that_is_already_corrupt(sandbox):
    with sqlite3.connect(sandbox.launcher_db) as conn:
        row = conn.execute(
            "select modId, position, enabled from playsets_mods where playsetId=? limit 1",
            (sandbox.playset_id,)).fetchone()
        conn.execute(
            "insert into playsets_mods (playsetId, modId, enabled, position) values (?,?,?,?)",
            (sandbox.playset_id, row[0], row[2], row[1]))
        conn.commit()

    corrupt_bytes = sandbox.launcher_db.read_bytes()
    mods = load_inventory(sandbox)
    plan = Plan(order=tuple(m.name for m in mods if m.enabled), disabled=())
    with pytest.raises(RuntimeError):
        apply_plan(sandbox, mods, plan, unique_stamp())
    # Refused before any write: db must be untouched.
    assert sandbox.launcher_db.read_bytes() == corrupt_bytes


# ---------------------------------------------------------------------------
# the regression the missing unique index invites
# ---------------------------------------------------------------------------

def test_applying_twice_in_a_row_does_not_duplicate_rows(sandbox):
    mods = load_inventory(sandbox)
    enabled_names = tuple(m.name for m in mods if m.enabled)
    plan = Plan(order=enabled_names, disabled=())

    apply_plan(sandbox, mods, plan, unique_stamp())
    first = read_rows(sandbox)
    assert len(first) == 175

    apply_plan(sandbox, mods, plan, unique_stamp())
    second = read_rows(sandbox)
    assert len(second) == 175, "second apply must not append duplicate rows"
    assert first.keys() == second.keys()

    with sqlite3.connect(sandbox.launcher_db) as conn:
        dup = conn.execute(
            "select modId, count(*) c from playsets_mods where playsetId=? "
            "group by modId having c>1", (sandbox.playset_id,)).fetchall()
    assert dup == []


# ---------------------------------------------------------------------------
# launcher_running gate
# ---------------------------------------------------------------------------

def test_apply_refuses_when_launcher_is_running(sandbox, monkeypatch):
    monkeypatch.setattr(apply_mod, "launcher_running", lambda: True)
    before = sandbox.launcher_db.read_bytes()
    mods = load_inventory(sandbox)
    plan = Plan(order=tuple(m.name for m in mods if m.enabled), disabled=())
    with pytest.raises(RuntimeError, match="launcher"):
        apply_plan(sandbox, mods, plan, unique_stamp())
    assert sandbox.launcher_db.read_bytes() == before


def test_launcher_running_returns_a_bool():
    assert isinstance(launcher_running(), bool)
