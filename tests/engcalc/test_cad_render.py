"""Plan-view PNG rendering from a scene spec or an IFC file."""

import numpy as np
import pytest
from PIL import Image

from toolkit.engcalc import scene
from toolkit.engcalc.cad_render import compile_dxf, render_dxf, render_plan, section
from tests.engcalc.test_scene import two_storey_spec


def _png(path):
    im = Image.open(path).convert("RGB")
    return np.asarray(im)


def test_render_from_spec_writes_png(tmp_path):
    out = tmp_path / "L1.png"
    info = render_plan(two_storey_spec(), "L1", out)
    assert out.exists() and out.stat().st_size > 1000
    px = _png(out)
    assert max(px.shape[:2]) <= 1568
    assert info["elements"] == 6  # SL1 W1 C1 D1 X1 + keep-out K1
    # keep-out hatched red: some clearly red pixels exist
    red = (px[..., 0] > 180) & (px[..., 1] < 90) & (px[..., 2] < 90)
    assert red.sum() > 20


def test_render_from_ifc_with_highlight(tmp_path):
    ifc = tmp_path / "r.ifc"
    report = scene.compile_ifc(two_storey_spec(), ifc, clash=False)
    plain = tmp_path / "plain.png"
    hi = tmp_path / "hi.png"
    render_plan(ifc, "L2", plain)
    info = render_plan(ifc, "L2", hi, highlight=["AHU-1"])
    assert info["elements"] == 6  # B1 P1 T1(2 runs) BW1 AHU-1
    a, b = _png(plain), _png(hi)
    assert a.shape == b.shape
    # highlight colour (orange) appears only in the highlighted image
    def orange(px):
        return ((px[..., 0] > 220) & (px[..., 1] > 90) & (px[..., 1] < 180) & (px[..., 2] < 60)).sum()
    assert orange(b) > 50 and orange(a) < 5


def test_unknown_storey(tmp_path):
    with pytest.raises(ValueError, match="storey"):
        render_plan(two_storey_spec(), "L7", tmp_path / "x.png")


def test_render_dxf(tmp_path):
    import ezdxf

    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    msp.add_line((0, 0), (5000, 0))
    msp.add_circle((2500, 2500), 1000)
    msp.add_text("ROOM").set_placement((100, 100))
    doc.saveas(tmp_path / "d.dxf")
    out = tmp_path / "d.png"
    render_dxf(tmp_path / "d.dxf", out)
    px = _png(out)
    assert out.stat().st_size > 500 and max(px.shape[:2]) <= 1568
    assert px.min() < 128  # something dark was drawn on the light background


def test_scene_dxf_and_ifc_section(tmp_path):
    import ezdxf

    spec = two_storey_spec()
    drawing = tmp_path / "storey.dxf"
    count = compile_dxf(spec, "L1", drawing)
    doc = ezdxf.readfile(drawing)
    assert count == len(doc.modelspace().query("LWPOLYLINE")) > 0
    assert doc.units == ezdxf.units.MM
    model = tmp_path / "storey.ifc"
    scene.compile_ifc(spec, model, clash=False, validate=False)
    out = tmp_path / "section.png"
    assert section(model, "L1", out, cut_at=500)["elements"] > 0
    assert out.stat().st_size > 1000
