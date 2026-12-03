"""Document I/O helpers: PDF, XLSX, DOCX, CSV/JSON and validated zip building.

Pure I/O, no engineering formulas. Heavy libraries are imported lazily so the module
imports even when an optional dependency (pymupdf, pdfplumber, python-docx) is absent.
Pages are 1-based everywhere.
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any, Iterable


def _pages(n: int, pages: Iterable[int] | None) -> list[int]:
    return list(range(1, n + 1)) if pages is None else [p for p in pages if 1 <= p <= n]


# ---------------------------------------------------------------- PDF
def pdf_text(path, pages: Iterable[int] | None = None) -> list[tuple[int, str]]:
    """Extract text per page as [(page_no_1based, text)]. Uses pymupdf, falls back to pypdf."""
    try:
        import pymupdf
    except ImportError:
        from pypdf import PdfReader
        r = PdfReader(str(path))
        return [(p, r.pages[p - 1].extract_text() or "") for p in _pages(len(r.pages), pages)]
    with pymupdf.open(str(path)) as doc:
        return [(p, doc[p - 1].get_text()) for p in _pages(len(doc), pages)]


def pdf_tables(path, page: int) -> list[list[list[str]]]:
    """Tables on a 1-based page via pdfplumber: ruled-line strategy first, then text strategy.

    Returns list of tables, each a list of rows of cell strings (None -> ""); blank rows dropped.
    """
    import pdfplumber
    with pdfplumber.open(str(path)) as pdf:
        pg = pdf.pages[page - 1]
        tables = pg.extract_tables()
        if not tables:
            tables = pg.extract_tables({"vertical_strategy": "text", "horizontal_strategy": "text"})
    out = []
    for t in tables:
        rows = [[(c or "").strip() for c in row] for row in t]
        rows = [r for r in rows if any(r)]
        if rows:
            out.append(rows)
    return out


def pdf_render(path, page: int, dpi: int = 150, box: tuple[float, float, float, float] | None = None) -> bytes:
    """Render a 1-based page to PNG bytes. `box` = (x0, y0, x1, y1) in PDF points (72/in) crops."""
    import pymupdf
    with pymupdf.open(str(path)) as doc:
        clip = pymupdf.Rect(*box) if box else None
        return doc[page - 1].get_pixmap(dpi=dpi, clip=clip).tobytes("png")


def pdf_find(path, pattern: str, context: int = 40) -> list[tuple[int, str]]:
    """Regex search (case-insensitive) over page text; returns [(page, snippet)] with `context` chars around."""
    rx = re.compile(pattern, re.I)
    hits = []
    for p, txt in pdf_text(path):
        flat = re.sub(r"\s+", " ", txt)
        for m in rx.finditer(flat):
            hits.append((p, flat[max(0, m.start() - context):m.end() + context].strip()))
    return hits


# ---------------------------------------------------------------- XLSX
def xlsx_dump(path) -> dict[str, list[list[Any]]]:
    """Read every sheet as rows; formula cells are returned as their '=...' strings (not cached values)."""
    import openpyxl
    wb = openpyxl.load_workbook(str(path), data_only=False)
    return {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}


def xlsx_write(path, sheets: dict[str, list[list[Any]]], formulas: bool = True) -> None:
    """Write {sheet: rows}. Strings starting with '=' are formulas if `formulas`, else literal text."""
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(str(name)[:31])
        for row in rows:
            ws.append(list(row))
        if not formulas:
            for r in ws.iter_rows():
                for c in r:
                    if isinstance(c.value, str) and c.value.startswith("="):
                        c.data_type = "s"
    wb.save(str(path))


# ---------------------------------------------------------------- DOCX
_HEADINGS = {"h1": 1, "h2": 2}


def docx_write(path, blocks: list[tuple[str, Any]]) -> None:
    """Write a docx from blocks (kind, payload): h1/h2/p -> str; bullets -> list[str]; table -> list of rows."""
    import docx
    d = docx.Document()
    for kind, payload in blocks:
        if kind in _HEADINGS:
            d.add_heading(str(payload), level=_HEADINGS[kind])
        elif kind == "p":
            d.add_paragraph(str(payload))
        elif kind == "bullets":
            for item in payload:
                d.add_paragraph(str(item), style="List Bullet")
        elif kind == "table":
            rows = [list(r) for r in payload]
            if not rows:
                continue
            t = d.add_table(rows=len(rows), cols=max(len(r) for r in rows))
            t.style = "Table Grid"
            for i, r in enumerate(rows):
                for j, v in enumerate(r):
                    t.cell(i, j).text = "" if v is None else str(v)
        else:
            raise ValueError(f"unknown docx block kind: {kind!r}")
    d.save(str(path))


def docx_text(path) -> str:
    """Plain text of a docx: paragraphs, then tables as tab-separated rows."""
    import docx
    d = docx.Document(str(path))
    lines = [p.text for p in d.paragraphs]
    for t in d.tables:
        lines += ["\t".join(c.text for c in row.cells) for row in t.rows]
    return "\n".join(lines)


# ---------------------------------------------------------------- CSV / JSON
def csv_read(path) -> list[list[str]]:
    with open(path, newline="", encoding="utf-8") as f:
        return [row for row in csv.reader(f)]


def csv_write(path, rows: Iterable[Iterable[Any]]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)


def json_read(path) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def json_write(path, obj: Any) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------- zip
def _check_member(arcname: str, data: bytes) -> None:
    """Basic open-check by extension; raises ValueError if the member cannot be opened."""
    ext = Path(arcname).suffix.lower()
    try:
        if ext in (".xlsx", ".xlsm"):
            import openpyxl
            openpyxl.load_workbook(io.BytesIO(data)).close()
        elif ext == ".docx":
            import docx
            docx.Document(io.BytesIO(data))
        elif ext == ".pdf":
            import pymupdf
            with pymupdf.open(stream=data, filetype="pdf") as doc:
                if len(doc) < 1:
                    raise ValueError("no pages")
        elif ext == ".json":
            json.loads(data.decode("utf-8"))
        elif ext == ".csv":
            list(csv.reader(io.StringIO(data.decode("utf-8"))))
        elif ext == ".zip":
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                if zf.testzip() is not None:
                    raise ValueError("corrupt zip entry")
        elif len(data) == 0:
            raise ValueError("empty file")
    except Exception as e:
        raise ValueError(f"zip member {arcname!r} failed open-check: {e}") from e


def zip_build(path, files: dict[str, Any], validate: bool = True) -> None:
    """Build a zip from {arcname: source_path_or_bytes}. With `validate`, every member is open-checked
    (xlsx/docx/pdf/json/csv/zip by extension, others non-empty) BEFORE the zip is written;
    any failure raises ValueError and no zip is created. Missing sources raise FileNotFoundError."""
    loaded: dict[str, bytes] = {}
    for arc, src in files.items():
        loaded[arc] = bytes(src) if isinstance(src, (bytes, bytearray)) else Path(src).read_bytes()
        if validate:
            _check_member(arc, loaded[arc])
    tmp = Path(str(path) + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        for arc, data in loaded.items():
            zf.writestr(arc, data)
    tmp.replace(path)
