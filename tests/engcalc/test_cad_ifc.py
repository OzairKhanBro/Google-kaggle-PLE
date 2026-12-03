"""IfcBuilder: IFC4 hierarchy, placements, element classes, psets, summary."""

import numpy as np
import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.validate
import pytest

from toolkit.engcalc.cad import IfcBuilder, ifc_summary


def _world_bbox(model, el):
    """World-coordinate AABB of an element in metres (kernel output is SI)."""
    g = ifcopenshell.geom.settings()
    g.set("use-world-coords", True)
    s = ifcopenshell.geom.create_shape(g, el)
    v = np.array(s.geometry.verts).reshape(-1, 3)
    return v.min(axis=0), v.max(axis=0)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    b = IfcBuilder("Demo", units="mm")
    l1 = b.storey("L1", 0.0)
    l2 = b.storey("L2", 4000.0)
    b.wall(l1, (0, 0), (5000, 0), height=3000, thickness=200)
    b.slab(l1, [(0, 0), (5000, 0), (5000, 4000), (0, 4000)], thickness=200)
    b.column(l1, (1000, 1000), w=400, d=400, h=3000)
    b.beam(l1, (0, 2000), (5000, 2000), w=200, h=400, z=3000)
    duct = b.duct(l1, [(0, 500, 2800), (3000, 500, 2800), (3000, 2500, 2800)], w=400, h=300)
    pipe = b.pipe(l1, [(0, 1500, 2600), (0, 1500, 3600), (2000, 1500, 3600)], diameter=100)
    b.tray(l1, [(0, 3000, 2700), (4000, 3000, 2700)], w=300, h=100)
    b.proxy(l1, "Equipment", (1000, 1000, 0, 2000, 2000, 1500))
    b.sprinkler(l2, (2500, 2000, 6800))
    wall = b.file.by_type("IfcWall")[0]
    b.property_set(wall, "Pset_WallCommon", {"FireRating": "2HR", "IsExternal": True})
    b.property_set(duct[0], "Pset_DuctSegmentCommon", {"Width": 400.0, "Height": 300.0})
    path = tmp_path_factory.mktemp("ifc") / "demo.ifc"
    b.save(path)
    return b, path, duct, pipe


def test_validates_with_zero_issues(built):
    _, path, _, _ = built
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(str(path), logger, express_rules=True)
    assert logger.statements == []


def test_hierarchy_and_classes(built):
    _, path, duct, pipe = built
    f = ifcopenshell.open(str(path))
    assert f.schema == "IFC4"
    proj = f.by_type("IfcProject")[0]
    site = f.by_type("IfcSite")[0]
    bldg = f.by_type("IfcBuilding")[0]
    assert site.Decomposes[0].RelatingObject == proj
    assert bldg.Decomposes[0].RelatingObject == site
    storeys = f.by_type("IfcBuildingStorey")
    assert {s.Name for s in storeys} == {"L1", "L2"}
    assert all(s.Decomposes[0].RelatingObject == bldg for s in storeys)
    l2 = next(s for s in storeys if s.Name == "L2")
    assert l2.Elevation == pytest.approx(4000.0)
    assert len(f.by_type("IfcWall")) == 1
    assert len(f.by_type("IfcSlab")) == 1
    assert len(f.by_type("IfcColumn")) == 1
    assert len(f.by_type("IfcBeam")) == 1
    assert len(f.by_type("IfcDuctSegment")) == 2  # polyline with 2 straight runs
    assert len(duct) == 2
    assert len(f.by_type("IfcPipeSegment")) == 2
    assert len(pipe) == 2
    assert len(f.by_type("IfcCableCarrierSegment")) == 1
    assert len(f.by_type("IfcBuildingElementProxy")) == 1
    spr = f.by_type("IfcFireSuppressionTerminal")[0]
    assert spr.PredefinedType == "SPRINKLER"
    # every element is contained in a storey
    for el in f.by_type("IfcElement"):
        assert el.ContainedInStructure[0].RelatingStructure.is_a("IfcBuildingStorey")
    # length unit is millimetres
    unit = next(u for u in f.by_type("IfcSIUnit") if u.UnitType == "LENGTHUNIT")
    assert unit.Prefix == "MILLI"


