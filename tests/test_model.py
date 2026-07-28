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
