"""Scene spec -> IFC compiler: validation, compile report, requirement pset, self-contained solution script."""

import copy
import json
import subprocess
import sys

import ifcopenshell
import ifcopenshell.util.element as ue
import pytest

from toolkit.engcalc import scene
from toolkit.engcalc.cad import ifc_summary


def two_storey_spec() -> dict:
    """Two storeys; duct D1 runs through keep-out K1 (y 1500..2500, z 2500..3500) -> exactly one clash."""
    return {
        "project": "Demo plant",
        "units": "mm",
        "storeys": [{"name": "L1", "elevation": 0}, {"name": "L2", "elevation": 4000}],
        "elements": [
            {"id": "SL1", "type": "slab", "storey": "L1",
             "geometry": {"kind": "polygon", "points": [[0, 0], [10000, 0], [10000, 8000], [0, 8000]], "thickness": 200}},
            {"id": "W1", "type": "wall", "storey": "L1", "satisfies": ["R-3"],
             "geometry": {"kind": "path", "points": [[0, 0], [10000, 0]], "w": 200, "h": 3800}},
            {"id": "C1", "type": "column", "storey": "L1",
             "geometry": {"kind": "box", "box": [4800, 3800, 0, 5200, 4200, 3800]}},
            {"id": "B1", "type": "beam", "storey": "L2",
             "geometry": {"kind": "path", "points": [[0, 4000, 4000], [10000, 4000, 4000]], "w": 200, "h": 400}},
            {"id": "D1", "type": "duct", "storey": "L1", "system": "SA-1", "satisfies": ["R-1", "R-2"],
             "geometry": {"kind": "path", "points": [[500, 2000, 3000], [9500, 2000, 3000]], "w": 400, "h": 300},
             "props": {"Pset_DuctSegmentCommon": {"Width": 400.0}}},
            {"id": "P1", "type": "pipe", "storey": "L2", "system": "CHW",
             "geometry": {"kind": "path", "points": [[500, 6000, 7000], [9500, 6000, 7000]], "diameter": 100}},
            {"id": "T1", "type": "tray", "storey": "L2", "system": "ELEC",
             "geometry": {"kind": "path", "points": [[500, 1000, 7000], [9500, 1000, 7000], [9500, 3000, 7000]], "w": 300, "h": 100}},
            {"id": "BW1", "type": "busway", "storey": "L2", "system": "ELEC",
             "geometry": {"kind": "path", "points": [[500, 500, 6500], [9500, 500, 6500]], "w": 200, "h": 100}},
            {"id": "AHU-1", "type": "equipment", "storey": "L2", "system": "SA-1",
             "geometry": {"kind": "box", "box": [1000, 5000, 4000, 3000, 7000, 6000]}},
            {"id": "X1", "type": "proxy", "storey": "L1", "name": "Spare",
             "geometry": {"kind": "box", "box": [8000, 6000, 0, 9000, 7000, 1000]}},
        ],
        "keepouts": [
            {"id": "K1", "storey": "L1", "box": [4000, 1500, 2500, 6000, 2500, 3500], "reason": "maintenance clearance"},
        ],
    }


# IFC elements per spec id (tray polyline has 2 runs); keep-out K1 adds one proxy next to X1;
# equipment defaults to IfcDistributionElement so it can join a system
EXPECTED_COUNTS = {
    "IfcSlab": 1, "IfcWall": 1, "IfcColumn": 1, "IfcBeam": 1, "IfcDuctSegment": 1, "IfcPipeSegment": 1,
    "IfcCableCarrierSegment": 2, "IfcCableSegment": 1, "IfcDistributionElement": 1, "IfcBuildingElementProxy": 2,
}


@pytest.fixture(scope="module")
def compiled(tmp_path_factory):
    path = tmp_path_factory.mktemp("scene") / "demo.ifc"
    report = scene.compile_ifc(two_storey_spec(), path)
    return report, path


def test_validate_spec_accepts_fixture():
    assert scene.validate_spec(two_storey_spec()) == []


def test_validate_spec_reports_clear_errors():
    spec = two_storey_spec()
    spec["elements"][4]["storey"] = "L9"
    spec["elements"][2]["type"] = "girder"
    spec["elements"][5]["geometry"] = {"kind": "box", "box": [0, 0, 0, 1, 1, 1]}
    spec["elements"].append(copy.deepcopy(spec["elements"][0]))  # duplicate id SL1
    spec["keepouts"][0]["box"] = [6000, 0, 0, 4000, 1, 1]
    errs = scene.validate_spec(spec)
    text = "\n".join(errs)
    assert "D1" in text and "L9" in text
    assert "C1" in text and "girder" in text
    assert "P1" in text and "path" in text
    assert "SL1" in text and "duplicate" in text.lower()
    assert "K1" in text and "box" in text
    with pytest.raises(scene.SceneSpecError):
        scene.compile_ifc(spec, "/dev/null")