def test_world_placements_in_metres(built):
    _, path, _, _ = built
    f = ifcopenshell.open(str(path))
    lo, hi = _world_bbox(f, f.by_type("IfcWall")[0])
    # wall along +X from 0 to 5 m, centred on y=0, 3 m tall
    assert lo == pytest.approx([0.0, -0.1, 0.0], abs=1e-6)
    assert hi == pytest.approx([5.0, 0.1, 3.0], abs=1e-6)
    lo, hi = _world_bbox(f, f.by_type("IfcColumn")[0])
    assert lo == pytest.approx([0.8, 0.8, 0.0], abs=1e-6)
    assert hi == pytest.approx([1.2, 1.2, 3.0], abs=1e-6)
    lo, hi = _world_bbox(f, f.by_type("IfcBeam")[0])
    assert lo == pytest.approx([0.0, 1.9, 2.8], abs=1e-6)
    assert hi == pytest.approx([5.0, 2.1, 3.2], abs=1e-6)
    # first duct run: x 0..3, y 0.3..0.7 (w=0.4), z 2.65..2.95 (h=0.3)
    d0, d1 = f.by_type("IfcDuctSegment")
    lo, hi = _world_bbox(f, d0)
    assert lo == pytest.approx([0.0, 0.3, 2.65], abs=1e-6)
    assert hi == pytest.approx([3.0, 0.7, 2.95], abs=1e-6)
    # second run along +Y: x 2.8..3.2, y 0.5..2.5, z 2.65..2.95
    lo, hi = _world_bbox(f, d1)
    assert lo == pytest.approx([2.8, 0.5, 2.65], abs=1e-6)
    assert hi == pytest.approx([3.2, 2.5, 2.95], abs=1e-6)
    # vertical pipe riser: z 2.6..3.6 at (0, 1.5)
    p0 = f.by_type("IfcPipeSegment")[0]
    lo, hi = _world_bbox(f, p0)
    assert lo == pytest.approx([-0.05, 1.45, 2.6], abs=1e-3)
    assert hi == pytest.approx([0.05, 1.55, 3.6], abs=1e-3)
    # slab top at storey elevation
    lo, hi = _world_bbox(f, f.by_type("IfcSlab")[0])
    assert lo == pytest.approx([0.0, 0.0, -0.2], abs=1e-6)
    assert hi == pytest.approx([5.0, 4.0, 0.0], abs=1e-6)
    # proxy box exactly as given
    lo, hi = _world_bbox(f, f.by_type("IfcBuildingElementProxy")[0])
    assert lo == pytest.approx([1.0, 1.0, 0.0], abs=1e-6)
    assert hi == pytest.approx([2.0, 2.0, 1.5], abs=1e-6)
    # sprinkler on L2 sits around z = 6.8 m
    lo, hi = _world_bbox(f, f.by_type("IfcFireSuppressionTerminal")[0])
    assert (lo[2] + hi[2]) / 2 == pytest.approx(6.8, abs=0.05)


def test_property_sets(built):
    _, path, _, _ = built
    import ifcopenshell.util.element as ue

    f = ifcopenshell.open(str(path))
    psets = ue.get_psets(f.by_type("IfcWall")[0])
    assert psets["Pset_WallCommon"]["FireRating"] == "2HR"
    assert psets["Pset_WallCommon"]["IsExternal"] is True
    assert ue.get_psets(f.by_type("IfcDuctSegment")[0])["Pset_DuctSegmentCommon"]["Width"] == 400.0


def test_ifc_summary(built):
    _, path, _, _ = built
    s = ifc_summary(path)
    assert s["schema"] == "IFC4"
    assert s["project"] == "Demo"
    assert s["length_unit"] == "mm"
    assert s["storeys"] == [("L1", 0.0), ("L2", 4000.0)]
    assert s["counts"]["IfcDuctSegment"] == 2
    assert s["counts"]["IfcWall"] == 1
    assert s["n_elements"] == 11  # 1 wall, slab, column, beam, tray, proxy, sprinkler + 2 ducts + 2 pipes


def test_metre_units_builder(tmp_path):
    b = IfcBuilder("M", units="m")
    l1 = b.storey("L1", 0.0)
    b.column(l1, (1.0, 1.0), w=0.4, d=0.4, h=3.0)
    path = tmp_path / "m.ifc"
    b.save(path)
    f = ifcopenshell.open(str(path))
    unit = next(u for u in f.by_type("IfcSIUnit") if u.UnitType == "LENGTHUNIT")
    assert unit.Prefix is None
    lo, hi = _world_bbox(f, f.by_type("IfcColumn")[0])
    assert lo == pytest.approx([0.8, 0.8, 0.0], abs=1e-6)
    assert hi == pytest.approx([1.2, 1.2, 3.0], abs=1e-6)
    assert ifc_summary(path)["length_unit"] == "m"
