import json
import os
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


@pytest.fixture
def backups(tmp_path):
    """A backup root under tmp_path. Every apply_plan/backup/revert call in
    this file passes this explicitly -- the fix for a leftover TEST-* dir
    under the REAL ~/.local/share/stellaris-mod-doctor/backups outranking a
    real timestamped backup during a bare `smd revert` (Finding 1)."""
    d = tmp_path / "backups"
    d.mkdir()
    return d


def read_rows(cfg):
    with sqlite3.connect(cfg.launcher_db) as c:
        return {r[0]: (r[1], r[2]) for r in c.execute(
            "select modId, position, enabled from playsets_mods where playsetId=?",
            (cfg.playset_id,))}


def snapshot_real_backup_root():
    if apply_mod.BACKUP_ROOT.exists():
        return set(p.name for p in apply_mod.BACKUP_ROOT.iterdir())
    return None


# ---------------------------------------------------------------------------
# backup_root is a parameter -- no test may touch the real BACKUP_ROOT
# ---------------------------------------------------------------------------

def test_no_test_writes_under_the_real_backup_root(sandbox, backups):
    """Guard for Finding 1: run a representative apply+revert cycle with an
    explicit backup_root and confirm the real, non-Config-derived
    ~/.local/share/stellaris-mod-doctor/backups directory is untouched."""
    before = snapshot_real_backup_root()
    mods = load_inventory(sandbox)
    plan = Plan(order=tuple(m.name for m in mods if m.enabled), disabled=())
    d = apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)
    revert(sandbox, d)
    after = snapshot_real_backup_root()
    assert after == before, "no write may land under the real backup root"
    # And prove the backup actually went where we told it to.
    assert d.parent == backups


def test_backup_copies_both_files(sandbox, backups):
    d = backup(sandbox, unique_stamp(), backup_root=backups)
    assert (d / "launcher-v2.sqlite").exists()
    assert (d / "dlc_load.json").exists()
    assert (d / "launcher-v2.sqlite").read_bytes() == sandbox.launcher_db.read_bytes()
    assert d.parent == backups


# ---------------------------------------------------------------------------
# apply_plan: positions, row survival, disable
# ---------------------------------------------------------------------------

def test_apply_writes_new_positions_contiguously(sandbox, backups):
    mods = load_inventory(sandbox)
    enabled = [m for m in mods if m.enabled]
    plan = Plan(order=tuple(m.name for m in reversed(enabled)), disabled=())
    apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)
    rows = read_rows(sandbox)
    positions = sorted(p for p, _ in rows.values())
    assert positions == list(range(len(rows))), "all rows renumbered, no gaps"


def test_apply_preserves_all_playset_rows(sandbox, backups):
    mods = load_inventory(sandbox)
    before = len(read_rows(sandbox))
    plan = Plan(order=tuple(m.name for m in mods if m.enabled), disabled=())
    apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)
    assert len(read_rows(sandbox)) == before == 175


def test_apply_disables_the_named_mods(sandbox, backups):
    mods = load_inventory(sandbox)
    enabled = [m for m in mods if m.enabled]
    victim = next(m for m in enabled if m.name == "Expanded Starbases")
    plan = Plan(order=tuple(m.name for m in enabled if m.name != victim.name),
                disabled=("Expanded Starbases",))
    apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)
    rows = read_rows(sandbox)
    assert rows[victim.mod_id][1] == 0, "victim must be disabled"
    assert sum(1 for _, e in rows.values() if e) == 49


def test_apply_rewrites_dlc_load_json_to_match(sandbox, backups):
    mods = load_inventory(sandbox)
    enabled = [m for m in mods if m.enabled]
    plan = Plan(order=tuple(m.name for m in enabled if m.name != "Expanded Starbases"),
                disabled=("Expanded Starbases",))
    apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)
    data = json.loads(sandbox.dlc_load.read_text())
    assert len(data["enabled_mods"]) == 49
    es = next(m for m in mods if m.name == "Expanded Starbases")
    assert es.descriptor not in data["enabled_mods"]


# ---------------------------------------------------------------------------
# apply_plan: the two enable classes
# ---------------------------------------------------------------------------

