"""Harness-side document and image helpers behind `read_file` and `view_image`.

All functions take a *local* path (the workspace mirror or a temporary copy of
a task-container file) and use the toolkit (`toolkit.engcalc.docs_io`, `cad`)
where it applies. Nothing here talks to the task container.
"""

from __future__ import annotations

import io
import json
import os
import tempfile
from pathlib import Path
from typing import Any

STRUCTURED = {".pdf", ".xlsx", ".xlsm", ".docx", ".dxf", ".ifc"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff"}
MAX_SIDE = 1568
RENDER_DPI = 150
MAX_ROWS = 40
MAX_COLS = 20


def is_structured(path: str) -> bool:
  return Path(path).suffix.lower() in STRUCTURED


def temp_copy(data: bytes, suffix: str) -> str:
  """Writes `data` to a temporary file and returns its path (caller removes)."""
  fd, name = tempfile.mkstemp(suffix=suffix, prefix="stamp-")
  with os.fdopen(fd, "wb") as fh:
    fh.write(data)
  return name


def summarize(local: str) -> str:
  """Structural text summary of a PDF/XLSX/DOCX/DXF/IFC file at `local`."""
  ext = Path(local).suffix.lower()
  if ext == ".pdf":
    return pdf_pages_text(local)
  if ext in (".xlsx", ".xlsm"):
    return xlsx_summary(local)
  if ext == ".docx":
    from toolkit.engcalc.docs_io import docx_text

    return docx_text(local)
  if ext == ".dxf":
    from toolkit.engcalc.cad import dxf_summary

    return _dumps(dxf_summary(local))
  if ext == ".ifc":
    from toolkit.engcalc.cad import ifc_summary

    return _dumps(ifc_summary(local))
  raise ValueError(f"no structural reader for {ext}")


def pdf_pages_text(local: str, pages: list[int] | None = None) -> str:
  from toolkit.engcalc.docs_io import pdf_text

  parts = []
  for page, text in pdf_text(local, pages):
    parts.append(f"=== page {page} ===\n{text.rstrip()}")
  return "\n".join(parts) if parts else "(empty pdf)"


def xlsx_summary(local: str) -> str:
  from openpyxl import load_workbook

  out = []
  workbook = load_workbook(local, read_only=True, data_only=False)
  try:
    for sheet in workbook.worksheets:
      out.append(f"=== sheet {sheet.title!r}: {sheet.max_row or '?'} rows x {sheet.max_column or '?'} cols ===")
      for row in sheet.iter_rows(max_row=MAX_ROWS, max_col=MAX_COLS, values_only=True):
        cells = ["" if c is None else str(c) for c in row]
        if any(cells):
          out.append("\t".join(cells).rstrip("\t"))
      if sheet.max_row and sheet.max_row > MAX_ROWS:
        out.append(f"... {sheet.max_row - MAX_ROWS} more rows")
  finally:
    workbook.close()
  return "\n".join(out) if out else "(empty workbook)"


def _dumps(obj: Any) -> str:
  return json.dumps(obj, indent=1, default=str)


def render(local: str, page: int = 1, zoom_box: Any = None) -> bytes:
  """PNG bytes (longest side <= 1568 px) of a PDF page or raster image.

  Args:
    local: Local path to a `.pdf` or raster image.
    page: 1-based PDF page (ignored for images).
    zoom_box: Optional `(x0, y0, x1, y1)` fractions of width/height to crop.
  """
  from PIL import Image

  ext = Path(local).suffix.lower()
  box = _box(zoom_box)
  if ext == ".pdf":
    import pymupdf

    with pymupdf.open(local) as doc:
      if not 1 <= page <= len(doc):
        raise ValueError(f"page {page} out of range 1..{len(doc)}")
      pg = doc[page - 1]
      rect = pg.rect
      clip = None
      if box:
        clip = pymupdf.Rect(
            rect.x0 + box[0] * rect.width, rect.y0 + box[1] * rect.height,
            rect.x0 + box[2] * rect.width, rect.y0 + box[3] * rect.height,
        )
      png = pg.get_pixmap(dpi=RENDER_DPI, clip=clip).tobytes("png")
    img = Image.open(io.BytesIO(png))
  else:
    img = Image.open(local)
    if box:
      w, h = img.size
      img = img.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))
  img = img.convert("RGB") if img.mode not in ("RGB", "L") else img
  w, h = img.size
  scale = MAX_SIDE / max(w, h)
  if scale < 1:
    img = img.resize((max(1, round(w * scale)), max(1, round(h * scale))))
  buf = io.BytesIO()
  img.save(buf, format="PNG")
  return buf.getvalue()


def _box(zoom_box: Any) -> tuple[float, float, float, float] | None:
  if not zoom_box:
    return None
  vals = [float(v) for v in zoom_box]
  if len(vals) != 4 or not (0 <= vals[0] < vals[2] <= 1 and 0 <= vals[1] < vals[3] <= 1):
    raise ValueError("zoom_box must be [x0, y0, x1, y1] fractions with x0<x1, y0<y1 in 0..1")
  return vals[0], vals[1], vals[2], vals[3]
