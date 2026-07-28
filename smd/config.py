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
