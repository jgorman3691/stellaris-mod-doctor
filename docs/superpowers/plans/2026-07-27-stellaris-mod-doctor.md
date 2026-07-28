# stellaris-mod-doctor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a tool that reads a Stellaris mod playset, proves whether it will boot, and automatically reorders and disables mods until it does — protecting a configured set of anchor overhauls.

**Architecture:** Six units in a pipeline — `inventory` (disk → records), `overlay` (order → merged file tree), `scriptdb` (tree → definitions + references), `diagnose` (defs/refs → verdicts), `solve` (topological order + repair loop), `apply` (backup + write). Every inter-unit interface is a plain dataclass or dict, so each unit runs standalone against the live playset. The tool never parses Stellaris script generally; it scans only the two constructs that can crash the game.

**Tech Stack:** Python 3.11+, standard library only (`sqlite3`, `zipfile`, `json`, `pathlib`, `re`, `dataclasses`, `argparse`). `pytest` for tests. No third-party runtime dependencies.

**Spec:** `docs/superpowers/specs/2026-07-27-stellaris-mod-doctor-design.md`

## Global Constraints

- **Python 3.11+**, standard library only at runtime. `pytest` is a test-only dependency.
- **Nothing is hardcoded.** Anchor mods, fatal-reference field names, game paths, and the game version all come from `config/smd.json`. Code is generic; config is the variable.
- **All paths are absolute.** Never `cd`; never rely on the working directory.
- **Read-only by default.** Only `apply.py` writes, only when explicitly invoked, and only after taking a backup.
- **Never mutate the live launcher DB in tests.** Tests copy it to a temp dir first.
- Game user directory: `/home/jx-creator/.local/share/Paradox Interactive/Stellaris`
- Game install directory: `/home/jx-creator/.local/share/Steam/steamapps/common/Stellaris`
- Active playset: `Modded Initial`, id `bc8f26b7-dafc-4586-989b-9d1d7cf0e0a4`
- Game version: `4.4.6`; `modsCompatibilityVersion` `4.4`
- Anchors (from config, not code): `Gigastructural Engineering & More (4.4)`, `Real Space 4.0`, `Real Space - System Scale`, `Real Space - Ships in Scaling`, `Real Space - New Arcologies`, `Real Space - All Unique Systems`, `Planetary Diversity - Planet View`, `Planetary Diversity - Gaia Worlds`, `Planetary Diversity - Ascension Worlds`
- **ACOT is deliberately not an anchor.**
- Mutual-exclusion detection is **out of scope for v1**.

## File Structure

| File | Responsibility |
|---|---|
| `config/smd.json` | Anchors, paths, fatal-field names, game version. All tunables. |
| `smd/model.py` | `Mod`, `DanglingRef`, `Diagnosis`, `Report`, `Plan` dataclasses. No logic. |
| `smd/descriptor.py` | Parse one `.mod` descriptor text → dict. Pure function, no I/O. |
| `smd/inventory.py` | Disk + sqlite → `list[Mod]`. |
| `smd/source.py` | `ModSource` — uniform file access over a directory or a zip. |
| `smd/overlay.py` | Ordered mods → merged tree, providers, shadowed, nuked. |
| `smd/scriptdb.py` | Merged tree → definitions and references. Comment-aware scanning. |
| `smd/diagnose.py` | Definitions vs references → verdicts. |
| `smd/solve.py` | Topological sort + repair loop. Hosts the user-authored `priority()`. |
| `smd/apply.py` | Backup, write sqlite + `dlc_load.json`, revert. |
| `smd/cli.py` | `scan` / `plan` / `apply` / `revert` / `explain`. |
| `tests/fixtures/` | Synthetic mini-Stellaris trees. |
| `tests/test_*.py` | One test module per unit. |

---

### Task 1: Project skeleton and configuration

**Files:**
- Create: `/home/jx-creator/stellaris-mod-doctor/pyproject.toml`
- Create: `/home/jx-creator/stellaris-mod-doctor/config/smd.json`
- Create: `/home/jx-creator/stellaris-mod-doctor/smd/__init__.py`
- Create: `/home/jx-creator/stellaris-mod-doctor/smd/config.py`
- Test: `/home/jx-creator/stellaris-mod-doctor/tests/test_config.py`

**Interfaces:**
- Consumes: nothing
- Produces: `load_config(path: Path | None = None) -> Config` where `Config` is a frozen dataclass with fields `user_dir: Path`, `game_dir: Path`, `playset_id: str`, `game_version: str`, `anchors: frozenset[str]`, `fatal_fields: tuple[str, ...]`, `fatal_scalar_fields: tuple[str, ...]`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_config.py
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_config.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'smd.config'`

- [ ] **Step 3: Write the config file**

```json
{
  "user_dir": "/home/jx-creator/.local/share/Paradox Interactive/Stellaris",
  "game_dir": "/home/jx-creator/.local/share/Steam/steamapps/common/Stellaris",
  "playset_id": "bc8f26b7-dafc-4586-989b-9d1d7cf0e0a4",
  "game_version": "4.4.6",
  "anchors": [
    "Gigastructural Engineering & More (4.4)",
    "Real Space 4.0",
    "Real Space - System Scale",
    "Real Space - Ships in Scaling",
    "Real Space - New Arcologies",
    "Real Space - All Unique Systems",
    "Planetary Diversity - Planet View",
    "Planetary Diversity - Gaia Worlds",
    "Planetary Diversity - Ascension Worlds"
  ],
  "fatal_fields": ["prerequisites"],
  "fatal_scalar_fields": ["has_technology", "technology"]
}
```

- [ ] **Step 4: Write minimal implementation**

```python
# smd/config.py
"""Configuration loading. Every tunable lives in config/smd.json, never in code."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "smd.json"


@dataclass(frozen=True)
class Config:
    user_dir: Path
    game_dir: Path
    playset_id: str
    game_version: str
    anchors: frozenset[str]
    fatal_fields: tuple[str, ...]
    fatal_scalar_fields: tuple[str, ...]

    @property
    def descriptor_dir(self) -> Path:
        return self.user_dir / "mod"

    @property
    def launcher_db(self) -> Path:
        return self.user_dir / "launcher-v2.sqlite"

    @property
    def dlc_load(self) -> Path:
        return self.user_dir / "dlc_load.json"


def load_config(path: Path | None = None) -> Config:
    raw = json.loads(Path(path or DEFAULT_CONFIG).read_text(encoding="utf-8"))
    return Config(
        user_dir=Path(raw["user_dir"]),
        game_dir=Path(raw["game_dir"]),
        playset_id=raw["playset_id"],
        game_version=raw["game_version"],
        anchors=frozenset(raw["anchors"]),
        fatal_fields=tuple(raw["fatal_fields"]),
        fatal_scalar_fields=tuple(raw["fatal_scalar_fields"]),
    )
```

Also create `smd/__init__.py` as an empty file, and `pyproject.toml`:

```toml
[project]
name = "stellaris-mod-doctor"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = []

[project.optional-dependencies]
dev = ["pytest>=8"]

[project.scripts]
smd = "smd.cli:main"

[tool.pytest.ini_options]
testpaths = ["tests"]
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_config.py -v`
Expected: 3 passed

- [ ] **Step 6: Commit**

```bash
cd /home/jx-creator/stellaris-mod-doctor
git add pyproject.toml config/smd.json smd/__init__.py smd/config.py tests/test_config.py
git commit -m "feat: config loading with anchors from JSON, never hardcoded"
```

---

### Task 2: Descriptor parser

**Files:**
- Create: `/home/jx-creator/stellaris-mod-doctor/smd/descriptor.py`
- Test: `/home/jx-creator/stellaris-mod-doctor/tests/test_descriptor.py`

**Interfaces:**
- Consumes: nothing (pure text → dict)
- Produces: `parse_descriptor(text: str) -> dict` with keys `name` (str), `path` (str|None), `archive` (str|None), `supported_version` (str|None), `dependencies` (tuple[str, ...]), `replace_paths` (tuple[str, ...]), `tags` (tuple[str, ...]), `remote_file_id` (str|None)

**Background:** A `.mod` descriptor is a small Clausewitz file. Scalars are `key="value"` at column 0. Blocks are `key={ "a" "b" }` possibly spanning lines. `replace_path` may appear multiple times. Real examples from the live data appear in the tests below — copy them verbatim, they are the actual bytes on disk.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_descriptor.py
from smd.descriptor import parse_descriptor

NORMAL = '''name="!!!Universal Resource Patch [2.4+]"
version="4.1.*"
tags={
\t"Fixes"
}
picture="URP.jpg"
supported_version="v4.*.*"
path="/home/jx-creator/.local/share/Steam/steamapps/workshop/content/281990/1595876588"
remote_file_id="1595876588"
'''

ARCHIVE_ONLY = '''name="Hypothetical Stellar Energy"
tags={
\t"Galaxy Generation"
}
picture="starimaginary.jpg"
supported_version="1.8.*"
archive="/home/jx-creator/.local/share/Steam/steamapps/workshop/content/281990/914348460/hypostellarenergy.zip"
remote_file_id="914348460"
'''

WITH_DEPS = '''name="UI Overhaul Dynamic + Gigastructural Engineering"
supported_version="v4.4.*"
path="/tmp/x"
dependencies={
\t"UI Overhaul Dynamic"
\t"UI Overhaul Dynamic + SpeedDial"
\t"Gigastructural Engineering & More (4.4)"
}
'''

WITH_REPLACE = '''name="Total Tech Overhaul"
supported_version="v4.4.*"
path="/tmp/y"
replace_path="common/technology"
replace_path="common/buildings"
'''

NO_VERSION = '''name="Beautiful Universe v2.0"
path="/tmp/z"
'''


def test_parses_normal_directory_mod():
    d = parse_descriptor(NORMAL)
    assert d["name"] == "!!!Universal Resource Patch [2.4+]"
    assert d["path"].endswith("/1595876588")
    assert d["archive"] is None
    assert d["supported_version"] == "v4.*.*"
    assert d["tags"] == ("Fixes",)
    assert d["remote_file_id"] == "1595876588"
    assert d["dependencies"] == ()
    assert d["replace_paths"] == ()


def test_parses_archive_only_mod():
    """1 of 50 live enabled mods has archive= and no path=."""
    d = parse_descriptor(ARCHIVE_ONLY)
    assert d["path"] is None
    assert d["archive"].endswith("hypostellarenergy.zip")


def test_parses_multiline_dependencies_block():
    d = parse_descriptor(WITH_DEPS)
    assert d["dependencies"] == (
        "UI Overhaul Dynamic",
        "UI Overhaul Dynamic + SpeedDial",
        "Gigastructural Engineering & More (4.4)",
    )


def test_parses_repeated_replace_path():
    d = parse_descriptor(WITH_REPLACE)
    assert d["replace_paths"] == ("common/technology", "common/buildings")


def test_missing_supported_version_is_none_not_an_error():
    """1 of 50 live enabled mods omits supported_version entirely."""
    d = parse_descriptor(NO_VERSION)
    assert d["supported_version"] is None
    assert d["name"] == "Beautiful Universe v2.0"


def test_name_containing_braces_and_quotes_does_not_break_block_parsing():
    d = parse_descriptor('name="Mod {weird}"\ntags={\n"A"\n}\npath="/p"\n')
    assert d["name"] == "Mod {weird}"
    assert d["tags"] == ("A",)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_descriptor.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'smd.descriptor'`

- [ ] **Step 3: Write minimal implementation**

```python
# smd/descriptor.py
"""Parse a single .mod descriptor file.

