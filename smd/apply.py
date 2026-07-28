"""Write the plan back to the launcher.

This is the ONLY module in the project that writes. Everything else is
read-only by design.

The launcher database is authoritative: it regenerates dlc_load.json from the
playset at launch, so the sqlite write is the one that persists across a
launcher restart; dlc_load.json is written to match so the launcher's next
read (before it regenerates the file itself) is consistent.

Schema note (verified live, S12 correction): `playsets_mods` has NO primary
key and NO unique index -- only foreign keys to `playsets` and `mods`.
`INSERT OR REPLACE` has nothing to conflict on and would silently APPEND a
duplicate row on every apply. We UPDATE first and INSERT only when the UPDATE
touched zero rows (no existing row for this (playsetId, modId) pair). Because
the schema does not enforce the (playsetId, modId) uniqueness or position
distinctness that the launcher's own code relies on, `check_invariant` proves
we did not become the exception -- called before every write (refuse to
operate on an already-corrupt playset) and after every commit (prove the
write was clean; revert and re-raise on failure).
"""
from __future__ import annotations

import json
import sqlite3
import shutil
import subprocess
from pathlib import Path

from .config import Config
from .model import Mod, Plan

BACKUP_ROOT = Path.home() / ".local" / "share" / "stellaris-mod-doctor" / "backups"


def launcher_running() -> bool:
    """True if the Paradox launcher process is alive. Writes must refuse to
    run while it is -- it owns the database and would race us."""
    try:
        out = subprocess.run(["pgrep", "-f", "paradox-launcher"],
                              capture_output=True, text=True, timeout=5)
        return out.returncode == 0
    except Exception:
        # If we cannot even ask, do not assume it is safe to write.
        return True


def check_invariant(cfg: Config) -> None:
    """The schema permits duplicate (playsetId, modId) rows and colliding or
    NULL positions; only the launcher's own code prevents them. Verify we did
    not become the exception. Raises RuntimeError on violation."""
    with sqlite3.connect(cfg.launcher_db) as conn:
        dup = conn.execute(
            "SELECT COUNT(*) FROM (SELECT modId FROM playsets_mods "
            "WHERE playsetId=? GROUP BY modId HAVING COUNT(*) > 1)",
            (cfg.playset_id,)).fetchone()[0]
        if dup:
            raise RuntimeError(
                f"invariant violated: {dup} duplicate (playsetId, modId) pairs "
                f"in playset {cfg.playset_id}")

        nulls = conn.execute(
            "SELECT COUNT(*) FROM playsets_mods "
            "WHERE playsetId=? AND position IS NULL",
            (cfg.playset_id,)).fetchone()[0]
        if nulls:
            raise RuntimeError(
                f"invariant violated: {nulls} NULL position rows "
                f"in playset {cfg.playset_id}")

        collide = conn.execute(
            "SELECT COUNT(*) FROM (SELECT position FROM playsets_mods "
            "WHERE playsetId=? AND position IS NOT NULL "
            "GROUP BY position HAVING COUNT(*) > 1)",
            (cfg.playset_id,)).fetchone()[0]
        if collide:
            raise RuntimeError(
                f"invariant violated: {collide} colliding position values "
                f"in playset {cfg.playset_id}")


def backup(cfg: Config, stamp: str) -> Path:
    """Copy both live files to a fresh, stamp-named directory before any
    write. Never overwrites an existing backup."""
    d = BACKUP_ROOT / stamp
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy(cfg.launcher_db, d / "launcher-v2.sqlite")
    shutil.copy(cfg.dlc_load, d / "dlc_load.json")
    return d


def apply_plan(cfg: Config, mods: list[Mod], plan: Plan, stamp: str) -> Path:
    """Write `plan` into the launcher database and dlc_load.json.

    `plan.order` is the full final ENABLED set in load order -- it already
    includes mods the repair loop turned on, so positions and the enabled set
    are derived from it, not from `plan.enabled` (which is only the delta,
    kept for reporting/rationale).

    Two classes of mods can end up enabled:
      class 1: already has a playsets_mods row with enabled=0 -> UPDATE flips it.
      class 2: subscribed, no playsets_mods row at all (Mod.in_playset is
               False) -> the UPDATE matches nothing (rowcount 0) -> INSERT.

    Positions are rewritten for EVERY row in the playset, not just the
    enabled ones: enabled mods first in `plan.order` sequence, then every
    other existing row in its previous relative order. Positions are sparse
    and disabled mods are interleaved with enabled ones in the live data;
    renumbering only the enabled subset would scramble the rest.

    Returns the backup directory.
    """
    if launcher_running():
        raise RuntimeError("The Paradox launcher is running. Close it and retry.")

    # Refuse to operate on an already-corrupt playset.
    check_invariant(cfg)

    d = backup(cfg, stamp)

    with sqlite3.connect(cfg.launcher_db) as conn:
        prior = conn.execute(
            "SELECT modId, position, enabled FROM playsets_mods WHERE playsetId=?",
            (cfg.playset_id,)).fetchall()

    (d / "revert.json").write_text(json.dumps(
        {"playset_id": cfg.playset_id,
         "rows": [{"modId": r[0], "position": r[1], "enabled": r[2]} for r in prior]},
        indent=2))

    by_name = {m.name: m for m in mods}
    enabled_ids = [by_name[n].mod_id for n in plan.order if n in by_name]
    enabled_set = set(enabled_ids)

    prior_ids = [r[0] for r in prior]
    prior_position = {r[0]: (r[1] if r[1] is not None else 0) for r in prior}
    others = sorted((mid for mid in prior_ids if mid not in enabled_set),
                     key=lambda mid: prior_position[mid])
    final = enabled_ids + others

    conn = sqlite3.connect(cfg.launcher_db)
    try:
        for pos, mod_id in enumerate(final):
            en = 1 if mod_id in enabled_set else 0
            cur = conn.execute(
                "UPDATE playsets_mods SET position=?, enabled=? "
                "WHERE playsetId=? AND modId=?",
                (pos, en, cfg.playset_id, mod_id))
            if cur.rowcount == 0:
                conn.execute(
                    "INSERT INTO playsets_mods (playsetId, modId, enabled, position) "
                    "VALUES (?,?,?,?)",
                    (cfg.playset_id, mod_id, en, pos))
        conn.commit()
    except Exception:
        conn.rollback()
        conn.close()
        raise
    conn.close()

    try:
        check_invariant(cfg)
    except RuntimeError:
        # Prove the write was clean; if it was not, restore and refuse to
        # leave the playset in a state we produced but did not verify.
        revert(cfg, d)
        raise

    cfg.dlc_load.write_text(json.dumps({
        "enabled_mods": [by_name[n].descriptor for n in plan.order if n in by_name],
        "disabled_dlcs": [],
    }, indent=2))

    return d


def revert(cfg: Config, backup_dir: Path | None = None) -> Path:
    """Restore both live files from a backup directory (the most recent one
    under BACKUP_ROOT by default)."""
    d = backup_dir or max(BACKUP_ROOT.iterdir(), key=lambda p: p.name)
    shutil.copy(d / "launcher-v2.sqlite", cfg.launcher_db)
    shutil.copy(d / "dlc_load.json", cfg.dlc_load)
    return d
