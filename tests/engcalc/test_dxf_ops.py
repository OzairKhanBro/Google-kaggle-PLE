"""DXF revision ops (ezdxf) and before/after diff."""

import ezdxf
import pytest

from toolkit.engcalc.dxf_ops import apply_ops, diff, list_entities


@pytest.fixture
def dxf_in(tmp_path):
    doc = ezdxf.new("R2010")
    doc.layers.add("A-ANNO")
    doc.layers.add("A-WALL")
    msp = doc.modelspace()
    msp.add_line((0, 0), (8000, 0), dxfattribs={"layer": "A-WALL"})
    msp.add_line((0, 0), (0, 6000), dxfattribs={"layer": "A-WALL"})
    msp.add_circle((4000, 3000), 500, dxfattribs={"layer": "A-WALL"})
    msp.add_text("ROOM 101", dxfattribs={"layer": "A-ANNO"}).set_placement((4000, 3000))
    msp.add_text("PANEL LP-1", dxfattribs={"layer": "A-ANNO"}).set_placement((1000, 1000))
    p = tmp_path / "in.dxf"
    doc.saveas(p)
    return p


def _handles(path):
    return {(e["type"], e.get("text")): e["handle"] for e in list_entities(path)}


def test_list_entities(dxf_in):
    ents = list_entities(dxf_in)
    assert len(ents) == 5
    t = next(e for e in ents if e.get("text") == "ROOM 101")
    assert t["layer"] == "A-ANNO" and t["x"] == pytest.approx(4000) and t["y"] == pytest.approx(3000)
    assert all(len(e["handle"]) > 0 for e in ents)


def test_apply_ops_round_trip_and_diff(dxf_in, tmp_path):
    h = _handles(dxf_in)
    out = tmp_path / "out.dxf"
    ops = [
        {"op": "add_text", "layer": "A-ANNO", "x": 2000, "y": 5000, "text": "REV 1", "height": 250},
        {"op": "move_entity", "handle": h[("CIRCLE", None)], "dx": 1000, "dy": -500},
        {"op": "change_layer", "handle": h[("TEXT", "PANEL LP-1")], "layer": "E-ANNO"},
        {"op": "add_line", "layer": "A-WALL", "start": [8000, 0], "end": [8000, 6000]},
        {"op": "delete_entity", "handle": h[("LINE", None)]},
        {"op": "replace_text", "handle": h[("TEXT", "ROOM 101")], "text": "ROOM 102"},
    ]
    report = apply_ops(dxf_in, ops, out)
    assert report.ok and report.applied == 6 and report.errors == []
    assert report.counts_after["A-ANNO"]["TEXT"] == 2  # ROOM 102 + REV 1 (PANEL moved to E-ANNO)
    assert report.counts_after["E-ANNO"]["TEXT"] == 1
    assert report.counts_after["A-WALL"]["LINE"] == 2  # one deleted, one added
    assert report.counts_before["A-WALL"]["LINE"] == 2

    d = diff(dxf_in, out)
    assert len(d["added"]) == 2 and {e["type"] for e in d["added"]} == {"TEXT", "LINE"}
    assert len(d["removed"]) == 1 and d["removed"][0]["type"] == "LINE"
    assert d["text_changes"] == [{"handle": h[("TEXT", "ROOM 101")], "old": "ROOM 101", "new": "ROOM 102"}]
    assert d["layer_changes"] == [{"handle": h[("TEXT", "PANEL LP-1")], "old": "A-ANNO", "new": "E-ANNO"}]
    assert len(d["moved"]) == 1
    assert d["moved"][0]["dx"] == pytest.approx(1000) and d["moved"][0]["dy"] == pytest.approx(-500)
    text = d["summary"]
    assert "ROOM 102" in text and "E-ANNO" in text

    # the moved circle really moved
    circ = next(e for e in list_entities(out) if e["type"] == "CIRCLE")
    assert (circ["x"], circ["y"]) == pytest.approx((5000, 2500))
    # new layer was created in the layer table
    assert "E-ANNO" in ezdxf.readfile(str(out)).layers


def test_bad_ops_reported_not_raised(dxf_in, tmp_path):
    out = tmp_path / "bad.dxf"
    report = apply_ops(dxf_in, [{"op": "move_entity", "handle": "FFFF", "dx": 1, "dy": 1}, {"op": "explode"}], out)
    assert not report.ok and report.applied == 0 and len(report.errors) == 2
    assert "FFFF" in report.errors[0] and "explode" in report.errors[1]
    assert out.exists()  # file still written (unchanged copy)
    assert diff(dxf_in, out)["added"] == [] and diff(dxf_in, out)["removed"] == []