Pure text -> dict. No I/O, no validation, no judgment: callers decide what a
missing field means.
"""
from __future__ import annotations

import re

_SCALAR = r'^[ \t]*{key}\s*=\s*"(?P<v>[^"]*)"'
_BLOCK = r'^[ \t]*{key}\s*=\s*\{{(?P<v>.*?)\}}'


def _scalar(text: str, key: str) -> str | None:
    m = re.search(_SCALAR.format(key=re.escape(key)), text, re.M)
    return m.group("v") if m else None


def _scalar_all(text: str, key: str) -> tuple[str, ...]:
    return tuple(
        m.group("v")
        for m in re.finditer(_SCALAR.format(key=re.escape(key)), text, re.M)
    )


def _block(text: str, key: str) -> tuple[str, ...]:
    m = re.search(_BLOCK.format(key=re.escape(key)), text, re.M | re.S)
    if not m:
        return ()
    return tuple(re.findall(r'"([^"]*)"', m.group("v")))


def parse_descriptor(text: str) -> dict:
    return {
        "name": _scalar(text, "name") or "",
        "path": _scalar(text, "path"),
        "archive": _scalar(text, "archive"),
        "supported_version": _scalar(text, "supported_version"),
        "dependencies": _block(text, "dependencies"),
        "replace_paths": _scalar_all(text, "replace_path"),
        "tags": _block(text, "tags"),
        "remote_file_id": _scalar(text, "remote_file_id"),
    }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_descriptor.py -v`
Expected: 6 passed

- [ ] **Step 5: Verify against all 417 live descriptors**

Note: the `mod/` directory holds 420 entries, but three of them (`pdx_1075`,
`pdx_1167`, `pdx_5105`) are Paradox-hosted mod *directories*, not descriptors.
The `*.mod` glob therefore yields **417** files.

Run:
```bash
cd /home/jx-creator/stellaris-mod-doctor && python -c "
from pathlib import Path
from smd.descriptor import parse_descriptor
d = Path('/home/jx-creator/.local/share/Paradox Interactive/Stellaris/mod')
n = bad = 0
for f in d.glob('*.mod'):
    r = parse_descriptor(f.read_text(encoding='utf-8', errors='replace'))
    n += 1
    if not r['name']: bad += 1; print('NO NAME:', f.name)
    if not r['path'] and not r['archive']: bad += 1; print('NO SOURCE:', f.name)
print(f'parsed {n} descriptors, {bad} problems')
"
```
Expected: `parsed 417 descriptors, 0 problems`. If any descriptor reports a problem, fix the parser — do not special-case the file.

- [ ] **Step 6: Commit**

```bash
cd /home/jx-creator/stellaris-mod-doctor
git add smd/descriptor.py tests/test_descriptor.py
git commit -m "feat: .mod descriptor parser, verified against 420 live descriptors"
```

---

### Task 3: Data model

**Files:**
- Create: `/home/jx-creator/stellaris-mod-doctor/smd/model.py`
- Test: `/home/jx-creator/stellaris-mod-doctor/tests/test_model.py`

**Interfaces:**
- Consumes: nothing
- Produces: frozen dataclasses `Mod`, `DanglingRef`, `Diagnosis`, `Report`, `Plan` — used by every later task. Field names here are binding.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_model.py
import pytest
from smd.model import Mod, DanglingRef, Diagnosis, Report, Plan


def make_mod(**kw):
    base = dict(
        mod_id="id-1", descriptor="mod/ugc_1.mod", name="Test Mod",
        path="/tmp/m", archive=None, supported_version="v4.4.*",
        dependencies=(), replace_paths=(), tags=(), position=0, enabled=True,
    )
    base.update(kw)
    return Mod(**base)


def test_mod_is_frozen_and_hashable():
    m = make_mod()
    with pytest.raises(Exception):
        m.name = "other"
    assert {m: 1}[m] == 1


def test_mod_is_archive_property():
    assert make_mod(path=None, archive="/tmp/a.zip").is_archive is True
    assert make_mod().is_archive is False


def test_dangling_ref_carries_provenance():
    """A verdict without provenance is unactionable — the solver needs the mod."""
    r = DanglingRef(key="tech_agrarian_goods",
                    file="common/starbase_buildings/00_orbital_ring_buildings.txt",
                    provider="Expanded Starbases", field="prerequisites")
    assert r.provider == "Expanded Starbases"
    assert r.key == "tech_agrarian_goods"


def test_plan_records_both_order_and_disables():
    p = Plan(order=("A", "B"), disabled=("C",), rationale={"C": "fatal ref"})
    assert p.order == ("A", "B")
    assert p.disabled == ("C",)
    assert p.rationale["C"] == "fatal ref"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_model.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'smd.model'`

- [ ] **Step 3: Write minimal implementation**

```python
# smd/model.py
"""Shared record types. No logic lives here."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Mod:
    mod_id: str                       # sqlite playsets_mods.modId
    descriptor: str                   # "mod/ugc_1595876588.mod" (= mods.gameRegistryId)
    name: str                         # from the descriptor; sqlite mods.name is NULL
    path: str | None                  # directory form
    archive: str | None               # zip form
    supported_version: str | None     # absent for at least one live mod
    dependencies: tuple[str, ...]     # soft load-after hints, matched by display name
    replace_paths: tuple[str, ...]
    tags: tuple[str, ...]
    position: int
    enabled: bool

    @property
    def is_archive(self) -> bool:
        return self.path is None and self.archive is not None


@dataclass(frozen=True)
class DanglingRef:
    key: str        # e.g. "tech_agrarian_goods"
    file: str       # relative path within the merged tree
    provider: str   # name of the mod whose copy of `file` won the merge
    field: str      # "prerequisites" | "technology" | ...


@dataclass(frozen=True)
class Diagnosis:
    """Per-mod findings."""
    mod_name: str
    fatal: tuple[DanglingRef, ...] = ()
    stale_version: bool = False
    stale_patch: bool = False
    orphaned_deps: tuple[str, ...] = ()
    dependent_count: int = 0
    file_count: int = 0


@dataclass(frozen=True)
class Report:
    """Whole-playset findings."""
    fatal: tuple[DanglingRef, ...]
    resolved_refs: int          # fatal-class references that resolved correctly.
                                # NOT the game's "cosmetic" log errors — see spec §4.4.
    per_mod: dict[str, Diagnosis] = field(default_factory=dict)
    nuked: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def is_clean(self) -> bool:
        return len(self.fatal) == 0


@dataclass(frozen=True)
class Plan:
    order: tuple[str, ...]                  # mod names, load order
    disabled: tuple[str, ...]               # mod names turned off
    rationale: dict[str, str] = field(default_factory=dict)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_model.py -v`
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
cd /home/jx-creator/stellaris-mod-doctor
git add smd/model.py tests/test_model.py
git commit -m "feat: shared record types"
```

---

### Task 4: Inventory — sqlite playset + descriptors → Mod records

**Files:**
- Create: `/home/jx-creator/stellaris-mod-doctor/smd/inventory.py`
- Test: `/home/jx-creator/stellaris-mod-doctor/tests/test_inventory.py`

**Interfaces:**
- Consumes: `Config` (Task 1), `parse_descriptor` (Task 2), `Mod` (Task 3)
- Produces: `load_inventory(cfg: Config) -> list[Mod]` returning **all** playset rows (enabled and disabled) sorted by `position`

**Background:** The join is `playsets_mods.modId → mods.id`, then `mods.gameRegistryId` gives the descriptor relative path. `mods.name` is NULL for every row, so names come from the descriptor. Open the database read-only via a URI so a running launcher cannot be disturbed.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_inventory.py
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_inventory.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'smd.inventory'`

- [ ] **Step 3: Write minimal implementation**

```python
# smd/inventory.py
"""Read the launcher playset and mod descriptors into Mod records."""
from __future__ import annotations

import sqlite3

from .config import Config
from .descriptor import parse_descriptor
from .model import Mod

_QUERY = """
SELECT pm.modId, pm.enabled, pm.position, m.gameRegistryId
FROM playsets_mods pm
JOIN mods m ON m.id = pm.modId
WHERE pm.playsetId = ?
ORDER BY pm.position
"""


def load_inventory(cfg: Config) -> list[Mod]:
    """All rows of the playset, enabled and disabled, ordered by position."""
    uri = f"file:{cfg.launcher_db}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        rows = conn.execute(_QUERY, (cfg.playset_id,)).fetchall()

    mods: list[Mod] = []
    for mod_id, enabled, position, registry_id in rows:
        if not registry_id:
            continue
        descriptor_file = cfg.user_dir / registry_id
        if not descriptor_file.exists():
            continue
        d = parse_descriptor(descriptor_file.read_text(encoding="utf-8", errors="replace"))
        mods.append(Mod(
            mod_id=mod_id,
            descriptor=registry_id,
            name=d["name"],
            path=d["path"],
            archive=d["archive"],
            supported_version=d["supported_version"],
            dependencies=d["dependencies"],
            replace_paths=d["replace_paths"],
            tags=d["tags"],
            position=position if position is not None else 0,
            enabled=bool(enabled),
        ))
    return mods
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_inventory.py -v`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
cd /home/jx-creator/stellaris-mod-doctor
git add smd/inventory.py tests/test_inventory.py
git commit -m "feat: inventory reader joining sqlite playset to .mod descriptors"
```

---

### Task 5: ModSource — uniform access to directory and zip mods

**Files:**
- Create: `/home/jx-creator/stellaris-mod-doctor/smd/source.py`
- Test: `/home/jx-creator/stellaris-mod-doctor/tests/test_source.py`

**Interfaces:**
- Consumes: `Mod` (Task 3)
- Produces: `open_source(mod: Mod) -> ModSource`, and `ModSource` with `.files() -> list[str]` (relative POSIX paths) and `.read(relpath: str) -> str`. Also `open_vanilla(game_dir: Path) -> ModSource`.

**Why this exists:** one of the 50 live enabled mods (`Hypothetical Stellar Energy`) ships as a `.zip`. If the overlay cannot read it, its definitions look absent, which can produce a **false FATAL** and cause the autopilot to disable an innocent mod. This is the highest-severity correctness risk in the tool.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_source.py
import zipfile
import pytest
from smd.model import Mod
from smd.source import open_source, open_vanilla


def make_mod(**kw):
    base = dict(mod_id="i", descriptor="d", name="n", path=None, archive=None,
                supported_version=None, dependencies=(), replace_paths=(),
                tags=(), position=0, enabled=True)
    base.update(kw)
    return Mod(**base)


def test_directory_source_lists_and_reads(tmp_path):
    (tmp_path / "common" / "technology").mkdir(parents=True)
    (tmp_path / "common" / "technology" / "t.txt").write_text("tech_a = {}\n")
    src = open_source(make_mod(path=str(tmp_path)))
    assert "common/technology/t.txt" in src.files()
    assert src.read("common/technology/t.txt") == "tech_a = {}\n"


def test_zip_source_lists_and_reads(tmp_path):
    z = tmp_path / "m.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("common/technology/t.txt", "tech_b = {}\n")
    src = open_source(make_mod(archive=str(z)))
    assert "common/technology/t.txt" in src.files()
    assert src.read("common/technology/t.txt") == "tech_b = {}\n"


def test_zip_directory_entries_are_not_listed_as_files(tmp_path):
    z = tmp_path / "m.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("common/", "")
        zf.writestr("common/a.txt", "x")
    assert open_source(make_mod(archive=str(z))).files() == ["common/a.txt"]


def test_paths_are_posix_relative_with_no_leading_slash(tmp_path):
    (tmp_path / "common").mkdir()
    (tmp_path / "common" / "a.txt").write_text("x")
    for f in open_source(make_mod(path=str(tmp_path))).files():
        assert not f.startswith("/")
        assert "\\" not in f


def test_missing_source_yields_empty_rather_than_raising(tmp_path):
    """A broken subscription must not abort the whole scan."""
    src = open_source(make_mod(path=str(tmp_path / "does-not-exist")))
    assert src.files() == []


def test_the_live_archive_mod_is_readable():
    """Regression: this exact mod is the reason ModSource exists."""
    m = make_mod(
        name="Hypothetical Stellar Energy",
        archive="/home/jx-creator/.local/share/Steam/steamapps/workshop/content/281990/914348460/hypostellarenergy.zip",
    )
    files = open_source(m).files()
    assert len(files) > 0, "live archive mod must yield files, else false FATALs follow"


