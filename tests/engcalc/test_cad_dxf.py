"""DXF summary and grid-line extraction (ezdxf)."""

import ezdxf
import pytest

from toolkit.engcalc.cad import dxf_grid_lines, dxf_summary


@pytest.fixture
def dxf_path(tmp_path):
    doc = ezdxf.new("R2010")
    doc.layers.add("S-GRID")
    doc.layers.add("A-WALL")
    doc.layers.add("A-ANNO")
    msp = doc.modelspace()
    # grid lines A, B (vertical) and 1, 2 (horizontal) with bubbles/labels at ends
    msp.add_line((0, 0), (0, 20000), dxfattribs={"layer": "S-GRID"})
    msp.add_text("A", dxfattribs={"layer": "S-GRID"}).set_placement((0, 20600))
    msp.add_line((8000, 0), (8000, 20000), dxfattribs={"layer": "S-GRID"})
    msp.add_text("B", dxfattribs={"layer": "S-GRID"}).set_placement((8000, 20600))
    msp.add_line((0, 0), (8000, 0), dxfattribs={"layer": "S-GRID"})
    msp.add_text("1", dxfattribs={"layer": "S-GRID"}).set_placement((-600, 0))
    msp.add_line((0, 12000), (8000, 12000), dxfattribs={"layer": "S-GRID"})
    msp.add_text("2", dxfattribs={"layer": "S-GRID"}).set_placement((-600, 12000))
    msp.add_lwpolyline([(0, 0), (8000, 0), (8000, 12000), (0, 12000)], close=True, dxfattribs={"layer": "A-WALL"})
    msp.add_circle((4000, 6000), 500, dxfattribs={"layer": "A-WALL"})
    msp.add_text("ROOM 101", dxfattribs={"layer": "A-ANNO"}).set_placement((4000, 6000))
    msp.add_mtext("SEE DETAIL 3/S-501", dxfattribs={"layer": "A-ANNO"}).set_location((1000, 1000))
    p = tmp_path / "plan.dxf"
    doc.saveas(p)
    return p


def test_dxf_summary(dxf_path):
    s = dxf_summary(dxf_path)
    assert {"S-GRID", "A-WALL", "A-ANNO"} <= set(s["layers"])
    assert s["counts"]["LINE"] == 4
    assert s["counts"]["LWPOLYLINE"] == 1
    assert s["counts"]["CIRCLE"] == 1
    assert s["counts"]["TEXT"] == 5
    assert s["counts"]["MTEXT"] == 1
    xmin, ymin, xmax, ymax = s["extents"]
    assert xmin == pytest.approx(-600, abs=1)
    assert ymax == pytest.approx(20600, abs=200)
    texts = {t[1]: t for t in s["texts"]}
    assert texts["ROOM 101"][0] == "A-ANNO"
    assert texts["ROOM 101"][2:] == pytest.approx((4000, 6000))
    assert texts["SEE DETAIL 3/S-501"][2:] == pytest.approx((1000, 1000))


def test_dxf_grid_lines(dxf_path):
    grid = {g[0]: g[1:] for g in dxf_grid_lines(dxf_path)}
    assert set(grid) == {"A", "B", "1", "2"}
    assert grid["A"] == pytest.approx((0, 0, 0, 20000))
    assert grid["B"] == pytest.approx((8000, 0, 8000, 20000))
    assert grid["1"] == pytest.approx((0, 0, 8000, 0))
    assert grid["2"] == pytest.approx((0, 12000, 8000, 12000))
