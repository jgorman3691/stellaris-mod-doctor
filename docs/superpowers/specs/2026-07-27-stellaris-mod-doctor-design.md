# stellaris-mod-doctor — Design

**Date:** 2026-07-27
**Status:** Approved for planning
**Target system:** Stellaris 4.4.6 (Pegasus), Linux, Steam, Paradox launcher v2

---

## 1. Problem

A 50-mod Stellaris playset segfaults during database initialisation, before reaching
the main menu. The user wants the mod set read and arranged automatically for maximum
effect.

Load order alone cannot solve it. The observed crash is caused by a *dangling
technology reference*, and the mod responsible is the sole provider of the files
carrying that reference — so it wins the last-writer-wins merge at every position in
the order. The tool must therefore reason about merged **content**, not just sequence.

### 1.1 Observed crash (ground truth)

```
Caught signal 11 (SIGSEGV)
  CPdxArray<CTechnologyUnlock const*, int>::InsertAtEmplace(...)
  CTechnology::AddPrereqFor(CTechnologyUnlock const*)
  CTechnologyPrereqNodeList::AddUnlockToTech(CTechnologyUnlock const&) const
  CTechnologyDatabase::PostReadInitInstance()
  NNullObjAndDatabaseInitUtil::SetupDatabases(...)
  CGameApplication::InitGame()
```

Correlated `error.log` lines:

```
[technology_level.cpp:41]: Invalid technology being referenced: "tech_agrarian_goods"
[technology_level.cpp:41]: Invalid technology being referenced: "tech_agrarian_alloys"
[technology_level.cpp:41]: Invalid technology being referenced: "giga_tech_planetary_matter_harvesting"
```

Verified: none of these three keys is defined by vanilla 4.4.6 or by any of the 50
enabled mods. `tech_agrarian_goods` and `tech_agrarian_alloys` were removed from
vanilla in the 4.x agriculture rework.

Verified provider of the referencing files:

| Relative path | Providers |
|---|---|
| `common/starbase_buildings/00_orbital_ring_buildings.txt` | vanilla, **Expanded Starbases** |
| `common/starbase_modules/00_orbital_ring_modules.txt` | vanilla, **Expanded Starbases** |
| `common/starbase_buildings/00_starbase_buildings.txt` | vanilla, **Expanded Starbases** |

Expanded Starbases ships pre-4.x copies of three vanilla files. Its copies reference
technologies that no longer exist. This is the crash.

### 1.2 Why this class of reference is fatal and others are not

Stellaris resolves script keys in two passes: text into a database, then string keys
into raw pointers ("deferred read"). A failed resolution normally logs
`Failed to deferred read key reference ...` and leaves a null — survivable for
decisions, events, situations, megastructures, economic categories.

`CTechnologyDatabase::PostReadInitInstance()` dereferences those pointers
unconditionally to build the prerequisite tree. A dangling **technology** reference is
therefore fatal where a dangling anything-else is cosmetic.

The live `error.log` is 3.3 MB. Approximately three lines in it matter. Encoding this
distinction is the core value of the tool.

---

## 2. Decisions taken

| Decision | Choice | Rationale |
|---|---|---|
| Authority | **Full autopilot** — reorder *and* disable, with revert | User elected; a 50-mod set is too large to triage by hand |
| Objective | **Protect anchor overhauls, cut around them** | User elected |
| Anchors | Gigastructural Engineering & More; Real Space (4.0, System Scale, Ships in Scaling, New Arcologies, All Unique Systems); Planetary Diversity (Planet View, Gaia Worlds, Ascension Worlds) | User elected. **ACOT is explicitly not an anchor** |
| FATAL rule | **Start narrow** — technology prereq graph only | Derived from one stack trace; widen when a new crash proves a new database, not by guess |
| `replace_path` | **Model it** | User elected. See §6.2 for the evidence caveat |
| Mutual exclusion | **Deferred to v2** | User elected. Report-only, unpredictable false-positive rate; earns nothing until the repair loop is proven |
| Write target | sqlite `playsets_mods`, then `dlc_load.json` | See §3.2 |