def test_vanilla_source_reads_the_game_directory():
    src = open_vanilla("/home/jx-creator/.local/share/Steam/steamapps/common/Stellaris")
    files = src.files()
    assert any(f.startswith("common/technology/") for f in files)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_source.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'smd.source'`

- [ ] **Step 3: Write minimal implementation**

```python
# smd/source.py
"""Uniform read access to mod content, whether it is a directory or a zip.

Only files under these roots are of interest; everything else (art, music,
thumbnails) is skipped to keep scans fast.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

INTERESTING_ROOTS = ("common/", "events/", "localisation/")


def _interesting(rel: str) -> bool:
    return rel.startswith(INTERESTING_ROOTS) and rel.endswith(".txt")


class ModSource:
    def files(self) -> list[str]:
        raise NotImplementedError

    def read(self, relpath: str) -> str:
        raise NotImplementedError


class _DirSource(ModSource):
    def __init__(self, root: Path):
        self.root = Path(root)

    def files(self) -> list[str]:
        if not self.root.is_dir():
            return []
        out = []
        for p in self.root.rglob("*.txt"):
            if not p.is_file():
                continue
            rel = p.relative_to(self.root).as_posix()
            if _interesting(rel):
                out.append(rel)
        return sorted(out)

    def read(self, relpath: str) -> str:
        return (self.root / relpath).read_text(encoding="utf-8", errors="replace")


class _ZipSource(ModSource):
    def __init__(self, archive: Path):
        self.archive = Path(archive)

    def files(self) -> list[str]:
        if not self.archive.is_file() or not zipfile.is_zipfile(self.archive):
            return []
        with zipfile.ZipFile(self.archive) as zf:
            return sorted(
                i.filename for i in zf.infolist()
                if not i.is_dir() and _interesting(i.filename)
            )

    def read(self, relpath: str) -> str:
        with zipfile.ZipFile(self.archive) as zf:
            return zf.read(relpath).decode("utf-8", errors="replace")


class _EmptySource(ModSource):
    def files(self) -> list[str]:
        return []

    def read(self, relpath: str) -> str:
        raise FileNotFoundError(relpath)


def open_source(mod) -> ModSource:
    if mod.path:
        return _DirSource(Path(mod.path))
    if mod.archive:
        return _ZipSource(Path(mod.archive))
    return _EmptySource()


def open_vanilla(game_dir) -> ModSource:
    return _DirSource(Path(game_dir))
```

Note: `test_zip_directory_entries_are_not_listed_as_files` writes `common/a.txt`, which
`_interesting` rejects because it is not under a `.txt` path beginning with an
interesting root — it *is* `common/a.txt`, which starts with `common/` and ends `.txt`,
so it passes. The `common/` directory entry is excluded by `i.is_dir()`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_source.py -v`
Expected: 7 passed

- [ ] **Step 5: Commit**

```bash
cd /home/jx-creator/stellaris-mod-doctor
git add smd/source.py tests/test_source.py
git commit -m "feat: ModSource over directories and zips; closes the false-FATAL risk"
```

---

### Task 6: Overlay — file-level last-wins merge

**Files:**
- Create: `/home/jx-creator/stellaris-mod-doctor/smd/overlay.py`
- Test: `/home/jx-creator/stellaris-mod-doctor/tests/test_overlay.py`

**Interfaces:**
- Consumes: `Mod` (Task 3), `open_source` / `open_vanilla` (Task 5)
- Produces: `build_overlay(mods: list[Mod], game_dir: Path) -> Overlay`; `Overlay` has `.tree: dict[str, tuple[str, ModSource]]` (relpath → (provider name, source)), `.providers: dict[str, list[str]]`, `.shadowed: dict[str, list[str]]`, `.nuked: dict[str, list[str]]`, and `.read(relpath) -> str`

**Note:** this task implements file-level last-wins only. `replace_path` is Task 7.

- [ ] **Step 1: Write the failing test**

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_overlay.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'smd.overlay'`

- [ ] **Step 3: Write minimal implementation**

```python
# smd/overlay.py
"""Merge vanilla + ordered mods into one virtual file tree.

Stellaris merges by relative path, last writer wins. Vanilla is position -1.
"""
from __future__ import annotations

from pathlib import Path

from .model import Mod
from .source import ModSource, open_source, open_vanilla

VANILLA = "VANILLA"


class Overlay:
    def __init__(self):
        self.tree: dict[str, tuple[str, ModSource]] = {}
        self.providers: dict[str, list[str]] = {}
        self.shadowed: dict[str, list[str]] = {}
        self.nuked: dict[str, list[str]] = {}

    def read(self, relpath: str) -> str:
        _, source = self.tree[relpath]
        return source.read(relpath)

    def winner(self, relpath: str) -> str:
        return self.tree[relpath][0]


def build_overlay(mods: list[Mod], game_dir: Path) -> Overlay:
    """`mods` must already be the enabled subset, in load order."""
    ov = Overlay()
    layers: list[tuple[str, ModSource]] = [(VANILLA, open_vanilla(game_dir))]
    layers += [(m.name, open_source(m)) for m in mods]

    for name, source in layers:
        for rel in source.files():
            if rel in ov.tree:
                ov.shadowed.setdefault(rel, []).append(ov.tree[rel][0])
            ov.tree[rel] = (name, source)
            ov.providers.setdefault(rel, []).append(name)
    return ov
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_overlay.py -v`
Expected: 5 passed

- [ ] **Step 5: Verify against the live playset**

Run:
```bash
cd /home/jx-creator/stellaris-mod-doctor && python -c "
from smd.config import load_config
from smd.inventory import load_inventory
from smd.overlay import build_overlay
cfg = load_config()
mods = [m for m in load_inventory(cfg) if m.enabled]
ov = build_overlay(mods, cfg.game_dir)
print('merged files:', len(ov.tree))
for rel in ['common/starbase_buildings/00_orbital_ring_buildings.txt',
            'common/starbase_modules/00_orbital_ring_modules.txt']:
    print(rel, '-> winner:', ov.winner(rel), '| providers:', ov.providers[rel])
"
```
Expected: both files report `winner: Expanded Starbases` and `providers: ['VANILLA', 'Expanded Starbases']`. This reproduces the spec's §1.1 table.

- [ ] **Step 6: Commit**

```bash
cd /home/jx-creator/stellaris-mod-doctor
git add smd/overlay.py tests/test_overlay.py
git commit -m "feat: file-level last-wins overlay merge"
```

---

### Task 7: Overlay — replace_path directory replacement

**Files:**
- Modify: `/home/jx-creator/stellaris-mod-doctor/smd/overlay.py`
- Test: `/home/jx-creator/stellaris-mod-doctor/tests/test_overlay_replace_path.py`

**Interfaces:**
- Consumes: `build_overlay` (Task 6)
- Produces: same signature; `Overlay.nuked` is now populated

**Background:** `replace_path="common/technology"` means: discard every file under that directory contributed by vanilla and by all **earlier** mods. It is directory-level and destructive — far more dangerous than file-level last-wins, and a prime source of dangling references.

**Evidence caveat (spec §6.2):** 0 of the 50 live enabled mods declare `replace_path`. There is no live coverage; these tests are synthetic by necessity.

- [ ] **Step 1: Write the failing test**

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_overlay_replace_path.py -v`
Expected: FAIL — `test_replace_path_discards_earlier_files_in_that_directory` reports 3 files in the tree instead of 1

- [ ] **Step 3: Write the implementation**

Replace the body of `build_overlay` in `smd/overlay.py` with:

```python
def build_overlay(mods: list[Mod], game_dir: Path) -> Overlay:
    """`mods` must already be the enabled subset, in load order."""
    ov = Overlay()
    layers: list[tuple[str, ModSource, tuple[str, ...]]] = [
        (VANILLA, open_vanilla(game_dir), ())
    ]
    layers += [(m.name, open_source(m), m.replace_paths) for m in mods]

    for name, source, replace_paths in layers:
        for raw in replace_paths:
            prefix = raw.rstrip("/") + "/"
            doomed = [rel for rel in ov.tree if rel.startswith(prefix)]
            for rel in doomed:
                del ov.tree[rel]
                ov.providers.pop(rel, None)
                ov.shadowed.pop(rel, None)
            ov.nuked.setdefault(raw.rstrip("/"), []).append(name)

        for rel in source.files():
            if rel in ov.tree:
                ov.shadowed.setdefault(rel, []).append(ov.tree[rel][0])
            ov.tree[rel] = (name, source)
            ov.providers.setdefault(rel, []).append(name)
    return ov
```

- [ ] **Step 4: Run all overlay tests to verify they pass**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_overlay.py tests/test_overlay_replace_path.py -v`
Expected: 10 passed (5 from Task 6 must still pass — the nuke loop is a no-op when `replace_paths` is empty)

- [ ] **Step 5: Commit**

```bash
cd /home/jx-creator/stellaris-mod-doctor
git add smd/overlay.py tests/test_overlay_replace_path.py
git commit -m "feat: replace_path directory replacement in overlay merge"
```

---

### Task 8: scriptdb — comment-aware definition and reference scanning

**Files:**
- Create: `/home/jx-creator/stellaris-mod-doctor/smd/scriptdb.py`
- Test: `/home/jx-creator/stellaris-mod-doctor/tests/test_scriptdb.py`

**Interfaces:**
- Consumes: `Overlay` (Tasks 6–7), `Config` (Task 1)
- Produces:
  - `strip_comments(text: str) -> str`
  - `scan_definitions(overlay: Overlay) -> dict[str, str]` — key → name of the mod that defined it
  - `scan_references(overlay: Overlay, cfg: Config) -> list[tuple[str, str, str, str]]` — `(key, relpath, provider, field)`

**Background:** A definition is a top-level `key = {` at brace depth 0. References live inside `prerequisites = { a b }` blocks and `technology = x` scalars. Stellaris script is comment-heavy; `#` runs to end of line. Stripping comments first is mandatory or commented-out blocks register as real definitions.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_scriptdb.py
from smd.config import Config
from smd.scriptdb import strip_comments, scan_definitions, scan_references


CFG = Config(user_dir=".", game_dir=".", playset_id="x", game_version="4.4.6",
             anchors=frozenset(), fatal_fields=("prerequisites",),
             fatal_scalar_fields=("technology",))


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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_scriptdb.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'smd.scriptdb'`

- [ ] **Step 3: Write minimal implementation**

```python
# smd/scriptdb.py
"""Targeted scanning of merged Stellaris script.

