"""Sculta geometry kernel: CLI wrapper, scene bridge, IFC tessellated bodies, 3-D render.

Tests that need the binary take the ``sculta_bin`` fixture and skip without it;
parsing, OBJ reading, script generation and fallbacks run everywhere.
"""

import os
import subprocess
import sys

import ifcopenshell
import ifcopenshell.geom
import numpy as np
import pytest

from toolkit.engcalc import cad_render, sculta, scene
from tests.engcalc.test_scene import two_storey_spec

AHU_DUCT = """units("mm")
ahu = box(2400, 1200, 1500, z0=0)
duct = box(800, 400, 300, at=(1600, 0, 750))
clearance(ahu, duct)
section(ahu, 750)
"""

SAMPLE = """OK [21.21ms] parts=2 unit=mm
- ahu: V=8 F=6 WT=ok NM=0 B=0 g=0 vol=4320000000.000 bbox=[-1200.00,-600.00,0.00]..[1200.00,600.00,1500.00] size=[2400.00,1200.00,1500.00]
  tags: back(1) bottom(1) front(1) left(1) right(1) top(1)
- duct: V=8 F=6 WT=ok NM=0 B=0 g=1 vol=96000000.000 bbox=[1200.00,-200.00,600.00]..[2000.00,200.00,900.00] size=[800.00,400.00,300.00]
diff: +ahu (vol=4320000000.000); +duct (vol=96000000.000)
query: clearance(ahu, duct): CONTACT (min_dist=0.0000, aabb_gap=[0.000,-800.000,-900.000])
query: clearance(ahu, _k): CLEAR min_dist=4.0000 closest_a=[0.500,-0.500,0.500] closest_b=[4.500,-0.500,0.500]
query: section(ahu, z=750.000): loops=1 area=2880000.0000 perim=7200.0000 xy=[-1200.000,-600.000]..[1200.000,600.000] size=[2400.000,1200.000]
lint[WARN|EXTREME_ASPECT]: duct: extreme aspect ratio (60.0:1 > 20.0:1)
"""

PUMP = """units("mm")
_body = box(1000, 600, 400, z0=0)
pump = _body | cut(cyl(150, 1000), at=[(0, 0, 200)]) | add(cyl(200, 500, axis=x, at=(0, 0, 560)))
"""


def _pump_spec() -> dict:
    spec = two_storey_spec()
    spec["elements"].append({
        "id": "PMP-1", "type": "equipment", "storey": "L2", "ifc_class": "IfcPump", "system": "CHW",
        "geometry": {"kind": "sculta", "script": PUMP, "part": "pump", "at": [6000, 6000, 4000]},
    })
    return spec


# -- parsing and helpers (no binary) -------------------------------------------
def test_parse_output_reads_header_parts_queries_and_errors():
    r = sculta.parse_output(SAMPLE)
    assert r.ok and r.ms == pytest.approx(21.21) and r.unit == "mm"
    assert set(r.parts) == {"ahu", "duct"}
    ahu = r.parts["ahu"]
    assert ahu["wt"] == "ok" and ahu["nm"] == 0 and ahu["genus"] == 0
    assert ahu["vol"] == pytest.approx(4.32e9)
    assert ahu["bbox"] == [[-1200.0, -600.0, 0.0], [1200.0, 600.0, 1500.0]]
    assert ahu["size"] == [2400.0, 1200.0, 1500.0]
    assert r.parts["duct"]["genus"] == 1
    assert r.warnings == ["lint[WARN|EXTREME_ASPECT]: duct: extreme aspect ratio (60.0:1 > 20.0:1)"]
    assert len(r.queries) == 3 and r.queries[0].startswith("clearance(ahu, duct)")
    c = r.clearance("duct", "ahu")
    assert c["status"] == "CONTACT" and c["min_dist"] == 0.0
    assert r.clearance("ahu", "_k")["min_dist"] == pytest.approx(4.0)
    bad = sculta.parse_output("ERR: line 3: unknown identifier 'nope'\n", exit_code=1)
    assert not bad.ok and bad.errors == ["line 3: unknown identifier 'nope'"]
    assert sculta.parse_output("OK [0.07ms] parts=1\n").unit == "m"  # Sculta omits unit= for metres


