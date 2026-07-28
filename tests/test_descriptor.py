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
