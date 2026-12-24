"""Deliverable acceptance checks: ``check(path) -> (ok, detail)`` dispatched on file extension.

``placeholder(path) -> str`` says why a file that opens is still an unfinished skeleton, or "" when it has content.
"""
from __future__ import annotations

import json
import py_compile
import re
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


MIN_WORDS = 12  # a finished memo or calculation has more words than this besides its headings
_FILLER = re.compile(r"\b(tbd|tbc|todo|placeholder|lorem ipsum|to be (?:completed|added|determined|written|filled)|"
                     r"coming soon|skeleton)\b", re.I)


def _thin(text: str) -> str:
    """Reason the prose in `text` is a stub, or ""."""
    filler = _FILLER.findall(text)
    words = re.findall(r"[A-Za-z0-9][\w.,/%-]*", _FILLER.sub(" ", text))
    if len(words) < MIN_WORDS:
        return f"only {len(words)} words of content" + (f" besides {filler[0]!r}" if filler else "")
    if len(filler) >= 3 and len(words) < 40 * len(filler):
        return f"{len(filler)} placeholder markers such as {filler[0]!r}"
    return ""


def _bare(rows) -> bool:
    """True for a sheet with nothing below its header, or with row labels whose value columns are all blank."""
    kept = []
    for row in rows:
        cells = [None if c is None or not str(c).strip() or _FILLER.fullmatch(str(c).strip()) else c for c in row]
        if any(c is not None for c in cells):
            kept.append(cells)
    if any(c is not None and (not isinstance(c, str) or c.startswith("=")) for cells in kept for c in cells):
        return False  # a number, a date or a formula: more than labels
    if len(kept) < 2:
        return True
    headed = [i for i, c in enumerate(kept[0]) if c is not None]
    blank = [i for i in headed if all(i >= len(cells) or cells[i] is None for cells in kept[1:])]
    return len(kept) >= 3 and len(headed) >= 2 and 2 * len(blank) >= len(headed)


def _only_zeros(rows) -> bool:
    """A table of at least 8 numbers in 2 rows or more, all of them 0."""
    numbers = [[v for v in r if isinstance(v, (int, float)) and not isinstance(v, bool)] for r in rows]
    numbers = [r for r in numbers if r]
    return len(numbers) >= 2 and sum(map(len, numbers)) >= 8 and not any(v for r in numbers for v in r)


def _ph_xlsx(p: Path) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(p, read_only=True)
    try:
        bare, zero = [], []
        for ws in wb.worksheets:
            rows = list(ws.iter_rows(max_row=2000, values_only=True))
            if _bare(rows):
                bare.append(ws.title)
            elif _only_zeros(rows):
                zero.append(ws.title)
        if len(bare) == len(wb.worksheets):
            return "every sheet is empty except a header row or row labels"
        if len(bare) >= 2 and 2 * len(bare) >= len(wb.worksheets):
            return (f"{len(bare)} of {len(wb.worksheets)} sheets are empty except a header row or row labels: "
                    f"{', '.join(bare[:12])}")
        if len(zero) >= 2 or len(zero) == len(wb.worksheets):  # one table may be zero for a reason
            return (f"every number is 0 in {', '.join(zero[:12])}: calculate these values from the source documents; "
                    "leave a value you cannot calculate blank and say why, never invent one")
        return ""
    finally:
        wb.close()


def _ph_docx(p: Path) -> str:
    import docx

    d = docx.Document(str(p))
    body = [x.text for x in d.paragraphs if not (x.style is not None and x.style.name.lower().startswith(("heading", "title", "toc")))]
    cells = [c.text for t in d.tables for r in t.rows for c in r.cells]
    return _thin("\n".join(body + cells))


def _ph_pdf(p: Path) -> str:
    import fitz

    with fitz.open(str(p)) as d:
        if any(page.get_images() or page.get_drawings() for page in d):
            return ""
        return _thin("\n".join(page.get_text() for page in d))


def _ph_text(p: Path) -> str:
    text = p.read_text(encoding="utf-8", errors="replace")
    if p.suffix.lower() == ".csv":
        rows = [ln for ln in text.splitlines() if ln.strip(" ,;\t")]
        return "no rows below the header" if len(rows) < 2 else ""
    if p.suffix.lower() == ".md":
        text = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    return _thin(text)


_PLACEHOLDER = {".xlsx": _ph_xlsx, ".docx": _ph_docx, ".pdf": _ph_pdf, ".md": _ph_text, ".csv": _ph_text}


def placeholder(path) -> str:
    """Why the deliverable at `path` is still a skeleton, or "" (also for types without a test). Never raises."""
    p = Path(path)
    h = _PLACEHOLDER.get(p.suffix.lower())
    try:
        return h(p) if h else ""
    except Exception:
        return ""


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