def test_find_binary_prefers_env(tmp_path, monkeypatch):
    fake = tmp_path / "sculta"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setenv("SCULTA_BIN", str(fake))
    assert sculta.find_binary() == str(fake)
    monkeypatch.setattr(sculta, "find_binary", lambda: None)
    with pytest.raises(sculta.ScultaUnavailable):
        sculta.run("a = box(1, 1, 1)")


def test_read_obj_triangulates_polygons(tmp_path):
    p = tmp_path / "m.obj"
    p.write_text(
        "o sq\nv 0 0 0\nv 2 0 0\nv 2 2 0\nv 0 2 0\nf 1 2 3 4\n"
        # non-convex L-shaped hexagon (area 3) as one polygon face
        "o ell\nv 0 0 1\nv 2 0 1\nv 2 1 1\nv 1 1 1\nv 1 2 1\nv 0 2 1\nf 5/1 6/2 7/3 8/4 9/5 10/6\n"
    )
    objs = sculta.read_obj(p)
    assert set(objs) == {"sq", "ell"}
    for name, area, n_tri in (("sq", 4.0, 2), ("ell", 3.0, 4)):
        v, f = np.asarray(objs[name][0]), np.asarray(objs[name][1])
        assert f.shape == (n_tri, 3) and f.min() == 0 and f.max() == len(v) - 1
        tri_area = 0.5 * np.linalg.norm(np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]]), axis=1).sum()
        assert tri_area == pytest.approx(area)


def test_to_sculta_script_shape():
    src = scene.to_sculta(_pump_spec())
    assert 'units("mm")' in src
    names = scene.sculta_names(_pump_spec())
    assert names["AHU-1"] == "AHU_1" and names["K1"] == "_keepout_K1"
    assert "SL1 = extrude2d(" in src
    assert "T1 = _T1_1 | add(_T1_2)" in src  # two tray runs joined
    assert "cyl(50" in src and "axis=x" in src  # pipe P1, d=100
    assert "_keepout_K1 = box(" in src
    assert 'PMP_1 = pump | move(6000, 6000, 4000)' in src and 'del("pump")' in src
    assert src.count('units(') == 1  # the embedded script's units() line is dropped


def test_validate_spec_sculta_geometry():
    spec = _pump_spec()
    assert scene.validate_spec(spec) == []
    spec["elements"][-1]["geometry"].pop("script")
    spec["elements"][4]["geometry"] = {"kind": "sculta", "script": PUMP, "part": "pump"}
    text = "\n".join(scene.validate_spec(spec))
    assert "PMP-1" in text and "script" in text
    assert "D1" in text and "sculta" in text  # sculta bodies only for equipment / proxy


def test_render_3d_falls_back_to_plan_without_sculta(tmp_path, monkeypatch):
    monkeypatch.setattr(sculta, "find_binary", lambda: None)
    out = tmp_path / "fallback.png"
    info = cad_render.render_3d(two_storey_spec(), out)
    assert info["engine"] == "matplotlib" and out.stat().st_size > 1000


# -- with the binary -------------------------------------------------------------
def test_run_ahu_duct(sculta_bin, tmp_path):
    obj, png = tmp_path / "scene.obj", tmp_path / "quad.png"
    r = sculta.run(AHU_DUCT, out=[obj], render=png)
    assert r.ok, r.raw
    assert len(r.parts) == 2 and all(p["wt"] == "ok" and p["nm"] == 0 for p in r.parts.values())
    assert r.parts["ahu"]["vol"] == pytest.approx(4.32e9)
    assert r.clearance("ahu", "duct")["status"] == "CONTACT"
    assert any(q.startswith("section(ahu") and "area=2880000" in q for q in r.queries)
    assert obj.stat().st_size > 0 and png.stat().st_size > 1000
    assert set(r.files) == {str(obj), str(png)}
    assert set(sculta.read_obj(obj)) == {"ahu", "duct"}


