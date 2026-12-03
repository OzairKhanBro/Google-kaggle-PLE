"""Deliverable acceptance checks: ``check(path) -> (ok, detail)`` dispatched on file extension."""
from __future__ import annotations

import json
import py_compile
import tempfile
import zipfile
from pathlib import Path


def _zip(p: Path):
    with zipfile.ZipFile(p) as z:
        bad = z.testzip()
        if bad:
            return False, f"corrupt member {bad}"
        n = len(z.namelist())
    return (n > 0), f"{n} members"


def _xlsx(p: Path):
    import openpyxl

    wb = openpyxl.load_workbook(p)  # formulas as strings
    hits = []
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and "#REF!" in c.value:
                    hits.append(f"{ws.title}!{c.coordinate}")
    if hits:
        return False, "#REF! in " + ", ".join(hits[:10])
    return True, f"{len(wb.worksheets)} sheets"


def _docx(p: Path):
    import docx

    d = docx.Document(str(p))
    return True, f"{len(d.paragraphs)} paragraphs, {len(d.tables)} tables"


def _ifc(p: Path):
    import ifcopenshell

    m = ifcopenshell.open(str(p))
    n = len(m.by_type("IfcBuildingStorey"))
    return (n >= 1), f"{n} IfcBuildingStorey"


def _py(p: Path):
    with tempfile.TemporaryDirectory() as d:
        py_compile.compile(str(p), cfile=str(Path(d) / "x.pyc"), doraise=True)
    return True, "compiles"


def _text(p: Path):
    txt = p.read_text(encoding="utf-8", errors="replace")
    if not txt.strip():
        return False, "empty"
    if p.suffix.lower() == ".json":
        json.loads(txt)
    return True, f"{len(txt)} chars"


def _pdf(p: Path):
    import fitz

    with fitz.open(str(p)) as d:
        n = d.page_count
    return (n > 0), f"{n} pages"


def _dxf(p: Path):
    import ezdxf

    doc = ezdxf.readfile(str(p))
    return True, f"{len(doc.modelspace())} modelspace entities"


_HANDLERS = {".zip": _zip, ".xlsx": _xlsx, ".docx": _docx, ".ifc": _ifc, ".py": _py, ".md": _text,
             ".csv": _text, ".json": _text, ".txt": _text, ".pdf": _pdf, ".dxf": _dxf}


def check(path) -> tuple[bool, str]:
    """Check that a deliverable opens and is sane. Returns ``(ok, detail)``; never raises."""
    p = Path(path)
    if not p.is_file():
        return False, "file not found"
    h = _HANDLERS.get(p.suffix.lower())
    if h is None:
        return False, f"no checker for extension {p.suffix!r}"
    if p.stat().st_size == 0:
        return False, "empty file"
    try:
        return h(p)
    except Exception as e:  # any open/parse failure means the deliverable is bad
        return False, f"{type(e).__name__}: {str(e)[:200]}"