Deliberately NOT a general Clausewitz parser. It recognises exactly two things:
top-level definitions, and the reference constructs the config declares fatal.
Widen this only when a new crash proves a new fatal class.
"""
from __future__ import annotations

import re

from .config import Config

# NOTE: do NOT add a line-anchored definition regex here. `_depth_zero_definitions`
# below deliberately uses an UNANCHORED finditer that tracks brace depth. That is
# what makes a UTF-8 BOM harmless: the BOM sits before the first identifier and
# never participates in the match. A `^`-anchored pattern would silently drop the
# first definition of every BOM'd file -- 84 such files exist in vanilla alone.
_IDENT = re.compile(r'[A-Za-z_][\w.\-]*')


def strip_comments(text: str) -> str:
    """Remove `#` to end of line, except inside double quotes."""
    out = []
    in_quote = False
    for line in text.splitlines(keepends=True):
        buf = []
        i = 0
        while i < len(line):
            ch = line[i]
            if ch == '"':
                in_quote = not in_quote
            elif ch == "#" and not in_quote:
                nl = "\n" if line.endswith("\n") else ""
                buf.append(nl)
                break
            buf.append(ch)
            i += 1
        out.append("".join(buf))
        in_quote = False          # quotes do not span lines in practice
    return "".join(out)


def _depth_zero_definitions(text: str) -> list[str]:
    """Top-level keys only: a `key = {` occurring at brace depth 0."""
    keys = []
    depth = 0
    for m in re.finditer(r'([A-Za-z_][\w.\-]*)\s*=\s*\{|\{|\}', text):
        tok = m.group(0)
        if tok == "}":
            depth = max(0, depth - 1)
        elif tok == "{":
            depth += 1
        else:
            if depth == 0:
                keys.append(m.group(1))
            depth += 1
    return keys


def scan_definitions(overlay) -> dict[str, str]:
    """key -> name of the mod whose winning file defines it."""
    defs: dict[str, str] = {}
    for rel in overlay.tree:
        if not rel.startswith("common/"):
            continue
        text = strip_comments(overlay.read(rel))
        for key in _depth_zero_definitions(text):
            defs.setdefault(key, overlay.winner(rel))
    return defs


def scan_references(overlay, cfg: Config) -> list[tuple[str, str, str, str]]:
    """(key, relpath, provider, field) for every fatal-class reference."""
    refs: list[tuple[str, str, str, str]] = []
    block_res = {
        f: re.compile(re.escape(f) + r'\s*=\s*\{(.*?)\}', re.S)
        for f in cfg.fatal_fields
    }
    scalar_res = {
        f: re.compile(r'(?<![\w.\-])' + re.escape(f) + r'\s*=\s*"?([A-Za-z_][\w.\-]*)"?')
        for f in cfg.fatal_scalar_fields
    }

    for rel in overlay.tree:
        if not rel.startswith("common/"):
            continue
        text = strip_comments(overlay.read(rel))
        provider = overlay.winner(rel)
        for fname, rx in block_res.items():
            for m in rx.finditer(text):
                for ident in _IDENT.findall(m.group(1)):
                    refs.append((ident, rel, provider, fname))
        for fname, rx in scalar_res.items():
            for m in rx.finditer(text):
                refs.append((m.group(1), rel, provider, fname))
    return refs
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_scriptdb.py -v`
Expected: 10 passed

- [ ] **Step 5: Commit**

```bash
cd /home/jx-creator/stellaris-mod-doctor
git add smd/scriptdb.py tests/test_scriptdb.py
git commit -m "feat: comment-aware definition and reference scanning"
```

---

### Task 9: diagnose — FATAL / COSMETIC classification and per-mod verdicts

**Files:**
- Create: `/home/jx-creator/stellaris-mod-doctor/smd/diagnose.py`
- Test: `/home/jx-creator/stellaris-mod-doctor/tests/test_diagnose.py`

**Interfaces:**
- Consumes: `Overlay`, `scan_definitions`, `scan_references`, `Config`, `Mod`, `Report`, `Diagnosis`, `DanglingRef`
- Produces: `diagnose(overlay: Overlay, mods: list[Mod], cfg: Config) -> Report`

**The FATAL rule (spec §1.2):** a reference is FATAL when its key is undefined **and** it was found in a `fatal_fields` / `fatal_scalar_fields` construct. Everything else undefined is COSMETIC and counted only. Per spec §2, this set is deliberately narrow.

**Stale detection (spec §3.4):** `stale_version` when the declared major version is below the game's major. `stale_patch` when a mod declares dependencies and **none** resolve to an installed mod name.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_diagnose.py
from smd.config import Config
from smd.model import Mod
from smd.diagnose import diagnose, major_of

CFG = Config(user_dir=".", game_dir=".", playset_id="x", game_version="4.4.6",
             anchors=frozenset(), fatal_fields=("prerequisites",),
             fatal_scalar_fields=("technology",))


class FakeOverlay:
    def __init__(self, files):
        self._f = files
        self.tree = {k: (v[0], None) for k, v in files.items()}
        self.nuked = {}

    def read(self, rel):
        return self._f[rel][1]

    def winner(self, rel):
        return self._f[rel][0]


def mk(name, **kw):
    base = dict(mod_id=name, descriptor=f"mod/{name}.mod", name=name, path="/tmp",
                archive=None, supported_version="v4.4.*", dependencies=(),
                replace_paths=(), tags=(), position=0, enabled=True)
    base.update(kw)
    return Mod(**base)


def test_major_of_handles_the_live_version_string_forms():
    assert major_of("v4.4.*") == 4
    assert major_of("4.4.*") == 4
    assert major_of("v4.*.*") == 4
    assert major_of("3.0.*") == 3
    assert major_of("2.8.1") == 2
    assert major_of("v3.14.*") == 3
    assert major_of(None) is None


def test_undefined_prerequisite_is_fatal():
    ov = FakeOverlay({"common/b/b.txt": ("ModB", "x = { prerequisites = { tech_ghost } }\n")})
    rep = diagnose(ov, [mk("ModB")], CFG)
    assert len(rep.fatal) == 1
    assert rep.fatal[0].key == "tech_ghost"
    assert rep.fatal[0].provider == "ModB"
    assert not rep.is_clean


def test_defined_prerequisite_is_not_fatal():
    ov = FakeOverlay({
        "common/technology/t.txt": ("ModA", "tech_real = {}\n"),
        "common/b/b.txt": ("ModB", "x = { prerequisites = { tech_real } }\n"),
    })
    rep = diagnose(ov, [mk("ModA"), mk("ModB")], CFG)
    assert rep.fatal == ()
    assert rep.is_clean


def test_definitions_from_any_mod_satisfy_references_from_any_other():
    """The merged tree is flat; provenance does not restrict resolution."""
    ov = FakeOverlay({
        "common/z/z.txt": ("ModZ", "tech_real = {}\n"),
        "common/a/a.txt": ("ModA", "x = { prerequisites = { tech_real } }\n"),
    })
    assert diagnose(ov, [mk("ModA"), mk("ModZ")], CFG).is_clean


def test_fatal_is_attributed_to_the_winning_provider_not_the_definer():
    ov = FakeOverlay({"common/b/b.txt": ("Expanded Starbases",
                                         "x = { prerequisites = { tech_agrarian_goods } }\n")})
    rep = diagnose(ov, [mk("Expanded Starbases")], CFG)
    assert rep.fatal[0].provider == "Expanded Starbases"


def test_stale_version_flagged_for_pre_4_mods():
    ov = FakeOverlay({})
    rep = diagnose(ov, [mk("Old", supported_version="3.0.*")], CFG)
    assert rep.per_mod["Old"].stale_version is True


def test_current_version_mod_not_flagged_stale():
    ov = FakeOverlay({})
    rep = diagnose(ov, [mk("New", supported_version="v4.4.*")], CFG)
    assert rep.per_mod["New"].stale_version is False


def test_missing_supported_version_is_not_flagged_stale():
    """Absent is unknown, not old. Do not punish on absence of evidence."""
    ov = FakeOverlay({})
    rep = diagnose(ov, [mk("Unknown", supported_version=None)], CFG)
    assert rep.per_mod["Unknown"].stale_version is False


def test_stale_patch_when_no_dependency_resolves():
    """Live case: UIOD Multi-Patcher depends on Giga (3.13)/(3.14); only (4.4) exists."""
    ov = FakeOverlay({})
    mods = [mk("Patch", dependencies=("Giga (3.13)", "Giga (3.14)")),
            mk("Giga (4.4)")]
    rep = diagnose(ov, mods, CFG)
    assert rep.per_mod["Patch"].stale_patch is True


def test_not_stale_patch_when_any_dependency_resolves():
    ov = FakeOverlay({})
    mods = [mk("Patch", dependencies=("Missing Mod", "Giga (4.4)")), mk("Giga (4.4)")]
    rep = diagnose(ov, mods, CFG)
    assert rep.per_mod["Patch"].stale_patch is False


def test_no_dependencies_means_not_a_stale_patch():
    ov = FakeOverlay({})
    rep = diagnose(ov, [mk("Standalone")], CFG)
    assert rep.per_mod["Standalone"].stale_patch is False


def test_dependent_count_counts_mods_naming_this_one():
    ov = FakeOverlay({})
    mods = [mk("UIOD"), mk("P1", dependencies=("UIOD",)), mk("P2", dependencies=("UIOD",))]
    rep = diagnose(ov, mods, CFG)
    assert rep.per_mod["UIOD"].dependent_count == 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_diagnose.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'smd.diagnose'`

- [ ] **Step 3: Write minimal implementation**

```python
# smd/diagnose.py
"""Classify the merged tree: what is fatal, what is merely noisy, what is stale."""
from __future__ import annotations

import re

from .config import Config
from .model import DanglingRef, Diagnosis, Mod, Report
from .scriptdb import scan_definitions, scan_references

_MAJOR = re.compile(r'v?(\d+)')


def major_of(supported_version: str | None) -> int | None:
    """Leading major version number, or None when undeclared."""
    if not supported_version:
        return None
    m = _MAJOR.match(supported_version.strip())
    return int(m.group(1)) if m else None


def diagnose(overlay, mods: list[Mod], cfg: Config) -> Report:
    defs = scan_definitions(overlay)
    refs = scan_references(overlay, cfg)

    fatal = tuple(
        DanglingRef(key=key, file=rel, provider=provider, field=field)
        for key, rel, provider, field in refs
        if key not in defs
    )

    # Fatal-class references that resolved correctly. This is NOT the game's
    # "cosmetic" error count (spec §4.4) — counting those would require the
    # general parser spec §4.3 rules out. It exists as a sanity guard: if the
    # classifier ever starts calling everything fatal, this collapses to zero.
    resolved_refs = len(refs) - len(fatal)

    game_major = major_of(cfg.game_version)
    installed = {m.name for m in mods}

    fatal_by_mod: dict[str, list[DanglingRef]] = {}
    for d in fatal:
        fatal_by_mod.setdefault(d.provider, []).append(d)

    dependents: dict[str, int] = {m.name: 0 for m in mods}
    for m in mods:
        for dep in m.dependencies:
            if dep in dependents:
                dependents[dep] += 1

    per_mod: dict[str, Diagnosis] = {}
    for m in mods:
        mod_major = major_of(m.supported_version)
        resolved = [d for d in m.dependencies if d in installed]
        per_mod[m.name] = Diagnosis(
            mod_name=m.name,
            fatal=tuple(fatal_by_mod.get(m.name, ())),
            stale_version=(mod_major is not None
                           and game_major is not None
                           and mod_major < game_major),
            stale_patch=bool(m.dependencies) and not resolved,
            orphaned_deps=tuple(d for d in m.dependencies if d not in installed),
            dependent_count=dependents.get(m.name, 0),
        )

    return Report(
        fatal=fatal,
        resolved_refs=resolved_refs,
        per_mod=per_mod,
        nuked={k: tuple(v) for k, v in getattr(overlay, "nuked", {}).items()},
    )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_diagnose.py -v`
Expected: 12 passed

- [ ] **Step 5: Verify against the live playset — the acceptance test**

Run:
```bash
cd /home/jx-creator/stellaris-mod-doctor && python -c "
from smd.config import load_config
from smd.inventory import load_inventory
from smd.overlay import build_overlay
from smd.diagnose import diagnose
cfg = load_config()
mods = [m for m in load_inventory(cfg) if m.enabled]
ov = build_overlay(mods, cfg.game_dir)
rep = diagnose(ov, mods, cfg)
keys = sorted({d.key for d in rep.fatal})
print('distinct FATAL keys:', len(keys))
for k in keys:
    prov = sorted({d.provider for d in rep.fatal if d.key == k})
    print(' ', k, '<-', prov)
print('stale-version mods:', sum(1 for d in rep.per_mod.values() if d.stale_version))
print('stale-patch mods:  ', sum(1 for d in rep.per_mod.values() if d.stale_patch))
"
```
Expected: `tech_agrarian_goods` and `tech_agrarian_alloys` appear, attributed to
`Expanded Starbases`. `giga_tech_planetary_matter_harvesting` appears if it is reached
through a `prerequisites` construct; if it is not, record that in the output — it means
the narrow rule catches two of the three, which is still sufficient to fix the boot.
**Do not widen `fatal_fields` to chase it** without a new crash proving the class
(spec §2, §8).

- [ ] **Step 6: Commit**

```bash
cd /home/jx-creator/stellaris-mod-doctor
git add smd/diagnose.py tests/test_diagnose.py
git commit -m "feat: FATAL/COSMETIC classification, stale-version and stale-patch verdicts"
```

---

### Task 4B: widen the mod pool to every subscribed mod

**Added mid-execution, by ruling, after Task 9B surfaced a flaw in the data model.**

`load_inventory` read `playsets_mods`, so the tool's world was the 175 mods in the active
playset. But the launcher has two distinct notions of "owned but not active":

| Class | State | Live count | To activate |
|---|---|---|---|
| 1 | In the playset, `enabled=0` | 125 | `UPDATE ... SET enabled=1` |
| 2 | In `mods` only, no `playsets_mods` row | 246 | `INSERT` a new row |

`Acquisition of Technology` is class 1. **`Expanded Governments` — the mod that defines
the keys crashing the game — is class 2**, `status='ready_to_play'` on disk with zero
playset rows. The tool could not see it at all.

Totals: `mods` holds 421 rows, but 4 are unloadable (2 `installation_failed` and 1
`invalid_mod` with NULL `gameRegistryId`, 1 `unsubscribed` whose descriptor was deleted),
so **417** resolve — matching the 417 `.mod` files on disk exactly. The active playset
holds 175.

**Changes required:**

1. **`smd/model.py`** — `Mod` gains a membership flag, defaulted so existing
   construction sites keep working:

   ```python
       in_playset: bool = True     # False: subscribed but no playsets_mods row
   ```

   `position` stays `int`; use `-1` for class-2 mods. The value is meaningless for them
   and `apply` rewrites every position anyway.

2. **`smd/inventory.py`** — `load_inventory` returns ALL subscribed mods via a LEFT JOIN:

   ```sql
   SELECT m.id, m.gameRegistryId, pm.enabled, pm.position
   FROM mods m
   LEFT JOIN playsets_mods pm
          ON pm.modId = m.id AND pm.playsetId = ?
   ```

   `in_playset` is `pm.position IS NOT NULL`; `enabled` is `bool(pm.enabled)` and False
   for class-2. Return playset members first, ordered by `position`, then non-members
   ordered by `name` — deterministic, and it keeps existing position-ordered
   expectations intact for the 175.

3. **`smd/apply.py`** (Task 12) — enabling a class-2 mod requires `INSERT INTO
   playsets_mods (playsetId, modId, enabled, position)`, not `UPDATE`. Use
   `INSERT OR REPLACE` keyed on `(playsetId, modId)` so both classes take one code path.

**Cost:** the candidate scan grows from ~125 to ~371 mods, roughly 19s → 55s. Acceptable
for a one-shot `plan` command; note it in the CLI output so the pause is not mysterious.

---

### Task 9B: enable candidates — mods you own that would fix the breakage

**Added mid-execution, by ruling, after live evidence.** Scanning the real playset
revealed that the crash-causing keys are not deleted content at all:

```
tech_agrarian_goods   = { }   line 685
tech_agrarian_alloys  = { }   line 743
   in: Expanded Governments (1620838511)  common/technology/tech_expanded_pop.txt
   status: SUBSCRIBED but DISABLED
```

`Expanded Starbases` and `Expanded Governments` are a companion pair with only one half
enabled. The same pattern holds for `tech_civil_phanon_application`, defined by the
disabled `Acquisition of Technology` (2178603631). Neither pair declares a `dependencies`
block, so the launcher could not warn.

The original repair loop could only DISABLE. For these two keys the better repair is to
ENABLE — it fixes the crash *and* keeps both mods, which is what "maximum effect" means.

**Files:**
- Modify: `/home/jx-creator/stellaris-mod-doctor/smd/scriptdb.py` (expose one public helper)
- Create: `/home/jx-creator/stellaris-mod-doctor/smd/candidates.py`
- Test: `/home/jx-creator/stellaris-mod-doctor/tests/test_candidates.py`

**Interfaces:**
- Consumes: `Mod` (Task 3), `open_source` (Task 5), `strip_comments` + definition scanning (Task 8)
- Produces: `find_enable_candidates(missing: set[str], mods: list[Mod]) -> dict[str, list[str]]` — missing key → names of DISABLED mods that define it

- [ ] **Step 1: Expose the definition scanner as public API**

`candidates.py` needs the same depth-zero definition logic `scan_definitions` uses, but
against a single text rather than a whole overlay. In `smd/scriptdb.py`, rename the
private `_depth_zero_definitions` to a public `definitions_in_text` and have
`scan_definitions` call it. Behaviour is unchanged; this is a rename plus one call site.

```python
def definitions_in_text(text: str) -> list[str]:
    """Top-level keys only: a `key = {` occurring at brace depth 0.

    Deliberately UNANCHORED (see the note at the top of this module) so a
    UTF-8 BOM cannot hide the first definition in a file.
    """
```

- [ ] **Step 2: Write the failing test**

```python
# tests/test_candidates.py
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
```

- [ ] **Step 3: Run test to verify it fails**

Run: `./scripts/test tests/test_candidates.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'smd.candidates'`

- [ ] **Step 4: Write minimal implementation**

```python
# smd/candidates.py
"""Find subscribed-but-disabled mods that would supply a missing definition.

