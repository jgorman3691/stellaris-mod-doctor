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


def test_bom_is_stripped_from_file_content(tmp_path):
    """84 vanilla files and 5 of the user's enabled mods ship a UTF-8 BOM.
    A leading \\ufeff would corrupt the first key any downstream scanner reads."""
    (tmp_path / "common").mkdir()
    (tmp_path / "common" / "t.txt").write_bytes(
        b"\xef\xbb\xbftech_alpha = {}\n")
    text = open_source(make_mod(path=str(tmp_path))).read("common/t.txt")
    assert not text.startswith("﻿")
    assert text.startswith("tech_alpha")


def test_uppercase_txt_extension_is_found(tmp_path):
    """A live subscribed mod ships common/scripted_effects/11_galactic_tax.TXT.
    Case-sensitive matching drops it silently -- the under-reporting failure
    this unit exists to prevent."""
    (tmp_path / "common").mkdir()
    (tmp_path / "common" / "UPPER.TXT").write_text("tech_beta = {}\n")
    (tmp_path / "common" / "mixed.Txt").write_text("tech_gamma = {}\n")
    files = open_source(make_mod(path=str(tmp_path))).files()
    assert "common/UPPER.TXT" in files
    assert "common/mixed.Txt" in files
