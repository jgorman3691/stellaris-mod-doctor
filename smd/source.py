"""Uniform read access to mod content, whether it is a directory or a zip.

Only files under these roots are of interest; everything else (art, music,
thumbnails) is skipped to keep scans fast.
"""
from __future__ import annotations

import zipfile
from pathlib import Path

INTERESTING_ROOTS = ("common/", "events/", "localisation/")


def _interesting(rel: str) -> bool:
    return rel.startswith(INTERESTING_ROOTS) and rel.lower().endswith(".txt")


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
        for p in self.root.rglob("*"):
            if not p.is_file():
                continue
            rel = p.relative_to(self.root).as_posix()
            if _interesting(rel):
                out.append(rel)
        return sorted(out)

    def read(self, relpath: str) -> str:
        return (self.root / relpath).read_text(encoding="utf-8-sig", errors="replace")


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
            return zf.read(relpath).decode("utf-8-sig", errors="replace")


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