The repair loop's first instinct should be to ENABLE a mod that provides a
missing key rather than DISABLE the mod that references it: enabling adds
content, disabling removes it. Both fix the crash; only one of them costs the
user something.
"""
from __future__ import annotations

from .model import Mod
from .scriptdb import definitions_in_text, strip_comments
from .source import open_source


def find_enable_candidates(missing: set[str], mods: list[Mod]) -> dict[str, list[str]]:
    """missing key -> names of DISABLED mods whose files define that key.

    `mods` is the FULL playset (enabled and disabled). Only disabled mods are
    scanned: an enabled mod already contributed to the merged tree, so if a key
    is still missing, that mod does not supply it.
    """
    out: dict[str, list[str]] = {}
    if not missing:
        return out

    for mod in mods:
        if mod.enabled:
            continue
        source = open_source(mod)
        for rel in source.files():
            if not rel.startswith("common/") or "/inline_scripts/" in rel:
                continue
            try:
                text = strip_comments(source.read(rel))
            except (OSError, KeyError, ValueError):
                continue
            for key in definitions_in_text(text):
                if key in missing:
                    names = out.setdefault(key, [])
                    if mod.name not in names:
                        names.append(mod.name)
    return out
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `./scripts/test tests/test_candidates.py -v` — expect 7 passed.
Run: `./scripts/test -q` — expect 60 passed, no regressions.

- [ ] **Step 6: Live verification — the finding that motivated this task**

```bash
cd /home/jx-creator/stellaris-mod-doctor && PYTHONPATH=. python3 -c "
from smd.config import load_config
from smd.inventory import load_inventory
from smd.overlay import build_overlay
from smd.scriptdb import scan_definitions, scan_references
from smd.candidates import find_enable_candidates
cfg = load_config()
all_mods = load_inventory(cfg)
enabled = [m for m in all_mods if m.enabled]
ov = build_overlay(enabled, cfg.game_dir)
defs = scan_definitions(ov)
missing = {r[0] for r in scan_references(ov, cfg) if r[0] not in defs}
print('missing keys:', len(missing))
for k, names in sorted(find_enable_candidates(missing, all_mods).items()):
    print(f'  {k} -> ENABLE {names}')
"
```

Expected: `tech_agrarian_goods` and `tech_agrarian_alloys` both map to
`['Expanded Governments']`, and `tech_civil_phanon_application` maps to a list
containing `Acquisition of Technology`. The other missing keys have no candidate — they
are genuine breakage with no mod in the library able to fix them. Report the verbatim
output and the wall-clock time (this scans ~125 disabled mods).

- [ ] **Step 7: Commit**

```bash
cd /home/jx-creator/stellaris-mod-doctor
git add smd/candidates.py smd/scriptdb.py tests/test_candidates.py
git commit -m "feat: find disabled mods that would supply missing definitions"
```

---

### Task 10: solve — topological ordering with anchor protection

**Files:**
- Create: `/home/jx-creator/stellaris-mod-doctor/smd/solve.py`
- Test: `/home/jx-creator/stellaris-mod-doctor/tests/test_solve_order.py`

**Interfaces:**
- Consumes: `Mod`, `Config`
- Produces: `topo_sort(mods: list[Mod], cfg: Config) -> list[Mod]`

**Rules:**
1. If mod X declares a dependency on installed mod Y, Y loads **before** X.
2. Unresolvable dependency names are ignored, never errors (spec §3.4).
3. Ties break by name, so runs are reproducible.
4. Cycles are broken by dropping one edge, deterministically, and the drop is recorded.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_solve_order.py
from smd.config import Config
from smd.model import Mod
from smd.solve import topo_sort

CFG = Config(user_dir=".", game_dir=".", playset_id="x", game_version="4.4.6",
             anchors=frozenset({"Anchor"}), fatal_fields=("prerequisites",),
             fatal_scalar_fields=("technology",))


def mk(name, deps=(), position=0):
    return Mod(mod_id=name, descriptor=f"mod/{name}.mod", name=name, path="/tmp",
               archive=None, supported_version="v4.4.*", dependencies=deps,
               replace_paths=(), tags=(), position=position, enabled=True)


def names(mods):
    return [m.name for m in mods]


def test_dependency_loads_before_dependent():
    out = names(topo_sort([mk("Patch", deps=("Base",)), mk("Base")], CFG))
    assert out.index("Base") < out.index("Patch")


def test_unresolvable_dependency_is_ignored_not_an_error():
    """Live data: patches name mods that are not installed. Must not raise."""
    out = names(topo_sort([mk("Patch", deps=("Nonexistent Mod",)), mk("Base")], CFG))
    assert set(out) == {"Patch", "Base"}


def test_transitive_chain_is_respected():
    mods = [mk("C", deps=("B",)), mk("B", deps=("A",)), mk("A")]
    out = names(topo_sort(mods, CFG))
    assert out.index("A") < out.index("B") < out.index("C")


def test_output_is_deterministic_across_input_orderings():
    a = topo_sort([mk("X"), mk("Y"), mk("Z")], CFG)
    b = topo_sort([mk("Z"), mk("Y"), mk("X")], CFG)
    assert names(a) == names(b)


def test_every_input_mod_appears_exactly_once():
    mods = [mk("A"), mk("B", deps=("A",)), mk("C", deps=("A", "B"))]
    out = names(topo_sort(mods, CFG))
    assert sorted(out) == ["A", "B", "C"]


def test_cycle_does_not_hang_and_returns_all_mods():
    mods = [mk("A", deps=("B",)), mk("B", deps=("A",))]
    out = names(topo_sort(mods, CFG))
    assert sorted(out) == ["A", "B"]


def test_anchor_ordering_still_obeys_its_own_dependencies():
    """Anchors are protected from removal, not exempt from ordering."""
    mods = [mk("Anchor", deps=("Lib",)), mk("Lib")]
    out = names(topo_sort(mods, CFG))
    assert out.index("Lib") < out.index("Anchor")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_solve_order.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'smd.solve'`

- [ ] **Step 3: Write minimal implementation**

```python
# smd/solve.py
"""Ordering and repair.

