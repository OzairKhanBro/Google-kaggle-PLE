"""Clash detection on built IFC models (world coordinates regression from research section 4)."""

import pytest

from toolkit.engcalc.cad import IfcBuilder, clash
from toolkit.engcalc import cad_clash


def _two_boxes(tmp_path, box_a, box_b):
    b = IfcBuilder("Clash", units="mm")
    l1 = b.storey("L1", 0.0)
    a = b.proxy(l1, "A", box_a)
    c = b.proxy(l1, "B", box_b)
    path = tmp_path / "clash.ifc"
    b.save(path)
    return path, a.GlobalId, c.GlobalId


def test_overlapping_boxes_clash(tmp_path):
    # A: 0..1000 cube; B: 800..1800 in x, 0..1000 y/z -> 200 mm overlap in x
    path, ga, gb = _two_boxes(tmp_path, (0, 0, 0, 1000, 1000, 1000), (800, 0, 0, 1800, 1000, 1000))
    hits = clash(path)
    assert len(hits) == 1
    a, b, overlap = hits[0]
    assert {a, b} == {ga, gb}
    assert overlap == pytest.approx(200.0, abs=1.0)


def test_separated_boxes_do_not_clash(tmp_path):
    # Both boxes are at the same local origin; only world coords separate them.
    path, _, _ = _two_boxes(tmp_path, (0, 0, 0, 1000, 1000, 1000), (3000, 0, 0, 4000, 1000, 1000))
    assert clash(path) == []


def test_tolerance_reports_soft_clash(tmp_path):
    # Gap of 50 mm; tol=100 flags it with negative overlap (= -clearance)
    path, ga, gb = _two_boxes(tmp_path, (0, 0, 0, 1000, 1000, 1000), (1050, 0, 0, 2050, 1000, 1000))
    assert clash(path, tol=0.0) == []
    hits = clash(path, tol=100.0)
    assert len(hits) == 1
    assert hits[0][2] == pytest.approx(-50.0, abs=1.0)


def test_pairs_filter_by_class(tmp_path):
    b = IfcBuilder("Pairs", units="mm")
    l1 = b.storey("L1", 0.0)
    b.beam(l1, (0, 0), (5000, 0), w=200, h=400, z=3000)
    b.duct(l1, [(2500, -1000, 3000), (2500, 1000, 3000)], w=400, h=300)
    b.proxy(l1, "Box", (2000, -500, 2600, 3000, 500, 3400))
    path = tmp_path / "pairs.ifc"
    b.save(path)
    all_hits = clash(path)
    assert len(all_hits) == 3  # beam-duct, beam-box, duct-box
    bd = clash(path, pairs=[("IfcBeam", "IfcDuctSegment")])
    assert len(bd) == 1
    # the beam (0.2 wide in y) crosses the duct (0.4 wide in x): min AABB overlap is 200 mm
    assert bd[0][2] == pytest.approx(200.0, abs=1.0)


def test_aabb_fallback_matches(tmp_path, monkeypatch):
    path, ga, gb = _two_boxes(tmp_path, (0, 0, 0, 1000, 1000, 1000), (800, 0, 0, 1800, 1000, 1000))
    monkeypatch.setattr(cad_clash, "_HAVE_TRIMESH", False)
    hits = clash(path)
    assert len(hits) == 1 and hits[0][2] == pytest.approx(200.0, abs=1.0)
    sep, _, _ = _two_boxes(tmp_path, (0, 0, 0, 1000, 1000, 1000), (3000, 0, 0, 4000, 1000, 1000))
    assert clash(sep) == []
    assert clash(sep, tol=2100.0)[0][2] == pytest.approx(-2000.0, abs=1.0)


def test_accepts_open_model(tmp_path):
    import ifcopenshell

    path, _, _ = _two_boxes(tmp_path, (0, 0, 0, 1000, 1000, 1000), (800, 0, 0, 1800, 1000, 1000))
    assert len(clash(ifcopenshell.open(str(path)))) == 1