def test_class1_enable_flips_existing_row_via_update(sandbox, backups):
    """A mod already in the playset with enabled=0: the UPDATE must succeed
    (rowcount > 0) and no new row may be inserted."""
    mods = load_inventory(sandbox)
    aot = next(m for m in mods if m.name == "Acquisition of Technology")
    assert aot.in_playset is True and aot.enabled is False
    before_count = len(read_rows(sandbox))

    enabled_names = [m.name for m in mods if m.enabled]
    plan = Plan(order=tuple(enabled_names + [aot.name]), disabled=())
    apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)

    rows = read_rows(sandbox)
    assert len(rows) == before_count, "class-1 enable must UPDATE, not INSERT"
    assert rows[aot.mod_id][1] == 1


def test_class2_enable_inserts_new_row(sandbox, backups):
    """A subscribed mod with NO playsets_mods row at all: the UPDATE matches
    nothing so the INSERT must fire, and the row count grows by exactly one."""
    mods = load_inventory(sandbox)
    eg = next(m for m in mods if m.name == "Expanded Governments")
    assert eg.in_playset is False
    before_count = len(read_rows(sandbox))
    assert eg.mod_id not in read_rows(sandbox)

    enabled_names = [m.name for m in mods if m.enabled]
    plan = Plan(order=tuple(enabled_names + [eg.name]), disabled=())
    apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)

    rows = read_rows(sandbox)
    assert len(rows) == before_count + 1
    assert rows[eg.mod_id][1] == 1, "newly inserted row must be enabled"


# ---------------------------------------------------------------------------
# revert
# ---------------------------------------------------------------------------

def test_revert_restores_the_previous_state(sandbox, backups):
    before_rows = read_rows(sandbox)
    before_json = sandbox.dlc_load.read_text()
    mods = load_inventory(sandbox)
    enabled_names = tuple(m.name for m in mods if m.enabled)
    plan = Plan(order=enabled_names[:10], disabled=enabled_names[10:])
    d = apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)
    assert read_rows(sandbox) != before_rows
    revert(sandbox, d)
    assert read_rows(sandbox) == before_rows
    assert sandbox.dlc_load.read_text() == before_json


def test_revert_json_records_prior_state(sandbox, backups):
    mods = load_inventory(sandbox)
    plan = Plan(order=tuple(m.name for m in mods if m.enabled), disabled=())
    d = apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)
    rj = json.loads((d / "revert.json").read_text())
    assert len(rj["rows"]) == 175


def test_revert_without_explicit_dir_picks_the_latest_by_mtime(sandbox, backups):
    """Default resolution (no backup_dir) must pick the most recently
    MODIFIED backup, not the lexicographically-greatest name. A directory
    named 'TEST-...' (or anything else that sorts high) must lose to a
    genuinely newer, plainly-named backup."""
    before_rows = read_rows(sandbox)

    old = backup(sandbox, "ZZZZZ-this-sorts-last-but-is-older", backup_root=backups)
    # Force it unambiguously into the past so mtime ordering is deterministic
    # regardless of how fast the two backup() calls run.
    old_time = old.stat().st_mtime - 1000
    os.utime(old / "launcher-v2.sqlite", (old_time, old_time))
    os.utime(old / "dlc_load.json", (old_time, old_time))
    os.utime(old, (old_time, old_time))

    mods = load_inventory(sandbox)
    enabled_names = tuple(m.name for m in mods if m.enabled)
    plan = Plan(order=enabled_names[:5], disabled=enabled_names[5:])
    apply_plan(sandbox, mods, plan, "aaaaa-this-sorts-first-but-is-newer",
               backup_root=backups)

    assert read_rows(sandbox) != before_rows
    revert(sandbox, backup_root=backups)  # no explicit dir -> latest by mtime
    assert read_rows(sandbox) == before_rows, (
        "must have restored the NEWER backup (mtime), not 'ZZZZZ...' (name)")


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


def test_apply_refuses_a_playset_that_is_already_corrupt(sandbox, backups):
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
        apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)
    # Refused before any write: db must be untouched.
    assert sandbox.launcher_db.read_bytes() == corrupt_bytes