def test_run_reports_script_errors(sculta_bin):
    r = sculta.run('units("mm")\na = box(1, 1, 1)\nclearance(a, nope)\n')
    assert not r.ok and r.errors and "nope" in r.errors[0]


def test_sculta_check_two_storey_spec(sculta_bin, tmp_path):
    spec = two_storey_spec()
    r = scene.sculta_check(spec, tmp_path)
    assert r.ok, r.raw
    want = {scene.sculta_names(spec)[e["id"]] for e in spec["elements"]}
    assert set(r.parts) == want
    assert all(p["wt"] == "ok" and p["nm"] == 0 for p in r.parts.values())
    c = r.clearance("D1", "K1")  # clearances are mapped back to spec ids
    assert c is not None and (c["status"] in ("INTERSECTING", "CONTACT") or c["min_dist"] <= 0)
    assert (tmp_path / "quad.png").stat().st_size > 1000
    assert (tmp_path / "scene.glb").stat().st_size > 0
    assert (tmp_path / "scene.sculta").read_text().startswith("#")


def test_sculta_equipment_compiles_to_triangulated_ifc(sculta_bin, tmp_path):
    spec = _pump_spec()
    out = tmp_path / "pump.ifc"
    report = scene.compile_ifc(spec, out)
    assert report.ifc_issues == []
    assert {frozenset((c["a"], c["b"])) for c in report.clashes} == {frozenset(("D1", "K1"))}
    f = ifcopenshell.open(str(out))
    assert len(f.by_type("IfcTriangulatedFaceSet")) == 1
    pump = [e for e in f.by_type("IfcPump") if e.Tag == "PMP-1"][0]
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    v = np.array(ifcopenshell.geom.create_shape(settings, pump).geometry.verts).reshape(-1, 3) * 1000.0
    assert v.min(axis=0) == pytest.approx([5500, 5700, 4000], abs=0.5)
    assert v.max(axis=0) == pytest.approx([6500, 6300, 4760], abs=0.5)

    src = scene.to_solution_py(spec)  # mesh embedded: the standalone script needs no sculta
    script = tmp_path / "solution.py"
    script.write_text(src)
    env = {k: v for k, v in os.environ.items() if k != "SCULTA_BIN"}
    r = subprocess.run([sys.executable, str(script), str(tmp_path / "s.ifc")], capture_output=True, text=True,
                       timeout=120, env=env)
    assert r.returncode == 0, r.stderr
    assert len(ifcopenshell.open(str(tmp_path / "s.ifc")).by_type("IfcTriangulatedFaceSet")) == 1


def test_sculta_equipment_failing_strict_is_rejected(sculta_bin, tmp_path):
    spec = _pump_spec()
    # self-crossing revolve outline: non-manifold, rolled back under --strict
    spec["elements"][-1]["geometry"]["script"] = 'units("mm")\npump = revolve([(0,0),(500,0),(0,500),(500,500)])\n'
    with pytest.raises(scene.SceneSpecError, match="PMP-1"):
        scene.compile_ifc(spec, tmp_path / "bad.ifc")


def test_tangent_join_passes_strict_but_critique_flags_it(sculta_bin):
    # v0.4.7 accepts a cylinder that only touches the box top; the playbook relies on --critique
    r = sculta.run(PUMP.replace("560", "600"), critique=True)
    assert r.ok and any("FLOATING_SHELL" in w for w in r.warnings), r.summary()


def test_render_3d_from_spec_and_ifc(sculta_bin, tmp_path):
    png = tmp_path / "spec.png"
    info = cad_render.render_3d(two_storey_spec(), png, view="iso", size=512)
    assert info["engine"] == "sculta" and png.stat().st_size > 1000
    ifc = tmp_path / "m.ifc"
    scene.compile_ifc(two_storey_spec(), ifc, clash=False)
    png2 = tmp_path / "ifc.png"
    info2 = cad_render.render_3d(ifc, png2)
    assert info2["engine"] == "sculta" and png2.stat().st_size > 1000, info2