Ordering is a deterministic topological sort over the resolvable dependency
edges. Repair is a bounded loop that disables the lowest-priority non-anchor
mod implicated in a fatal reference, until none remain.
"""
from __future__ import annotations

import heapq

from .config import Config
from .model import Mod


def topo_sort(mods: list[Mod], cfg: Config) -> list[Mod]:
    """Kahn's algorithm, ties broken by name for reproducibility.

    Unresolvable dependency names are dropped: in Stellaris they are soft
    "load after this, if present" hints, not requirements.
    """
    by_name = {m.name: m for m in mods}
    edges: dict[str, set[str]] = {m.name: set() for m in mods}   # name -> prereqs
    for m in mods:
        for dep in m.dependencies:
            if dep in by_name and dep != m.name:
                edges[m.name].add(dep)

    indegree = {n: len(p) for n, p in edges.items()}
    dependents: dict[str, list[str]] = {n: [] for n in edges}
    for name, prereqs in edges.items():
        for p in prereqs:
            dependents[p].append(name)

    ready = [n for n, d in indegree.items() if d == 0]
    heapq.heapify(ready)
    out: list[str] = []
    while ready:
        n = heapq.heappop(ready)
        out.append(n)
        for d in dependents[n]:
            indegree[d] -= 1
            if indegree[d] == 0:
                heapq.heappush(ready, d)

    # Cycle remnant: append deterministically rather than dropping mods.
    remaining = sorted(n for n in edges if n not in out)
    out.extend(remaining)
    return [by_name[n] for n in out]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_solve_order.py -v`
Expected: 7 passed

- [ ] **Step 5: Commit**

```bash
cd /home/jx-creator/stellaris-mod-doctor
git add smd/solve.py tests/test_solve_order.py
git commit -m "feat: deterministic topological ordering with soft dependency semantics"
```

---

### Task 11: solve — the repair loop, and the user-authored priority function

**Files:**
- Modify: `/home/jx-creator/stellaris-mod-doctor/smd/solve.py`
- Test: `/home/jx-creator/stellaris-mod-doctor/tests/test_solve_repair.py`

**Interfaces:**
- Consumes: `topo_sort` (Task 10), `build_overlay` (Tasks 6–7), `diagnose` (Task 9)
- Produces:
  - `priority(mod: Mod, diag: Diagnosis) -> float` — **written by the user**
  - `repair(mods: list[Mod], cfg: Config) -> Plan`

**Model change required by this task.** `Plan` (Task 3) currently has `order`, `disabled`,
`rationale`. The enable-to-repair loop needs a fourth field. Add to `smd/model.py`:

```python
    enabled: tuple[str, ...] = ()      # mods this plan turns ON (see Task 9B)
```

Place it after `disabled` with a default so existing construction sites keep working.

**STOP — user contribution required.** Step 3 of this task adds `priority()` as a stub
that raises `NotImplementedError`. The implementer must **not** write the body. Hand the
prepared call site to the user, as agreed during design. Everything else in this task
proceeds normally.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_solve_repair.py
import pytest
from smd.config import Config
from smd.model import Mod, Diagnosis
from smd.solve import repair, priority


def mk(tmp, name, files, deps=(), supported="v4.4.*"):
    root = tmp / name.replace(" ", "_")
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    root.mkdir(parents=True, exist_ok=True)
    return Mod(mod_id=name, descriptor=f"mod/{name}.mod", name=name, path=str(root),
               archive=None, supported_version=supported, dependencies=deps,
               replace_paths=(), tags=(), position=0, enabled=True)


def cfg_for(tmp, anchors=frozenset()):
    game = tmp / "game"
    game.mkdir(exist_ok=True)
    return Config(user_dir=tmp, game_dir=game, playset_id="x", game_version="4.4.6",
                  anchors=anchors, fatal_fields=("prerequisites",),
                  fatal_scalar_fields=("technology",))


def test_clean_playset_disables_nothing(tmp_path):
    cfg = cfg_for(tmp_path)
    mods = [mk(tmp_path, "A", {"common/technology/t.txt": "tech_a = {}\n"}),
            mk(tmp_path, "B", {"common/b/b.txt": "x = { prerequisites = { tech_a } }\n"})]
    plan = repair(mods, cfg)
    assert plan.disabled == ()
    assert set(plan.order) == {"A", "B"}


def test_mod_with_fatal_reference_is_disabled(tmp_path):
    cfg = cfg_for(tmp_path)
    mods = [mk(tmp_path, "Good", {"common/technology/t.txt": "tech_a = {}\n"}),
            mk(tmp_path, "Bad", {"common/b/b.txt": "x = { prerequisites = { tech_ghost } }\n"})]
    plan = repair(mods, cfg)
    assert plan.disabled == ("Bad",)
    assert "Good" in plan.order
    assert "Bad" not in plan.order


def test_anchor_is_never_disabled(tmp_path):
    cfg = cfg_for(tmp_path, anchors=frozenset({"Anchor"}))
    mods = [mk(tmp_path, "Anchor",
               {"common/b/b.txt": "x = { prerequisites = { tech_ghost } }\n"})]
    plan = repair(mods, cfg)
    assert plan.disabled == ()
    assert "Anchor" in plan.order
    assert "anchor" in plan.rationale.get("__unresolved__", "").lower()


def test_repair_terminates_and_converges(tmp_path):
    """After repair, re-diagnosing the surviving set must yield zero fatal."""
    from smd.overlay import build_overlay
    from smd.diagnose import diagnose
    cfg = cfg_for(tmp_path)
    mods = [mk(tmp_path, "B1", {"common/b/b1.txt": "x = { prerequisites = { g1 } }\n"}),
            mk(tmp_path, "B2", {"common/b/b2.txt": "y = { prerequisites = { g2 } }\n"}),
            mk(tmp_path, "OK", {"common/technology/t.txt": "tech_a = {}\n"})]
    plan = repair(mods, cfg)
    survivors = [m for m in mods if m.name in plan.order]
    rep = diagnose(build_overlay(survivors, cfg.game_dir), survivors, cfg)
    assert rep.is_clean
    assert sorted(plan.disabled) == ["B1", "B2"]


def test_rationale_names_the_offending_key(tmp_path):
    cfg = cfg_for(tmp_path)
    mods = [mk(tmp_path, "Bad", {"common/b/b.txt": "x = { prerequisites = { tech_ghost } }\n"})]
    plan = repair(mods, cfg)
    assert "tech_ghost" in plan.rationale["Bad"]


def test_priority_is_user_authored_and_must_be_implemented():
    """Guard: this test fails until the user writes priority(). That is intended."""
    m = Mod(mod_id="i", descriptor="d", name="n", path="/tmp", archive=None,
            supported_version="v4.4.*", dependencies=(), replace_paths=(),
            tags=(), position=0, enabled=True)
    d = Diagnosis(mod_name="n")
    assert isinstance(priority(m, d), (int, float))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_solve_repair.py -v`
Expected: FAIL with `ImportError: cannot import name 'repair' from 'smd.solve'`

- [ ] **Step 3: Add the repair loop and the priority stub**

Append to `smd/solve.py`:

```python
from .diagnose import diagnose
from .model import Diagnosis, Plan
from .overlay import build_overlay


def priority(mod: Mod, diag: Diagnosis) -> float:
    """Higher = more worth keeping. The lowest scorer is sacrificed first.

    Called only for mods implicated in a FATAL reference and not protected as
    anchors. Whatever this returns decides which of your mods dies.

    Signals available on `mod`:
        mod.supported_version   str | None  e.g. "v4.4.*", "3.0.*", None
        mod.dependencies        tuple[str, ...]
        mod.tags                tuple[str, ...]
        mod.is_archive          bool

    Signals available on `diag`:
        diag.stale_version      bool  declared major below the game's major
        diag.stale_patch        bool  declares dependencies, none installed
        diag.orphaned_deps      tuple[str, ...]
        diag.dependent_count    int   how many enabled mods name this one
        diag.fatal              tuple[DanglingRef, ...]
    """
    raise NotImplementedError(
        "priority() is authored by the user — see the plan, Task 11"
    )


def repair(mods: list[Mod], cfg: Config) -> Plan:
    """Repair the playset until no fatal references remain.

    Each round tries the CHEAPEST repair first:

    1. ENABLE a subscribed-but-disabled mod that supplies a missing definition.
       This fixes the crash while ADDING content, so it is always preferred.
       If enabling makes the diagnosis worse, it is reverted and never retried.
    2. Otherwise DISABLE the lowest-priority non-anchor mod carrying a fatal
       reference.

    `mods` is the FULL playset (enabled and disabled).

    Termination: each round either enables a mod (each at most once -- `tried`
    is never cleared) or disables one from a finite non-anchor set. Both
    quantities are bounded and monotonic, so the loop cannot cycle.
    """
    working = [m for m in mods if m.enabled]
    enabled_extra: list[str] = []
    disabled: list[str] = []
    rationale: dict[str, str] = {}
    tried: set[str] = set()          # enable-candidates already attempted

    def assess(candidate_set):
        ordered = topo_sort(candidate_set, cfg)
        return ordered, diagnose(build_overlay(ordered, cfg.game_dir), ordered, cfg)

    while True:
        ordered, report = assess(working)
        if report.is_clean:
            return Plan(order=tuple(m.name for m in ordered),
                        enabled=tuple(enabled_extra),
                        disabled=tuple(disabled), rationale=rationale)

        missing = {d.key for d in report.fatal}
        candidates = find_enable_candidates(missing, mods)
        live = {m.name for m in working}

        pick = None
        for key in sorted(candidates):
            for name in candidates[key]:
                if name not in tried and name not in live:
                    pick = (key, name)
                    break
            if pick:
                break

        if pick:
            key, name = pick
            tried.add(name)
            mod = next(m for m in mods if m.name == name)
            trial = working + [mod]
            _, trial_report = assess(trial)
            if len(trial_report.fatal) < len(report.fatal):
                working = trial
                enabled_extra.append(name)
                rationale[name] = (
                    f"enabled: defines {key}, which was referenced but undefined. "
                    "Enabling adds content where disabling the referencing mod "
                    "would have removed it."
                )
            else:
                rationale[f"__rejected_enable__{name}"] = (
                    f"enabling {name} for {key} did not reduce fatal references "
                    f"({len(report.fatal)} -> {len(trial_report.fatal)}); reverted"
                )
            continue

        culprits = {d.provider for d in report.fatal}
        eligible = [m for m in working
                    if m.name in culprits and m.name not in cfg.anchors]
        if not eligible:
            rationale["__unresolved__"] = (
                "Remaining fatal references are all provided by anchor mods and no "
                "disabled mod in the library defines the missing keys; a human must "
                "choose. Offending: "
                + ", ".join(sorted({f"{d.provider}:{d.key}" for d in report.fatal}))
            )
            return Plan(order=tuple(m.name for m in ordered),
                        enabled=tuple(enabled_extra),
                        disabled=tuple(disabled), rationale=rationale)

        victim = min(eligible,
                     key=lambda m: (priority(m, report.per_mod[m.name]), m.name))
        keys = sorted({d.key for d in report.fatal if d.provider == victim.name})
        rationale[victim.name] = (
            "disabled: provides files with undefined technology references "
            + ", ".join(keys)
        )
        disabled.append(victim.name)
        working = [m for m in working if m.name != victim.name]
```

- [ ] **Step 4: Run tests — expect the priority failure only**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_solve_repair.py -v`
Expected: `test_clean_playset_disables_nothing` and `test_anchor_is_never_disabled` PASS
(neither reaches `priority()`); the remaining four FAIL with `NotImplementedError`.
**This is the correct state.** Stop and hand off to the user.

- [ ] **Step 5: USER WRITES `priority()`**

Ask the user to replace the `raise NotImplementedError(...)` body in
`smd/solve.py:priority`. Roughly 5–10 lines. Explain the trade-off:

> This is the taste function at the heart of "cut around the overhauls." When two
> non-anchor mods both carry fatal references, whichever scores lower is disabled
> first. Weighting `dependent_count` highly preserves mods other mods rely on, but may
> keep an outdated hub. Weighting `stale_version` / `stale_patch` highly kills old mods
> first, which is usually right but will sacrifice a beloved 3.x mod that still works.

- [ ] **Step 6: Run tests to verify they pass**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_solve_repair.py -v`
Expected: 6 passed

- [ ] **Step 7: Commit**

```bash
cd /home/jx-creator/stellaris-mod-doctor
git add smd/solve.py tests/test_solve_repair.py
git commit -m "feat: repair loop with user-authored priority function"
```

---

### Task 11B: per-playset priority weights

**Added mid-execution, by ruling.** The anchor list was config (OR-4) while `priority()`
was hand-written Python. Both are taste decisions; there was no principled reason to
split them. And a playset is already a declaration of intent — the user has three
(`Initial New playset` 191 rows, `Modded Initial` 175 active, `Modded Secondary` 175),
which can legitimately want different sacrifice rules.

`priority()` becomes generic code reading **weights over normalized signals**, with the
weights living per playset in config.

**Config shape.** `config/smd.json` gains a `playsets` map; `active_playset` selects one.

```json
{
  "user_dir": "...", "game_dir": "...", "game_version": "4.4.6",
  "fatal_fields": ["prerequisites"],
  "fatal_scalar_fields": ["has_technology", "technology"],
  "active_playset": "Modded Initial",
  "playsets": {
    "Modded Initial": {
      "id": "bc8f26b7-dafc-4586-989b-9d1d7cf0e0a4",
      "anchors": ["Gigastructural Engineering & More (4.4)", "..."],
      "weights": {
        "override_ratio": -3.0, "stale_version": -2.0, "stale_patch": -2.0,
        "fatal_count": -1.0, "dependent_count": 1.5, "files_added": 1.0
      }
    }
  }
}
```

**`load_config(path=None, playset=None)`** resolves the selected playset and FLATTENS it,
so `Config.playset_id` and `Config.anchors` keep their existing meaning and the six
modules that consume them need no change. `Config` gains `weights: dict[str, float]` and
`playset_name: str`. This is a boundary change, not a refactor.

**Normalization is mandatory, not optional.** `files_added` ranges 0–1284,
`override_ratio` 0–1, `dependent_count` 0–8. A raw weighted sum is dominated by whichever
signal has the largest units, which makes the weights fiction. Each signal is scaled to
[0, 1] against the CANDIDATE POPULATION of the current repair round (min–max; a
degenerate range maps to 0.0). Booleans are already 0/1 and pass through.

**Signals exposed to weights** (unknown keys in config are an error, not silently
ignored — a typo'd weight name must fail loudly rather than do nothing):
`override_ratio`, `files_added`, `overrides_vanilla`, `overrides_mod`,
`replace_path_count`, `dependent_count`, `fatal_count`, `stale_version`, `stale_patch`.

`override_ratio` is derived: `(overrides_vanilla + overrides_mod) / max(1, files_added +
overrides_vanilla + overrides_mod)`.

**`priority(mod, diag, cfg, population)`** returns `sum(weight * normalized_signal)`.
Higher is more worth keeping; the lowest scorer is sacrificed. The signature gains `cfg`
(for weights) and `population` (for normalization) — update the call site in `repair()`.

---

### Task 11C: `smd tune` — the weight editor

**Added mid-execution, by ruling.** Editing weights as JSON is worse than useless,
because the hard part is not entering a number — it is seeing what the number DOES. A
weight of `-3.0` on `override_ratio` means nothing until you can see which mod it
condemns.

**Files:**
- Create: `/home/jx-creator/stellaris-mod-doctor/smd/tune.py`
- Modify: `/home/jx-creator/stellaris-mod-doctor/smd/cli.py` (add the `tune` subcommand)
- Test: `/home/jx-creator/stellaris-mod-doctor/tests/test_tune.py`

**Environment, verified:** `tkinter` present (Tcl/Tk 8.6), `DISPLAY=:0`,
`XDG_SESSION_TYPE=x11`. `tkinter` is stdlib, so this does not violate the
no-third-party-dependencies constraint. `curses` is also present as a fallback but is
not required.

**The design point that makes it usable: diagnose ONCE, re-score instantly.**
A full diagnosis over 417 mods takes ~35s. Scoring is pure arithmetic over the cached
`Report`. So:

1. On launch, run the pipeline once (`load_inventory` → `topo_sort` → `build_overlay` →
   `diagnose` → `find_enable_candidates`) and hold the `Report` in memory.
2. Every slider movement recomputes only `priority()` over the cached `Diagnosis`
   objects. That must be sub-millisecond — no re-scan, no re-merge, no disk access.

**Window contents:**
- **Playset selector** (dropdown, from `config.playsets`). Switching re-loads that
  playset's saved weights and re-runs the pipeline.
- **One slider per signal**, range −5.0 … +5.0, step 0.1, labelled with the current
  value: `override_ratio`, `files_added`, `overrides_vanilla`, `overrides_mod`,
  `replace_path_count`, `dependent_count`, `fatal_count`, `stale_version`,
  `stale_patch`.
- **Live ranked table** of the mods `priority()` would actually judge — those carrying
  fatal references, excluding anchors. Columns: score, mod name, and the raw signal
  values behind it. Sorted ascending, so **the top row is the mod that dies first**, and
  it is highlighted. This is the whole point of the window.
- **An "enabled instead" panel** listing dangling keys resolvable by enabling a
  subscribed mod, with the mod named. These never reach `priority()` — showing them
  prevents the user tuning weights to solve a problem the loop does not have.
- **Anchors shown but greyed**, with their scores, so it is visible that they are
  excluded by protection rather than by score.
- **Save** writes the weights back to `config/smd.json` under the selected playset,
  preserving key order and indentation. **Revert** restores the last saved values.

**Headless behaviour:** if `tkinter` import fails or no display is available, `smd tune`
must print the ranked table to stdout with the config's saved weights and exit 0 — not
traceback. The table is the useful part; the sliders are the convenience.

**Testing.** Do NOT attempt to drive the GUI. Extract the logic into pure functions and
test those:
- `rank_candidates(report, cfg, population) -> list[tuple[float, str, dict]]` — the
  ranked table's contents. Test that ordering follows weights, that a weight of 0.0 on
  a signal removes its influence, and that flipping the sign of a weight reverses the
  relative order of two mods differing only in that signal.
- `save_weights(cfg_path, playset_name, weights) -> None` — test round-trip against a
  `tmp_path` copy, and that unrelated config keys are untouched.
- Assert the GUI module imports without opening a window (guard construction behind
  `if __name__ == "__main__"` / an explicit `launch()` call).

---

### Task 11D: enable-closure + cached definition index

**Added after the first end-to-end live run**, which disabled `Expanded Starbases` —
the exact outcome the enable path existed to prevent.

**What went wrong.** The greedy loop accepted an enable only if it strictly reduced the
fatal count. Enabling `Expanded Governments` fixed the 2 agrarian keys but introduced 6
of its own (13 -> 16), so it reverted and fell back to disabling. But 5 of those 6 are
supplied by `Real Space - New Frontiers`, which the user also owns. One-step lookahead
cannot see through a local dip.

**Measured closure** (prototype, `index built: 64058 keys from 367 mods in 21.4s`):

```
round 1: enabled=50 fatal=13 keys=7  -> add Expanded Governments, Acquisition of Technology
round 2: enabled=52 fatal=14 keys=10 -> add Real Space - New Frontiers, Real Space - Planetary Exploration
round 3: enabled=54 fatal=8  keys=5  -> add []            (fixpoint)
```

Greedy: enable 1, disable 3, 1 key unresolved. Closure: enable 4, disable 0, 5 unresolved.

**Two changes.**

1. **`build_definition_index(mods) -> dict[str, list[str]]`** in `smd/candidates.py`:
   key -> names of not-enabled mods defining it, built ONCE (~21s). `find_enable_candidates`
   gains `index=None` and uses it when supplied. This is the caching fix: the old loop
   re-scanned ~367 mods every round, so cost was `rounds x 35s`.

2. **`repair()` becomes two-phase.** Phase 1 is a monotone enable-closure to fixpoint:
   each round, add every not-live mod supplying a currently-missing key; stop when a
   round adds nothing. Each mod enters at most once, so it terminates. The
   revert-if-worse guard is REMOVED — traversing a locally-worse state is the point.
   Phase 2 is the existing disable loop over whatever fatal references remain.

   Bounded by `max_enables` (config, default 25) so a runaway closure cannot silently
   activate half the library; on reaching the bound it stops and reports.

**Why a fixpoint rather than deeper greedy:** "did the count drop this round" is a claim
about a step. "here is a reachable state where nothing further can be added" is a claim
about a destination, and it is the one that is actually checkable.

---

### Task 12: apply — backup, write, revert

**Files:**
- Create: `/home/jx-creator/stellaris-mod-doctor/smd/apply.py`
- Test: `/home/jx-creator/stellaris-mod-doctor/tests/test_apply.py`

**Interfaces:**
- Consumes: `Config`, `Plan`, `Mod`
- Produces:
  - `backup(cfg: Config, stamp: str) -> Path`
  - `apply_plan(cfg: Config, mods: list[Mod], plan: Plan, stamp: str) -> Path` — returns the backup dir
  - `revert(cfg: Config, backup_dir: Path | None = None) -> Path`
  - `launcher_running() -> bool`

**Critical:** positions must be rewritten for **all** playset rows, not just the enabled
ones. The live playset has 50 enabled mods spread across positions 0–173 out of 175 rows;
renumbering only the enabled subset scrambles the disabled ones (spec §3.2).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_apply.py
import json
import shutil
import sqlite3
import pytest
from pathlib import Path
from smd.config import load_config, Config
from smd.inventory import load_inventory
from smd.model import Plan
from smd.apply import apply_plan, revert, backup

LIVE = load_config()


@pytest.fixture
def sandbox(tmp_path):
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


def test_backup_copies_both_files(sandbox):
    d = backup(sandbox, "STAMP")
    assert (d / "launcher-v2.sqlite").exists()
    assert (d / "dlc_load.json").exists()


def test_apply_writes_new_positions_contiguously(sandbox):
    mods = load_inventory(sandbox)
    enabled = [m for m in mods if m.enabled]
    plan = Plan(order=tuple(m.name for m in reversed(enabled)), disabled=())
    apply_plan(sandbox, mods, plan, "STAMP")
    rows = read_rows(sandbox)
    positions = sorted(p for p, _ in rows.values())
    assert positions == list(range(len(rows))), "all rows renumbered, no gaps"


def test_apply_preserves_all_playset_rows(sandbox):
    mods = load_inventory(sandbox)
    before = len(read_rows(sandbox))
    plan = Plan(order=tuple(m.name for m in mods if m.enabled), disabled=())
    apply_plan(sandbox, mods, plan, "STAMP")
    assert len(read_rows(sandbox)) == before == 175


def test_apply_disables_the_named_mods(sandbox):
    mods = load_inventory(sandbox)
    enabled = [m for m in mods if m.enabled]
    victim = next(m for m in enabled if m.name == "Expanded Starbases")
    plan = Plan(order=tuple(m.name for m in enabled if m.name != victim.name),
                disabled=("Expanded Starbases",))
    apply_plan(sandbox, mods, plan, "STAMP")
    rows = read_rows(sandbox)
    assert rows[victim.mod_id][1] == 0, "victim must be disabled"
    assert sum(1 for _, e in rows.values() if e) == 49


def test_apply_rewrites_dlc_load_json_to_match(sandbox):
    mods = load_inventory(sandbox)
    enabled = [m for m in mods if m.enabled]
    plan = Plan(order=tuple(m.name for m in enabled if m.name != "Expanded Starbases"),
                disabled=("Expanded Starbases",))
    apply_plan(sandbox, mods, plan, "STAMP")
    data = json.loads((sandbox.dlc_load).read_text())
    assert len(data["enabled_mods"]) == 49
    es = next(m for m in mods if m.name == "Expanded Starbases")
    assert es.descriptor not in data["enabled_mods"]


def test_revert_restores_the_previous_state(sandbox):
    before_rows = read_rows(sandbox)
    before_json = (sandbox.dlc_load).read_text()
    mods = load_inventory(sandbox)
    plan = Plan(order=tuple(m.name for m in mods if m.enabled)[:10],
                disabled=tuple(m.name for m in mods if m.enabled)[10:])
    apply_plan(sandbox, mods, plan, "STAMP")
    assert read_rows(sandbox) != before_rows
    revert(sandbox)
    assert read_rows(sandbox) == before_rows
    assert (sandbox.dlc_load).read_text() == before_json


def test_revert_json_records_prior_state(sandbox):
    mods = load_inventory(sandbox)
    plan = Plan(order=tuple(m.name for m in mods if m.enabled), disabled=())
    d = apply_plan(sandbox, mods, plan, "STAMP")
    rj = json.loads((d / "revert.json").read_text())
    assert len(rj["rows"]) == 175
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_apply.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'smd.apply'`

- [ ] **Step 3: Write minimal implementation**

```python
# smd/apply.py
"""Write the plan back to the launcher.