# ---------------------------------------------------------------------------
# Finding 2: the post-write-failure safety net, exercised
# ---------------------------------------------------------------------------

def test_apply_restores_backup_on_post_write_invariant_failure(sandbox, backups, monkeypatch):
    """Force check_invariant's SECOND call (the post-commit proof) to fail,
    while the first (pre-write refusal) call still passes. apply_plan must
    restore the database from the backup it just took and re-raise -- this
    is the exact branch Correction 3 exists for, and it shipped in fix round
    1 with no test exercising it."""
    before_rows = read_rows(sandbox)
    before_dlc = sandbox.dlc_load.read_text()

    calls = {"n": 0}
    real_check = apply_mod.check_invariant

    def flaky(cfg):
        calls["n"] += 1
        if calls["n"] == 1:
            return real_check(cfg)   # pre-write check: must pass normally
        raise RuntimeError("forced post-write invariant failure for test")

    monkeypatch.setattr(apply_mod, "check_invariant", flaky)

    mods = load_inventory(sandbox)
    plan = Plan(order=tuple(m.name for m in mods if m.enabled), disabled=())

    with pytest.raises(RuntimeError, match="forced post-write invariant failure"):
        apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)

    assert calls["n"] == 2, "both the pre-write and post-write checks must run"
    assert read_rows(sandbox) == before_rows, "db must be restored to its pre-apply state"
    assert sandbox.dlc_load.read_text() == before_dlc, "dlc_load must not have been touched"


# ---------------------------------------------------------------------------
# Finding 2: the launcher_running exception-safe default, exercised
# ---------------------------------------------------------------------------

def test_launcher_running_refuses_when_pgrep_raises(monkeypatch):
    def boom(*args, **kwargs):
        raise FileNotFoundError("pgrep not found")
    monkeypatch.setattr(apply_mod.subprocess, "run", boom)
    assert launcher_running() is True, "cannot ask -> must not assume it is safe to write"


def test_apply_refuses_when_pgrep_raises(sandbox, backups, monkeypatch):
    def boom(*args, **kwargs):
        raise FileNotFoundError("pgrep not found")
    monkeypatch.setattr(apply_mod.subprocess, "run", boom)

    before = sandbox.launcher_db.read_bytes()
    mods = load_inventory(sandbox)
    plan = Plan(order=tuple(m.name for m in mods if m.enabled), disabled=())
    with pytest.raises(RuntimeError, match="launcher"):
        apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)
    assert sandbox.launcher_db.read_bytes() == before


def test_launcher_running_returns_a_bool():
    assert isinstance(launcher_running(), bool)


# ---------------------------------------------------------------------------
# the regression the missing unique index invites
# ---------------------------------------------------------------------------

def test_applying_twice_in_a_row_does_not_duplicate_rows(sandbox, backups):
    mods = load_inventory(sandbox)
    enabled_names = tuple(m.name for m in mods if m.enabled)
    plan = Plan(order=enabled_names, disabled=())

    apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)
    first = read_rows(sandbox)
    assert len(first) == 175

    apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)
    second = read_rows(sandbox)
    assert len(second) == 175, "second apply must not append duplicate rows"
    assert first.keys() == second.keys()

    with sqlite3.connect(sandbox.launcher_db) as conn:
        dup = conn.execute(
            "select modId, count(*) c from playsets_mods where playsetId=? "
            "group by modId having c>1", (sandbox.playset_id,)).fetchall()
    assert dup == []


# ---------------------------------------------------------------------------
# launcher_running gate (process actually alive, simulated)
# ---------------------------------------------------------------------------

def test_apply_refuses_when_launcher_is_running(sandbox, backups, monkeypatch):
    monkeypatch.setattr(apply_mod, "launcher_running", lambda: True)
    before = sandbox.launcher_db.read_bytes()
    mods = load_inventory(sandbox)
    plan = Plan(order=tuple(m.name for m in mods if m.enabled), disabled=())
    with pytest.raises(RuntimeError, match="launcher"):
        apply_plan(sandbox, mods, plan, unique_stamp(), backup_root=backups)
    assert sandbox.launcher_db.read_bytes() == before