---

## 3. Environment facts (verified, not assumed)

### 3.1 Paths

| Thing | Path |
|---|---|
| Game | `/home/jx-creator/.local/share/Steam/steamapps/common/Stellaris` |
| User dir | `/home/jx-creator/.local/share/Paradox Interactive/Stellaris` |
| Descriptors | `<userdir>/mod/ugc_<id>.mod` (420 files) |
| Launcher DB | `<userdir>/launcher-v2.sqlite` |
| Game-read order | `<userdir>/dlc_load.json` |
| Workshop content | `/home/jx-creator/.local/share/Steam/steamapps/workshop/content/281990` (416 mods, 54 GB) |

### 3.2 The launcher database is authoritative, `dlc_load.json` is not

`dlc_load.json` is regenerated from the active playset at launch. A tool that writes
only the JSON has its changes silently reverted. Both must be written; the sqlite is
the one that persists.

Active playset: `Modded Initial` (`bc8f26b7-dafc-4586-989b-9d1d7cf0e0a4`), 175 mods, 50
enabled.

```sql
playsets_mods(playsetId char(36), modId char(36), enabled boolean, position INTEGER)
```

Load order is `ORDER BY position` over rows with `enabled=1`.

Two properties of the live data constrain the reader and writer:

- **`mods.name` is NULL for every row.** Human-readable names exist only in the `.mod`
  descriptors. The join key from sqlite to descriptor (and to `dlc_load.json`) is
  `mods.gameRegistryId`, e.g. `"mod/ugc_1595876588.mod"`.
- **`position` is sparse.** The 50 enabled mods occupy positions 0–173 across 175 rows;
  disabled mods are interleaved. The writer must rewrite positions across **all** rows
  of the playset, not just the enabled subset, or the disabled mods' relative order is
  scrambled.

### 3.3 `mods_dependencies` is empty

The table exists and contains **0 rows**. The launcher never populated it. All
dependency data must be parsed from the `dependencies={...}` block of each `.mod`
descriptor.

### 3.4 `dependencies` semantics

16 of 50 enabled mods declare dependencies. They are **soft, display-name-matched
load-after hints**, and many name mods that are not installed:

- `UI Overhaul Dynamic + Multi-Patcher` → `Gigastructural Engineering & More (3.13)`,
  `(3.14)` — the installed version is `(4.4)`
- Three tradition bridges → `Plentiful Traditions 3.x` — the installed version is
  `4.2.x`

Consequences for the resolver:

1. An unresolvable dependency name is **not an error** — it is a conditional hint.
2. A mod whose dependency set is *entirely* unresolvable is a strong **stale-patch**
   signal. This detector is free and high-precision.

---

## 4. Architecture

Six units. Every inter-unit interface is a plain `dict`/`list`, so each unit runs
standalone against the live playset.

```
inventory ──> overlay ──> scriptdb ──> diagnose ──> solve ──> apply
 (disk →      (order →     (tree →      (defs/refs   (repair   (backup +
  records)     merged       defs+refs)   → verdicts)  loop)     write)
               tree)
```

### 4.1 `inventory.py` — Reader

**Does:** turns disk state into typed `Mod` records. **No judgment.**

Parses each `.mod` descriptor for `name`, `path`, `archive`, `supported_version`,
`dependencies`, `replace_path`, `tags`, `remote_file_id`. Reads the active playset from
sqlite for `position` and `enabled`.

```python
@dataclass(frozen=True)
class Mod:
    mod_id: str              # sqlite playsets_mods.modId
    descriptor: str          # "mod/ugc_1595876588.mod"
    name: str
    path: str | None         # None if archive-only
    archive: str | None
    supported_version: str
    dependencies: tuple[str, ...]
    replace_paths: tuple[str, ...]
    tags: tuple[str, ...]
    position: int
    enabled: bool
```

