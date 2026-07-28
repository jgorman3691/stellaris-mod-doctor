"""Configuration loading. Every tunable lives in config/smd.json, never in code."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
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
    weights: dict[str, float] = field(default_factory=dict)
    playset_name: str = ""
    max_enables: int = 25

    @property
    def descriptor_dir(self) -> Path:
        return self.user_dir / "mod"

    @property
    def launcher_db(self) -> Path:
        return self.user_dir / "launcher-v2.sqlite"

    @property
    def dlc_load(self) -> Path:
        return self.user_dir / "dlc_load.json"


def load_config(path: Path | None = None, playset: str | None = None) -> Config:
    """Load config, resolving and FLATTENING the selected playset.

    `playset_id` and `anchors` keep exactly their pre-11B meaning: the
    resolved playset's id and anchor set. `weights` and `playset_name` are
    new. The playset selected is `playset` if given, else `active_playset`
    from the file. A playset config may itself carry `playset_id`/`anchors`
    (new shape) or the file may be flat already (legacy/test shape, no
    `playsets` map) -- both are supported so existing hand-built configs in
    tests keep working.
    """
    raw = json.loads(Path(path or DEFAULT_CONFIG).read_text(encoding="utf-8"))

    playsets = raw.get("playsets")
    if playsets is not None:
        name = playset or raw.get("active_playset")
        if name not in playsets:
            raise ValueError(
                f"unknown playset {name!r}; available: {sorted(playsets)}"
            )
        entry = playsets[name]
        playset_id = entry["id"]
        anchors = entry.get("anchors", [])
        weights = entry.get("weights", {})
        playset_name = name
    else:
        # Legacy/flat shape (no `playsets` map): playset_id/anchors/weights
        # live at the top level directly.
        if playset is not None and playset != raw.get("playset_id"):
            raise ValueError(
                f"unknown playset {playset!r}: config has no `playsets` map"
            )
        playset_id = raw["playset_id"]
        anchors = raw.get("anchors", [])
        weights = raw.get("weights", {})
        playset_name = raw.get("playset_name", "")

    return Config(
        user_dir=Path(raw["user_dir"]),
        game_dir=Path(raw["game_dir"]),
        playset_id=playset_id,
        game_version=raw["game_version"],
        anchors=frozenset(anchors),
        fatal_fields=tuple(raw["fatal_fields"]),
        fatal_scalar_fields=tuple(raw["fatal_scalar_fields"]),
        weights=dict(weights),
        playset_name=playset_name,
        max_enables=int(raw.get("max_enables", 25)),
    )