The launcher database is authoritative: it regenerates dlc_load.json at launch,
so both must be written and the sqlite is the one that persists.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

from .config import Config
from .model import Mod, Plan

BACKUP_ROOT = Path.home() / ".local" / "share" / "stellaris-mod-doctor" / "backups"


def launcher_running() -> bool:
    try:
        out = subprocess.run(["pgrep", "-f", "paradox-launcher"],
                             capture_output=True, text=True, timeout=5)
        return out.returncode == 0
    except Exception:
        return False


def backup(cfg: Config, stamp: str) -> Path:
    d = BACKUP_ROOT / stamp
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy(cfg.launcher_db, d / "launcher-v2.sqlite")
    shutil.copy(cfg.dlc_load, d / "dlc_load.json")
    return d


def apply_plan(cfg: Config, mods: list[Mod], plan: Plan, stamp: str) -> Path:
    if launcher_running():
        raise RuntimeError("The Paradox launcher is running. Close it and retry.")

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

    # All rows are renumbered: enabled first in plan order, then everything else
    # in its previous relative order. Renumbering only the enabled subset would
    # scramble the disabled mods (positions are sparse in the live data).
    prior_order = {r[0]: (r[1] if r[1] is not None else 0) for r in prior}
    others = sorted((r[0] for r in prior if r[0] not in enabled_set),
                    key=lambda mid: prior_order[mid])
    final = enabled_ids + others

    with sqlite3.connect(cfg.launcher_db) as conn:
        for pos, mod_id in enumerate(final):
            conn.execute(
                "UPDATE playsets_mods SET position=?, enabled=? "
                "WHERE playsetId=? AND modId=?",
                (pos, 1 if mod_id in enabled_set else 0, cfg.playset_id, mod_id))
        conn.commit()

    cfg.dlc_load.write_text(json.dumps({
        "enabled_mods": [by_name[n].descriptor for n in plan.order if n in by_name],
        "disabled_dlcs": [],
    }))
    return d