**Edge cases that exist in the live data and must be handled, not crashed on:**
- `Hypothetical Stellar Energy` has **no `path=`** — archive-only mod.
- `Beautiful Universe v2.0` has **no `supported_version=`**.

### 4.2 `overlay.py` — Merge resolver

**Does:** given an ordered enabled list, produce the merged virtual file tree and the
collision map.

**Mod content lives in one of two forms** and both must be readable, behind a single
`ModSource` interface:

- a **directory** (`path=` in the descriptor) — the common case;
- a **zip archive** (`archive=` in the descriptor) — 1 of the 50 enabled mods
  (`Hypothetical Stellar Energy`).

This is not cosmetic. If the overlay cannot read an archive, that mod's definitions
appear absent, which can produce a **false FATAL** and cause the autopilot to disable an
innocent mod. `ModSource` must be implemented and tested before the merge logic.

Two merge mechanisms, applied in order:

1. **`replace_path`** — a mod declaring `replace_path="common/technology"` causes every
   *earlier* mod's and vanilla's files under that directory to be discarded entirely.
   Directory-level, destructive, applied first.
2. **File-level last-wins** — for surviving files, the last mod in the order providing a
   given relative path wins.

**Outputs:**
```python
tree:       dict[str, str]              # relpath -> absolute path of winner
providers:  dict[str, list[str]]        # relpath -> mod names, in order
shadowed:   dict[str, list[str]]        # relpath -> mods whose copy was discarded
nuked:      dict[str, list[str]]        # replace_path dir -> mods whose files vanished
```

`replace_path` is the more dangerous mechanism: it can delete definitions wholesale and
is a prime dangling-reference source. `nuked` is reported prominently.

### 4.3 `scriptdb.py` — Key extractor

**Does:** scan the merged tree for definitions and references. **Deliberately not a full
Clausewitz parser** — a targeted scanner over the key classes that can crash.

- **Definitions:** `^\s*(\w+)\s*=\s*\{` at brace depth 0 within `common/**/*.txt`.
- **References (narrow set, per §2 FATAL rule):** scalar `has_technology = X` and
  `technology = X`, plus the contents of `prerequisites = { ... }`.

**CORRECTION (made during Task 8, from live evidence).** The original spec listed only
`prerequisites` and `technology`. That was wrong. The game's `error.log` names the exact
file and line of each failed resolution, and for the crash under investigation those
lines are:

```
common/starbase_buildings/00_orbital_ring_buildings.txt line 549:
        has_technology = tech_agrarian_goods
```

The fatal construct is **`has_technology`**. The original rule found **0 of the 3** keys
named in the crash log; the corrected rule finds **3 of 3**. The stack trace identified
the right database; it did not identify the syntax, and the syntax had to be read off the
error log.

Three parsing rules are required alongside it, all of which exist to prevent
false FATALs — the failure mode that would disable innocent mods:

1. **`prerequisites` blocks must be extracted with balanced-brace matching**, not a lazy
   `\{(.*?)\}`. A nested `OR = { has_technology = tech_a }` truncates at the first `}`
   and yields the tokens `OR`, `has_technology`, `yes`, `always`, `tier` as if they were
   technology keys.
2. **Within a block, only identifiers used as VALUES count** — a token followed by `=` is
   a key, not a reference. Boolean literals `yes`/`no` are excluded.
3. **`common/inline_scripts/` is skipped, and any identifier adjacent to `$` is
   discarded.** Stellaris inline scripts are templates with `$PARAM$` placeholders
   resolved at load time; scanning them produces phantom keys such as `PREREQUISITES`,
   `TIER`, and truncated stems like `tech_weaver_bio_evasion_`.

Measured effect on the live 50-mod playset:

| | Original rule | Corrected rule |
|---|---|---|
| references scanned | 9,589 | 16,626 |
| undefined (distinct) | 18 | 8 |
| crash-log keys found | 0 of 3 | 3 of 3 |
| junk keys | 15 | 1 |