def test_compile_validates_and_counts(compiled):
    report, path = compiled
    assert report.ifc_issues == []
    assert report.element_count == 10  # spec elements
    s = ifc_summary(path)
    assert s["counts"] == EXPECTED_COUNTS
    assert s["storeys"] == [("L1", 0.0), ("L2", 4000.0)]
    assert set(report.guids) == {e["id"] for e in two_storey_spec()["elements"]} | {"K1"}
    assert len(report.guids["T1"]) == 2


def test_compile_reports_keepout_clash(compiled):
    report, _ = compiled
    assert not report.ok
    assert len(report.clashes) == 1
    c = report.clashes[0]
    assert {c["a"], c["b"]} == {"D1", "K1"}
    assert c["kind"] == "keepout"
    # duct 400x300 at (y=2000, z=3000) vs keep-out y 1500..2500, z 2500..3500: min axis overlap = 300 mm (z)
    assert c["overlap_mm"] == pytest.approx(300.0, abs=1.0)
    # column C1 top (3800) bears on beam B1 bottom (4000 - 400/2): touching is not a clash
    assert "D1" in report.summary() and "K1" in report.summary()


def test_requirement_pset_and_tags(compiled):
    _, path = compiled
    f = ifcopenshell.open(str(path))
    by_tag: dict[str, list] = {}
    for el in f.by_type("IfcElement"):
        psets = ue.get_psets(el)
        assert "Pset_STAMP_Requirements" in psets, el
        by_tag.setdefault(el.Tag, []).append(psets["Pset_STAMP_Requirements"])
    assert by_tag["D1"][0]["Satisfies"] == "R-1; R-2"
    assert by_tag["W1"][0]["Satisfies"] == "R-3"
    assert by_tag["C1"][0]["Satisfies"] == ""
    assert ue.get_psets(f.by_type("IfcDuctSegment")[0])["Pset_DuctSegmentCommon"]["Width"] == 400.0
    keepout = [el for el in f.by_type("IfcBuildingElementProxy") if el.Tag == "K1"][0]
    assert ue.get_psets(keepout)["Pset_STAMP_KeepOut"]["Reason"] == "maintenance clearance"


def test_systems_assigned(compiled):
    _, path = compiled
    import ifcopenshell.util.system as us

    f = ifcopenshell.open(str(path))
    systems = {s.Name: s for s in f.by_type("IfcDistributionSystem")}
    assert set(systems) == {"SA-1", "CHW", "ELEC"}
    assert {e.Tag for e in us.get_system_elements(systems["ELEC"])} == {"T1", "BW1"}
    assert {e.Tag for e in us.get_system_elements(systems["SA-1"])} == {"D1", "AHU-1"}


def test_to_solution_py_runs_standalone(tmp_path, compiled):
    _, ref_path = compiled
    spec = two_storey_spec()
    spec["project"] = "Phase '''B''' – west"
    src = scene.to_solution_py(spec)
    assert "toolkit" not in src
    script = tmp_path / "solution.py"
    script.write_text(src)
    out = tmp_path / "out.ifc"
    r = subprocess.run([sys.executable, str(script), str(out)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert ifc_summary(out)["counts"] == ifc_summary(ref_path)["counts"]
    assert ifc_summary(out)["storeys"] == [("L1", 0.0), ("L2", 4000.0)]
    f = ifcopenshell.open(str(out))
    assert f.by_type("IfcProject")[0].Name == spec["project"]
    d = f.by_type("IfcDuctSegment")[0]
    assert ue.get_psets(d)["Pset_STAMP_Requirements"]["Satisfies"] == "R-1; R-2"


def test_metre_units_scale(tmp_path):
    spec = {
        "project": "M", "units": "m",
        "storeys": [{"name": "L1", "elevation": 0.0}],
        "elements": [{"id": "C1", "type": "column", "storey": "L1",
                      "geometry": {"kind": "box", "box": [1.0, 1.0, 0.0, 1.4, 1.4, 3.0]}}],
    }
    report = scene.compile_ifc(spec, tmp_path / "m.ifc")
    assert report.ok and report.ifc_issues == []
    s = ifc_summary(tmp_path / "m.ifc")
    assert s["length_unit"] == "m" and s["counts"] == {"IfcColumn": 1}


def test_schema_file_matches_module():
    schema = json.loads(scene.SCHEMA_PATH.read_text())
    types = schema["properties"]["elements"]["items"]["properties"]["type"]["enum"]
    assert set(types) == set(scene.ELEMENT_TYPES)
    assert set(schema["required"]) == {"project", "units", "storeys", "elements"}