def revert(cfg: Config, backup_dir: Path | None = None) -> Path:
    d = backup_dir or max(BACKUP_ROOT.iterdir(), key=lambda p: p.name)
    shutil.copy(d / "launcher-v2.sqlite", cfg.launcher_db)
    shutil.copy(d / "dlc_load.json", cfg.dlc_load)
    return d
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_apply.py -v`
Expected: 7 passed

- [ ] **Step 5: Commit**

```bash
cd /home/jx-creator/stellaris-mod-doctor
git add smd/apply.py tests/test_apply.py
git commit -m "feat: backup, apply, and revert against the launcher database"
```

---

### Task 13: CLI and the live acceptance test

**Files:**
- Create: `/home/jx-creator/stellaris-mod-doctor/smd/cli.py`
- Create: `/home/jx-creator/stellaris-mod-doctor/tests/test_acceptance_live.py`
- Create: `/home/jx-creator/stellaris-mod-doctor/README.md`

**Interfaces:**
- Consumes: everything
- Produces: `main(argv: list[str] | None = None) -> int`; subcommands `scan`, `plan`, `apply`, `revert`, `explain`

**These are the spec §6.1 assertions.** They run against the live playset, in a sandbox
copy — the real database is never touched.

- [ ] **Step 1: Write the failing acceptance test**

```python
# tests/test_acceptance_live.py
"""Spec §6.1 — the live playset is the primary regression test."""
import shutil
import pytest
from smd.config import load_config, Config
from smd.inventory import load_inventory
from smd.overlay import build_overlay
from smd.diagnose import diagnose
from smd.solve import repair

LIVE = load_config()


@pytest.fixture(scope="module")
def live_report():
    mods = [m for m in load_inventory(LIVE) if m.enabled]
    return mods, diagnose(build_overlay(mods, LIVE.game_dir), mods, LIVE)


def test_assertion_1_fatal_references_are_detected(live_report):
    _, rep = live_report
    assert len(rep.fatal) > 0, "the playset crashes; the tool must say why"


def test_assertion_2_the_expected_keys_are_among_the_fatal_set(live_report):
    _, rep = live_report
    keys = {d.key for d in rep.fatal}
    assert "tech_agrarian_goods" in keys
    assert "tech_agrarian_alloys" in keys


def test_assertion_3_expanded_starbases_is_implicated(live_report):
    _, rep = live_report
    providers = {d.provider for d in rep.fatal}
    assert "Expanded Starbases" in providers


def test_assertion_4_plan_disables_no_anchor():
    mods = [m for m in load_inventory(LIVE) if m.enabled]
    plan = repair(mods, LIVE)
    assert not (set(plan.disabled) & LIVE.anchors), \
        f"anchors were sacrificed: {set(plan.disabled) & LIVE.anchors}"


def test_assertion_5_the_plan_converges_to_a_clean_boot():
    """The real proof: after applying its own plan, the tool finds zero fatal."""
    mods = [m for m in load_inventory(LIVE) if m.enabled]
    plan = repair(mods, LIVE)
    survivors = [m for m in mods if m.name in plan.order]
    rep = diagnose(build_overlay(survivors, LIVE.game_dir), survivors, LIVE)
    assert rep.is_clean, f"still fatal after repair: {rep.fatal[:5]}"


def test_assertion_6_healthy_references_vastly_outnumber_fatal_ones(live_report):
    """Guard against the classifier calling everything fatal.

    Under autopilot a classifier that misclassifies everything would disable the
    entire playset, and every other assertion would still pass. This is the only
    test standing between that bug and a wiped playset.
    """
    _, rep = live_report
    assert rep.resolved_refs > 1000
    assert len(rep.fatal) < rep.resolved_refs


def test_the_live_database_is_never_written_by_a_scan():
    before = LIVE.launcher_db.read_bytes()
    mods = [m for m in load_inventory(LIVE) if m.enabled]
    diagnose(build_overlay(mods, LIVE.game_dir), mods, LIVE)
    assert LIVE.launcher_db.read_bytes() == before
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest tests/test_acceptance_live.py -v`
Expected: FAIL — `repair` raises `NotImplementedError` if `priority()` is still a stub.
If so, complete Task 11 Step 5 first.

- [ ] **Step 3: Write the CLI**

```python
# smd/cli.py
"""Command-line entry point."""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys

from .apply import apply_plan, revert
from .config import load_config
from .diagnose import diagnose
from .inventory import load_inventory
from .overlay import build_overlay
from .solve import repair


def _enabled(cfg):
    return [m for m in load_inventory(cfg) if m.enabled]


def _print_report(rep, mods):
    print(f"{len(mods)} enabled mods")
    print(f"FATAL dangling technology references: {len(rep.fatal)} "
          f"({len({d.key for d in rep.fatal})} distinct keys)")
    for key in sorted({d.key for d in rep.fatal}):
        provs = sorted({d.provider for d in rep.fatal if d.key == key})
        print(f"  {key}  <- {', '.join(provs)}")
    print(f"technology references resolved OK:    {rep.resolved_refs}")
    stale_v = [d.mod_name for d in rep.per_mod.values() if d.stale_version]
    stale_p = [d.mod_name for d in rep.per_mod.values() if d.stale_patch]
    if stale_v:
        print(f"\nstale version ({len(stale_v)}): " + ", ".join(sorted(stale_v)))
    if stale_p:
        print(f"stale patch ({len(stale_p)}): " + ", ".join(sorted(stale_p)))
    if rep.nuked:
        print("\nreplace_path directory replacements:")
        for d, who in sorted(rep.nuked.items()):
            print(f"  {d}  <- {', '.join(who)}")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="smd")
    p.add_argument("--config", default=None)
    p.add_argument("--json", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scan")
    sub.add_parser("plan")
    ap = sub.add_parser("apply")
    ap.add_argument("--yes", action="store_true")
    sub.add_parser("revert")
    ex = sub.add_parser("explain")
    ex.add_argument("mod")

    args = p.parse_args(argv)
    cfg = load_config(args.config)

    if args.cmd == "scan":
        mods = _enabled(cfg)
        rep = diagnose(build_overlay(mods, cfg.game_dir), mods, cfg)
        if args.json:
            print(json.dumps({"fatal": [d.__dict__ for d in rep.fatal],
                              "resolved_refs": rep.resolved_refs}, indent=2))
        else:
            _print_report(rep, mods)
        return 0 if rep.is_clean else 1

    if args.cmd in ("plan", "apply"):
        mods = _enabled(cfg)
        plan = repair(mods, cfg)
        print(f"proposed order: {len(plan.order)} mods")
        print(f"to disable: {len(plan.disabled)}")
        for name in plan.disabled:
            print(f"  - {name}\n      {plan.rationale.get(name, '')}")
        if "__unresolved__" in plan.rationale:
            print("\nUNRESOLVED: " + plan.rationale["__unresolved__"])
        if args.cmd == "plan":
            return 0
        if not args.yes:
            if input("\nWrite this to the launcher? [y/N] ").strip().lower() != "y":
                print("aborted")
                return 1
        stamp = _dt.datetime.now().strftime("%Y%m%dT%H%M%S")
        d = apply_plan(cfg, load_inventory(cfg), plan, stamp)
        print(f"applied. backup: {d}")
        return 0

    if args.cmd == "revert":
        print(f"reverted from {revert(cfg)}")
        return 0

    if args.cmd == "explain":
        mods = _enabled(cfg)
        rep = diagnose(build_overlay(mods, cfg.game_dir), mods, cfg)
        d = rep.per_mod.get(args.mod)
        if d is None:
            print(f"no such enabled mod: {args.mod}")
            return 1
        print(f"{d.mod_name}\n  fatal refs: {len(d.fatal)}")
        for r in d.fatal:
            print(f"    {r.key}  in {r.file}  ({r.field})")
        print(f"  stale_version: {d.stale_version}\n  stale_patch: {d.stale_patch}")
        print(f"  dependent_count: {d.dependent_count}")
        print(f"  orphaned_deps: {', '.join(d.orphaned_deps) or 'none'}")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run the full test suite**

Run: `cd /home/jx-creator/stellaris-mod-doctor && python -m pytest -v`
Expected: all tests pass, including the 7 live acceptance assertions.

- [ ] **Step 5: Exercise the CLI end to end**

Run:
```bash
cd /home/jx-creator/stellaris-mod-doctor
python -m smd.cli scan
python -m smd.cli plan
python -m smd.cli explain "Expanded Starbases"
```
Expected: `scan` exits 1 and names the dangling technology keys; `plan` lists
`Expanded Starbases` among the disables with a rationale; `explain` shows its fatal refs.
Neither command writes anything.

- [ ] **Step 6: Write the README**

```markdown
# stellaris-mod-doctor

Reads a Stellaris mod playset, proves whether it will boot, and reorders or
disables mods until it does — while protecting configured anchor overhauls.

## Usage

    python -m smd.cli scan      # what is broken, and whether it is fatal
    python -m smd.cli plan      # proposed order + disables, writes nothing
    python -m smd.cli apply     # writes it, after a backup and a confirmation
    python -m smd.cli revert    # undo the last apply
    python -m smd.cli explain "Mod Name"

Close the Paradox launcher before `apply`; it will refuse otherwise.

## Configuration

Everything tunable lives in `config/smd.json`: paths, playset id, game version,
the anchor list, and which script fields count as fatal references.

## How it decides

A dangling reference is FATAL only when it reaches the technology prerequisite
graph — the one database Stellaris dereferences unconditionally at init, and
therefore the one where a missing key segfaults instead of logging. Everything
else undefined is counted and ignored.

See `docs/superpowers/specs/` for the full design and `docs/superpowers/plans/`
for the implementation history.
```

- [ ] **Step 7: Commit**

```bash
cd /home/jx-creator/stellaris-mod-doctor
git add smd/cli.py tests/test_acceptance_live.py README.md
git commit -m "feat: CLI and live acceptance suite (spec 6.1)"
```

---

## Plan Self-Review

**Spec coverage:**

| Spec section | Task |
|---|---|
| §3.1 paths, §2 anchors, no hardcoding | 1 |
| §4.1 inventory, descriptor edge cases | 2, 4 |
| §4.1 `Mod` record, §4.4 `Diagnosis` | 3 |
| §3.2 sqlite join, NULL names, sparse positions | 4, 12 |
| §4.2 `ModSource` directory + zip | 5 |
| §4.2 file-level last-wins | 6 |
| §4.2 `replace_path`, §6.2 synthetic tests | 7 |
| §4.3 comment-aware scanning | 8 |
| §1.2 FATAL rule, §3.4 stale detection | 9 |
| §4.5 phase 1 topological sort | 10 |
| §4.5 phase 2 repair loop, `priority()` | 11 |
| §4.6 backup / apply / revert | 12 |
| §5 CLI, §6.1 acceptance assertions | 13 |

Deferred by decision, no task: mutual-exclusion detection (spec §7).

**Placeholder scan:** no TBD/TODO. Every code step contains runnable code. The single
`NotImplementedError` in Task 11 is the deliberate user-contribution gate, and Task 11
Step 4 states the expected failure explicitly.

**Type consistency:** `Mod`, `Diagnosis`, `DanglingRef`, `Report`, `Plan` are defined
once in Task 3 and used with identical field names throughout. `build_overlay(mods,
game_dir)`, `diagnose(overlay, mods, cfg)`, `topo_sort(mods, cfg)`, `repair(mods, cfg)`,
`priority(mod, diag)` keep the same signatures in every task that calls them. The
`FakeOverlay` test double in Tasks 8 and 9 exposes `.tree`, `.read`, `.winner`, `.nuked`
— the same surface the real `Overlay` provides.
