import csv
import json
import zipfile

import docx
import openpyxl
import pymupdf
import pytest

from toolkit.engcalc import docs_io


@pytest.fixture()
def pdf_path(tmp_path):
    p = tmp_path / "t.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 60), "Wind load summary 25 psf")
    # ruled 2x3 table
    x0, y0, w, h = 72, 100, 100, 24
    for r in range(4):
        page.draw_line((x0, y0 + r * h), (x0 + 2 * w, y0 + r * h))
    for c in range(3):
        page.draw_line((x0 + c * w, y0), (x0 + c * w, y0 + 3 * h))
    cells = [["Item", "Value"], ["Dead", "10"], ["Live", "20"]]
    for r, row in enumerate(cells):
        for c, t in enumerate(row):
            page.insert_text((x0 + c * w + 5, y0 + r * h + 16), t)
    doc.new_page().insert_text((72, 60), "Second page seismic Cs = 0.12")
    doc.save(p)
    doc.close()
    return p


def test_pdf_text_all_and_subset(pdf_path):
    out = docs_io.pdf_text(pdf_path)
    assert [p for p, _ in out] == [1, 2]
    assert "Wind load" in out[0][1]
    assert docs_io.pdf_text(pdf_path, pages=[2])[0][0] == 2
    assert "seismic" in docs_io.pdf_text(pdf_path, pages=[2])[0][1]


def test_pdf_tables(pdf_path):
    t = docs_io.pdf_tables(pdf_path, 1)
    assert t[0] == [["Item", "Value"], ["Dead", "10"], ["Live", "20"]]
    assert docs_io.pdf_tables(pdf_path, 2) == []


def test_pdf_render(pdf_path):
    png = docs_io.pdf_render(pdf_path, 1, dpi=72)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pix = pymupdf.Pixmap(png)
    assert (pix.width, pix.height) == (595, 842)
    crop = pymupdf.Pixmap(docs_io.pdf_render(pdf_path, 1, dpi=72, box=(0, 0, 100, 50)))
    assert (crop.width, crop.height) == (100, 50)


def test_pdf_find(pdf_path):
    hits = docs_io.pdf_find(pdf_path, r"Cs\s*=\s*[\d.]+")
    assert len(hits) == 1 and hits[0][0] == 2 and "Cs = 0.12" in hits[0][1]
    assert docs_io.pdf_find(pdf_path, "nomatch") == []


def test_xlsx_roundtrip_formulas(tmp_path):
    p = tmp_path / "x.xlsx"
    docs_io.xlsx_write(p, {"Calc": [["B", "L", "Area"], [4, 5, "=A2*B2"]], "Two": [["x"], [1]]})
    d = docs_io.xlsx_dump(p)
    assert list(d) == ["Calc", "Two"]
    assert d["Calc"][1] == [4, 5, "=A2*B2"]
    # formulas=False writes strings literally
    q = tmp_path / "y.xlsx"
    docs_io.xlsx_write(q, {"S": [["=1+1"]]}, formulas=False)
    assert openpyxl.load_workbook(q)["S"]["A1"].data_type == "s"


def test_docx_write_and_text(tmp_path):
    p = tmp_path / "m.docx"
    docs_io.docx_write(p, [
        ("h1", "Memo"), ("h2", "Sub"), ("p", "Hello world"),
        ("bullets", ["alpha", "beta"]),
        ("table", [["a", "b"], ["1", "2"]]),
    ])
    d = docx.Document(p)
    assert d.paragraphs[0].style.name == "Heading 1"
    assert len(d.tables) == 1 and d.tables[0].cell(1, 1).text == "2"
    txt = docs_io.docx_text(p)
    for s in ["Memo", "Sub", "Hello world", "alpha", "beta", "a\tb", "1\t2"]:
        assert s in txt
    with pytest.raises(ValueError):
        docs_io.docx_write(p, [("bogus", "x")])


def test_csv_json_helpers(tmp_path):
    c = tmp_path / "a.csv"
    docs_io.csv_write(c, [["a", "b"], [1, 2]])
    assert docs_io.csv_read(c) == [["a", "b"], ["1", "2"]]
    j = tmp_path / "a.json"
    docs_io.json_write(j, {"k": [1, 2]})
    assert docs_io.json_read(j) == {"k": [1, 2]}


def test_zip_build_validates(tmp_path, pdf_path):
    x = tmp_path / "x.xlsx"
    docs_io.xlsx_write(x, {"S": [[1]]})
    d = tmp_path / "d.docx"
    docs_io.docx_write(d, [("p", "hi")])
    notes = tmp_path / "n.md"
    notes.write_text("hi")
    z = tmp_path / "out.zip"
    docs_io.zip_build(z, {"calc/x.xlsx": x, "m.docx": d, "s.pdf": pdf_path, "n.md": notes,
                          "inline.txt": b"bytes"})
    with zipfile.ZipFile(z) as zf:
        assert sorted(zf.namelist()) == ["calc/x.xlsx", "inline.txt", "m.docx", "n.md", "s.pdf"]


def test_zip_build_rejects_corrupt_member(tmp_path):
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"not a zip")
    z = tmp_path / "out.zip"
    with pytest.raises(ValueError):
        docs_io.zip_build(z, {"bad.xlsx": bad})
    assert not z.exists()
    docs_io.zip_build(z, {"bad.xlsx": bad}, validate=False)
    assert z.exists()
    with pytest.raises(FileNotFoundError):
        docs_io.zip_build(tmp_path / "z2.zip", {"a.txt": tmp_path / "missing.txt"})


def test_zip_build_rejects_bad_json(tmp_path):
    j = tmp_path / "a.json"
    j.write_text("{oops")
    with pytest.raises(ValueError):
        docs_io.zip_build(tmp_path / "o.zip", {"a.json": j})