Under the original rule the repair loop would have disabled `Extra Ship Components NEXT`
over a `$PREREQUISITES$` template placeholder while leaving the actual crash in place.

Comment stripping (`#` to end of line, outside quotes) is required; Stellaris script is
comment-heavy and naive scanning produces false definitions.

**Rationale for not writing a full parser:** a complete Clausewitz parser is a
multi-week project with its own bug surface, and the FATAL rule needs only two
constructs. Widen the scanner when a new fatal class is proven, not before.

### 4.4 `diagnose.py` — Classifier

Cross-references definitions against references and emits verdicts.

| Verdict | Meaning | Action |
|---|---|---|
| `FATAL` | Dangling reference reaching the technology prereq graph | Triggers the repair loop |
| `COSMETIC` | Dangling reference anywhere else | Reported as a count only |
| `STALE_VERSION` | `supported_version` major < game major | Warning; informs `priority()` |
| `STALE_PATCH` | Every declared dependency is unresolvable (§3.4) | Warning; informs `priority()` |
| `ORPHANED_PATCH` | Declared dependency resolves to an installed but *disabled* mod | Warning |

```python
@dataclass(frozen=True)
class Diagnosis:
    fatal: tuple[DanglingRef, ...]      # key, referencing file, providing mod
    resolved_refs: int                  # fatal-class refs that resolved correctly
    stale_version: bool
    stale_patch: bool
    orphaned_deps: tuple[str, ...]
    dependent_count: int                # enabled mods naming this one
```

Mutual-exclusion detection (identifying that several mods claim the same overhaul role,
e.g. the four tradition overhauls currently enabled together) is **deferred out of v1** —
see §7. Its false-positive rate cannot be predicted before the core loop runs, and it is
report-only, so it earns nothing until the loop is proven.

### 4.5 `solve.py` — Orderer and pruner

**Phase 1 — order.** Topological sort over the resolvable dependency edges, with
anchors and their submods pulled as early as their constraints allow. Ties broken
deterministically by name so runs are reproducible. Cycles are broken by dropping the
lowest-`priority()` edge and are reported.

**Phase 2 — repair loop.**

```
order ← topo_sort(mods, deps, anchors)
loop:
    fatal ← diagnose(overlay(order)).fatal
    if fatal is empty:                  → DONE: provably clean boot
    culprits ← mods providing files that carry fatal refs
    eligible ← culprits − anchors
    if eligible is empty:               → STOP: anchor-vs-anchor, escalate to human
    victim ← min(eligible, key=priority)
    disable(victim); order ← order − victim
```

**Termination:** each iteration removes at least one mod from a finite non-anchor set.

**Expected first iteration on the live playset:** culprits = `{Expanded Starbases}`
(sole provider of the three `00_*starbase*` files carrying `tech_agrarian_goods` /
`tech_agrarian_alloys`); not an anchor; disabled. This is the acceptance test.

**`priority()` is the taste function** and is written by the user. Signature:

```python
def priority(mod: Mod, diag: Diagnosis) -> float:
    """Higher = more worth keeping. Lowest scorer is sacrificed first."""
```

Available signals: `mod.supported_version` vs game version, `diag.stale_patch`,
`diag.stale_version`, dependent count (how many enabled mods name this one), file count,
whether it is an anchor submod.

### 4.6 `apply.py` — Writer

Default is `--dry-run`. `--apply` is explicit.

On `--apply`:
1. Copy `launcher-v2.sqlite` and `dlc_load.json` to
   `~/.local/share/stellaris-mod-doctor/backups/<ISO8601>/`.
2. Write `revert.json` recording prior `(position, enabled)` per `modId`.
3. `UPDATE playsets_mods SET position=?, enabled=? WHERE playsetId=? AND modId=?`
   inside a single transaction.
4. Rewrite `dlc_load.json` to match.

`--revert` restores the most recent backup. The launcher must not be running during a
write; `apply` checks for a running launcher process and refuses if found.

