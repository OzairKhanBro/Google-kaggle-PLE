"""IFC containment / system / connectivity graph."""

import pytest

from toolkit.engcalc import scene
from toolkit.engcalc.cad_graph import ifc_graph
from tests.engcalc.test_scene import two_storey_spec


@pytest.fixture(scope="module")
def graph(tmp_path_factory):
    path = tmp_path_factory.mktemp("graph") / "g.ifc"
    report = scene.compile_ifc(two_storey_spec(), path, clash=False)
    return ifc_graph(path), report


def test_every_element_has_a_storey(graph):
    g, report = graph
    elements = [n for n, d in g.nodes.items() if d["kind"] == "element"]
    assert len(elements) == 12
    for guid in elements:
        assert g.storey_of(guid) in {"L1", "L2"}, guid
    assert {g.nodes[x]["tag"] for x in g.elements_of("L2")} == {"B1", "P1", "T1", "BW1", "AHU-1"}
    assert len(g.elements_of("L1")) == 6  # SL1 W1 C1 D1 X1 K1


def test_system_membership(graph):
    g, report = graph
    assert set(g.systems) == {"SA-1", "CHW", "ELEC"}
    assert {g.nodes[x]["tag"] for x in g.members("ELEC")} == {"T1", "BW1"}
    tray_guids = report.guids["T1"]
    assert all(g.nodes[x]["system"] == "ELEC" for x in tray_guids)
    assert g.nodes[report.guids["C1"][0]]["system"] is None


def test_connectivity_by_shared_endpoints(graph):
    g, report = graph
    a, b = report.guids["T1"]  # two runs of one polyline share the corner (9500, 1000, 7000)
    assert b in g.neighbours(a) and a in g.neighbours(b)
    assert g.neighbours(report.guids["D1"][0]) == []  # straight duct touches nothing
    assert ("connectivity", a, b) in {(k, x, y) for k, x, y in g.edges} or ("connectivity", b, a) in {(k, x, y) for k, x, y in g.edges}


def test_bbox_and_summary(graph):
    g, report = graph
    bb = g.nodes[report.guids["C1"][0]]["bbox"]
    assert bb == pytest.approx((4.8, 3.8, 0.0, 5.2, 4.2, 3.8), abs=1e-6)  # metres, world
    text = g.summary()
    assert "L1" in text and "L2" in text and "ELEC" in text
    assert "IfcCableCarrierSegment" in text


def test_orphans_detected(tmp_path):
    from toolkit.engcalc.cad import IfcBuilder

    b = IfcBuilder("O", "mm")
    l1 = b.storey("L1", 0)
    b.tray(l1, [(0, 0, 3000), (2000, 0, 3000)], 300, 100)  # no system
    b.save(tmp_path / "o.ifc")
    g = ifc_graph(tmp_path / "o.ifc")
    assert len(g.unsystemed()) == 1
    assert "no system" in g.summary()
