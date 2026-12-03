import json
import zipfile

import ezdxf
import fitz
import ifcopenshell
import ifcopenshell.api
import openpyxl
import docx

from toolkit.engcalc.selfcheck import check


def test_missing_and_unknown(tmp_path):
    assert check(tmp_path / "nope.txt")[0] is False
    p = tmp_path / "a.bin"
    p.write_bytes(b"x")
    assert check(p)[0] is False


def test_zip(tmp_path):
    p = tmp_path / "a.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("a.txt", "hi")
        z.writestr("b.txt", "yo")
    ok, d = check(p)
    assert ok and "2" in d
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip")
    assert check(bad)[0] is False


def test_xlsx(tmp_path):
    p = tmp_path / "a.xlsx"
    wb = openpyxl.Workbook()
    wb.active["A1"] = 1
    wb.active["A2"] = "=A1*2"
    wb.save(p)
    assert check(p)[0] is True
    wb.active["A3"] = "=#REF!+1"
    wb.save(p)
    ok, d = check(p)
    assert not ok and "#REF!" in d
    q = tmp_path / "b.xlsx"
    wb = openpyxl.Workbook()
    wb.active["B2"] = "#REF!"
    wb.save(q)
    assert check(q)[0] is False
    c = tmp_path / "c.xlsx"
    c.write_bytes(b"junk")
    assert check(c)[0] is False


def test_docx(tmp_path):
    p = tmp_path / "a.docx"
    d = docx.Document()
    d.add_paragraph("hello")
    d.save(p)
    assert check(p)[0] is True
    b = tmp_path / "b.docx"
    b.write_bytes(b"junk")
    assert check(b)[0] is False


def test_ifc(tmp_path):
    m = ifcopenshell.api.run("project.create_file", version="IFC4")
    proj = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcProject", name="P")
    ifcopenshell.api.run("unit.assign_unit", m)
    site = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcSite", name="S")
    bld = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcBuilding", name="B")
    ifcopenshell.api.run("aggregate.assign_object", m, products=[site], relating_object=proj)
    ifcopenshell.api.run("aggregate.assign_object", m, products=[bld], relating_object=site)
    p0 = tmp_path / "none.ifc"
    m.write(str(p0))
    ok, d = check(p0)
    assert not ok and "storey" in d.lower()
    st = ifcopenshell.api.run("root.create_entity", m, ifc_class="IfcBuildingStorey", name="L1")
    ifcopenshell.api.run("aggregate.assign_object", m, products=[st], relating_object=bld)
    p1 = tmp_path / "one.ifc"
    m.write(str(p1))
    ok, d = check(p1)
    assert ok and "1" in d
    bad = tmp_path / "bad.ifc"
    bad.write_text("garbage")
    assert check(bad)[0] is False


def test_py(tmp_path):
    g = tmp_path / "g.py"
    g.write_text("x = 1\n")
    assert check(g)[0] is True
    b = tmp_path / "b.py"
    b.write_text("def (:\n")
    assert check(b)[0] is False
    assert not (tmp_path / "__pycache__").exists()


def test_text_types(tmp_path):
    for name, body, ok in [("a.md", "# hi", True), ("a.txt", "", False), ("a.csv", "a,b\n1,2", True),
                           ("e.csv", "  \n", False), ("a.json", json.dumps({"a": 1}), True),
                           ("b.json", "{bad", False)]:
        p = tmp_path / name
        p.write_text(body)
        assert check(p)[0] is ok, name


def test_pdf(tmp_path):
    p = tmp_path / "a.pdf"
    doc = fitz.open()
    doc.new_page()
    doc.new_page()
    doc.save(p)
    ok, d = check(p)
    assert ok and "2" in d
    b = tmp_path / "b.pdf"
    b.write_bytes(b"nope")
    assert check(b)[0] is False


def test_dxf(tmp_path):
    p = tmp_path / "a.dxf"
    doc = ezdxf.new()
    doc.modelspace().add_line((0, 0), (1, 1))
    doc.saveas(p)
    assert check(p)[0] is True
    b = tmp_path / "b.dxf"
    b.write_text("garbage")
    assert check(b)[0] is False