---

## 5. CLI

```
smd scan                 # inventory + diagnose, no ordering.  Human-readable report.
smd plan                 # full solve. Prints proposed order + disable list + rationale.
smd apply                # executes the plan.  Prints the diff and requires --yes
                         #   (or an interactive y/N confirmation) before writing.
smd revert               # restores most recent backup.
smd explain <mod>        # why this mod was moved / disabled.
```

Global: `--playset <name>` (default: active), `--json` for machine output.

`scan` and `plan` never write. `apply` is the only writing command; it shows the exact
`(position, enabled)` diff and waits for confirmation unless `--yes` is passed. This is
what §4.6 means by "`--dry-run` is the default": the read-only commands are the default
entry points, and the writing one gates itself.

---

## 6. Testing

### 6.1 Live regression (known answer)

The current 50-mod playset is the primary test. Required assertions:

1. `scan` reports exactly 3 distinct FATAL dangling technology keys.
2. Those keys are `tech_agrarian_goods`, `tech_agrarian_alloys`,
   `giga_tech_planetary_matter_harvesting`.
3. `plan` disables `Expanded Starbases`.
4. `plan` disables no anchor.
5. After applying the plan in a scratch copy of the DB, re-running `scan` reports 0 FATAL.
6. `resolved_refs` — fatal-class references that resolved correctly — is reported and is
   > 1000, and exceeds the fatal count (sanity: the classifier is not silently swallowing
   everything into FATAL).

   Note: this is deliberately **not** a count of the game's COSMETIC log errors. Counting
   those would require the general parser §4.3 rules out. Under autopilot, a classifier
   that misclassified everything as fatal would disable the entire playset while every
   other assertion still passed; this assertion is the guard against that.

Assertion 5 is the real proof: the tool's own diagnosis must converge.

### 6.2 `replace_path` — synthetic only

**0 of 50 enabled mods declare `replace_path`.** There is no live coverage available.
Unit tests must be synthetic: a fixture tree with a mod declaring
`replace_path="common/technology"` over a mod that defines a tech another mod
references, asserting the resulting FATAL. This part of the tool ships without
validation against real data, and that is a known and accepted risk.

### 6.3 Unit boundaries

Each unit is tested against a small fixture tree, independently of the others.
`inventory` in particular must be tested against the two live edge cases in §4.1
(archive-only mod, missing `supported_version`).

---

## 7. Explicit non-goals

- **Mutual-exclusion detection is deferred to v2.** Identifying that several mods claim
  the same overhaul role is report-only and has an unknown false-positive rate; it is
  not built until the repair loop is proven against the live playset. The four
  simultaneously-enabled tradition overhauls therefore remain a known, unreported
  condition in v1 — they are not implicated in the current crash.
- Not a Clausewitz parser. Targeted scanning only (§4.3).
- Does not download, update, or unsubscribe mods.
- Does not edit mod content or generate compatibility patches.
- Does not predict *gameplay* balance — "maximum effect" is defined here as the largest
  anchor-preserving set that provably boots, not as a judgment about fun.
- Does not support Windows or the non-Steam Paradox store in v1.

---

## 8. Risks

| Risk | Mitigation |
|---|---|
| FATAL rule too narrow — another database also dereferences unconditionally | Accepted by decision. Widen on evidence from a new crash, not by guess. `explain` output makes the next crash diagnosable in minutes. |
| Targeted scanner produces false definitions from odd script | Comment stripping + brace-depth tracking; assertion 6 in §6.1 guards against wholesale misclassification. |
| `replace_path` implementation unvalidated | §6.2. Synthetic tests; flagged in the report when it fires so the user knows it was exercised. |
| Writing the launcher DB corrupts the playset | Backup + `revert.json` + single transaction + refuse-if-launcher-running. |
| Disabling a mod breaks an existing save | Out of scope for v1; `plan` prints a warning that disabling mods invalidates saves that used them. |
