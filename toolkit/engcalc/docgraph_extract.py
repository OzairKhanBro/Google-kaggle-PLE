"""Pure extraction for the document graph: per-file text units and cross-reference tokens.

No engineering formulas here. `extract(path)` returns `Unit`s (a PDF page, an
xlsx sheet/table, a DXF model space, an IFC storey, a docx/md heading section);
each unit carries plain `text` and optional `spans` = `(start, end, bbox)` so a
regex match on `text` can be mapped back to a bounding box in page fractions
(`bbox_for`). `extract_refs(text)` finds drawing-sheet references, detail
call-outs, code clauses (ASCE 7 §12.8, NEC 310.16, ACI 318 22.5, CSI sections
like 03 30 00), grid labels (B/3, grid C) and equipment tags (AHU-1, XFMR-T1)
with deterministic regexes only. Heavy libraries are imported lazily so the
module imports anywhere (task-side too).

Bounding boxes are `(x0, y0, x1, y1)` fractions of the page (0..1, y down), the
format `view_image(zoom_box=...)` takes.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path
from typing import Any, Callable

MAX_ROWS = 400  # xlsx/csv rows read per sheet
MAX_COLS = 40
MAX_TEXT = 200_000  # characters kept per unit
PAD = 0.012  # half-size of the box around a DXF text insertion point (fraction of the extent)

Bbox = tuple[float, float, float, float]


@dataclasses.dataclass
class Unit:
  """One text-bearing piece of a file."""

  kind: str  # page | sheet | table | storey | section | text
  title: str
  text: str
  page: int | None = None  # 1-based PDF page
  sheet_id: str | None = None  # drawing sheet number found in the title block (PDF pages)
  spans: list[tuple[int, int, Bbox]] = dataclasses.field(default_factory=list)
  meta: dict[str, Any] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True)
class Ref:
  """A cross-reference token found in text."""

  kind: str  # sheet | detail | clause | csi | grid | tag
  key: str  # hub node id: "sheet:S-201", "spec:ASCE 7 §12.8", "grid:B/3", "tag:AHU-1"
  label: str  # text as written
  start: int
  end: int


# --- reference regexes ---------------------------------------------------------------

_CODES = (
    r"ASCE\s?7|ASCE\s?41|ACI\s?318|ACI\s?\d{3}|AISC\s?360|AISC\s?341|AISC\s?358|NEC|NFPA\s?\d{1,3}|"
    r"ASHRAE\s?\d{2,3}(?:\.\d)?|IBC|IEBC|IRC|IPC|IMC|IECC|AASHTO|ASME\s?B31\.\d{1,2}|ASME\s?[A-Z]{1,3}\d{0,2}|"
    r"API\s?\d{3,4}|EN\s?199\d(?:-\d){0,2}|BS\s?\d{4,5}|TMS\s?402|TMS\s?602|NDS|AWS\s?D1\.\d|OSHA\s?19\d{2}|"
    r"ASTM\s?[A-Z]\d{1,4}|UL\s?\d{2,4}|IEEE\s?\d{2,4}|NESC|CSA\s?[A-Z]\d{1,3}|AWWA\s?[A-Z]\d{3}|SMACNA|ICC\s?\d{3}"
)
_SECT = r"(?:§|Section|Sec\.?|Sect\.?|Clause|Cl\.?|Table|Tbl\.?|Eq\.?|Eqn\.?|Equation|Art\.?|Article|Chapter|Ch\.?|Para\.?)"
_NUM = r"\d{1,3}(?:\.\d{1,3})*(?:-\d{1,3})?(?:\([a-z0-9]\))?"
DETAIL_RE = re.compile(r"\b(?:detail|dtl\.?|section|sect\.?|sec\.?|elev(?:ation)?\.?)\s*(\d{1,3}|[A-Z])\s*/\s*([A-Z]{1,2}-\d{3}(?:\.\d{1,2})?[A-Z]?)\b", re.I)
CLAUSE_RE = re.compile(
    rf"\b({_CODES})(?:[- ]?(?:19|20)\d{{2}})?(?:[- ]?\d{{2}}(?!\d))?\s*,?\s*(?:({_SECT})\s*)?({_NUM})(?![\w/])", re.I)
SECTION_RE = re.compile(rf"§\s*({_NUM})(?![\w/])")
CSI_RE = re.compile(r"(?<![\d.])(\d{2} \d{2} \d{2}(?:\.\d{2})?)(?![\d.])")
SHEET_RE = re.compile(r"(?<![\w/.-])([A-Z]{1,2}-\d{3}(?:\.\d{1,2})?[A-Z]?)(?![\w-])(?!\.\w)")  # "S-201." is fine
GRID_RE = re.compile(r"(?<![\w/])([A-Z]{1,2})\s?/\s?(\d{1,2})(?![\w/])|(?<![\w/])(\d{1,2})\s?/\s?([A-Z]{1,2})(?![\w/])|"
                     r"\b(?:grid(?:s|line|lines)?|gridline|column\s+line|col\.?\s*line)\s+([A-Z]{1,2}|\d{1,2})(?![\w/.])", re.I)
TAG_RE = re.compile(r"(?<![\w/.-])([A-Z]{1,4})-([A-Z]?\d{1,4}[A-Z]?)(?![\w-])(?!\.\w)")
TAG_STOP = frozenset(
    "ISO ASTM UL EN BS DIN ANSI IEC NFPA ASME ASCE ACI AISC IBC NEC ASHRAE IEEE API AWS CSA NDS TMS OSHA AASHTO "
    "ICC IPC IMC IRC SAE MIL ANSI UNS AWWA ABS SI ID PN NPS DN COVID ISBN REV NO FIG TBL EQ SEC PG CH VOL".split()
)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def extract_refs(text: str) -> list[Ref]:
  """Cross-reference tokens in `text`, non-overlapping, in document order.

  Precedence when matches overlap: detail call-outs, code clauses, bare §
  sections, CSI sections, sheet numbers, grid labels, equipment tags. A token
  shaped like a sheet number (`S-201`: 1-2 letters, 3 digits) is a sheet, so
  equipment tags are everything else of the form `LETTERS-[letter]digits`
  whose prefix is not a standards body.
  """
  taken = bytearray(len(text))
  out: list[Ref] = []

  def claim(kind: str, key: str, m: re.Match, start: int | None = None, end: int | None = None) -> None:
    s, e = (m.start() if start is None else start), (m.end() if end is None else end)
    if any(taken[s:e]):
      return
    taken[s:e] = b"\x01" * (e - s)
    out.append(Ref(kind, key, text[s:e].strip(), s, e))

  for m in DETAIL_RE.finditer(text):
    claim("detail", f"sheet:{m.group(2).upper()}", m)
  for m in CLAUSE_RE.finditer(text):
    code = re.sub(r"\s+", " ", m.group(1).upper())
    code = re.sub(r"^([A-Z]+)(\d)", r"\1 \2", code)  # "ACI318" -> "ACI 318"
    prefix = (m.group(2) or "").lower()
    kind_word = "Table " if prefix.startswith(("table", "tbl")) else "Eq. " if prefix.startswith("eq") else "§"
    claim("clause", f"spec:{code} {kind_word}{m.group(3)}", m)
  for m in SECTION_RE.finditer(text):
    claim("clause", f"spec:§{m.group(1)}", m)
  for m in CSI_RE.finditer(text):
    claim("csi", f"spec:{m.group(1)}", m)
  for m in SHEET_RE.finditer(text):
    claim("sheet", f"sheet:{m.group(1).upper()}", m)
  for m in GRID_RE.finditer(text):
    if m.group(1):
      key = f"{m.group(1).upper()}/{m.group(2)}"
    elif m.group(3):
      key = f"{m.group(4).upper()}/{m.group(3)}"
    else:
      key = m.group(5).upper()
    claim("grid", f"grid:{key}", m)
  for m in TAG_RE.finditer(text):
    if m.group(1).upper() in TAG_STOP or (len(m.group(1)) <= 2 and re.fullmatch(r"\d{3}", m.group(2))):
      continue
    claim("tag", f"tag:{m.group(1).upper()}-{m.group(2).upper()}", m)
  return sorted(out, key=lambda r: r.start)


def bbox_for(unit: Unit, start: int, end: int) -> Bbox | None:
  """Union bbox (page fractions) of the spans overlapping `text[start:end]`, or None."""
  boxes = [b for s, e, b in unit.spans if s < end and e > start]
  if not boxes:
    return None
  x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
  x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
  return (round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4))


def _clip(text: str) -> str:
  return text if len(text) <= MAX_TEXT else text[:MAX_TEXT]


def _first_line(text: str, limit: int = 80) -> str:
  for line in text.splitlines():
    line = line.strip()
    if line:
      return line[:limit]
  return ""


# --- per-type extractors ----------------------------------------------------------------


def extract_pdf(path: str) -> list[Unit]:
  """One `page` unit per PDF page with word bboxes (pymupdf `get_text("words")`)."""
  import pymupdf

  units: list[Unit] = []
  with pymupdf.open(path) as doc:
    for no, page in enumerate(doc, start=1):
      rect = page.rect
      w, h = max(rect.width, 1e-6), max(rect.height, 1e-6)
      words = page.get_text("words")
      lines: list[str] = []
      spans: list[tuple[int, int, Bbox]] = []
      pos = 0
      current: tuple[int, int] | None = None
      sheet_id, sheet_pos = None, (-1.0, -1.0)
      for x0, y0, x1, y1, word, block, line, _ in sorted(words, key=lambda t: (t[5], t[6], t[7])):
        box = ((x0 - rect.x0) / w, (y0 - rect.y0) / h, (x1 - rect.x0) / w, (y1 - rect.y0) / h)
        box = tuple(min(1.0, max(0.0, v)) for v in box)  # type: ignore[assignment]
        if current != (block, line):
          if current is not None:
            pos += 1  # newline
          current = (block, line)
          lines.append("")
        elif lines[-1]:
          pos += 1  # space
        lines[-1] = (lines[-1] + " " + word) if lines[-1] else word
        spans.append((pos, pos + len(word), box))
        pos += len(word)
        if SHEET_RE.fullmatch(word) and (box[1] > 0.78 or box[0] > 0.72) and (box[0], box[1]) > sheet_pos:
          sheet_id, sheet_pos = word, (box[0], box[1])
      text = "\n".join(lines) if words else page.get_text()
      units.append(Unit("page", _first_line(text), _clip(text), page=no, sheet_id=sheet_id, spans=spans))
  return units


def extract_xlsx(path: str) -> list[Unit]:
  """One `sheet` unit (cell text) plus one `table` unit (header row) per worksheet."""
  import openpyxl

  units: list[Unit] = []
  wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
  try:
    for ws in wb.worksheets:
      rows: list[list[str]] = []
      for r in ws.iter_rows(min_row=1, max_row=MAX_ROWS, max_col=MAX_COLS, values_only=True):
        cells = ["" if c is None else str(c).strip() for c in r]
        if any(cells):
          rows.append(cells)
      header = next((r for r in rows if sum(1 for c in r if c) >= 2), rows[0] if rows else [])
      text = "\n".join("\t".join(r).rstrip() for r in rows)
      units.append(Unit("sheet", ws.title, _clip(text), meta={"rows": len(rows)}))
      if header:
        units.append(Unit("table", " | ".join(c for c in header if c)[:120], "\t".join(header),
                          meta={"sheet": ws.title, "rows": len(rows)}))
  finally:
    wb.close()
  return units


def extract_csv(path: str) -> list[Unit]:
  import csv

  with open(path, newline="", encoding="utf-8", errors="replace") as fh:
    rows = [r for _, r in zip(range(MAX_ROWS), csv.reader(fh))]
  if not rows:
    return []
  text = "\n".join("\t".join(r[:MAX_COLS]) for r in rows)
  return [Unit("table", " | ".join(c for c in rows[0][:MAX_COLS] if c)[:120], _clip(text), meta={"rows": len(rows)})]


def extract_dxf(path: str) -> list[Unit]:
  """One `page` unit for model space: every TEXT/MTEXT with a small bbox around its insertion point."""
  from toolkit.engcalc.cad_dxf import dxf_summary

  summary = dxf_summary(path)
  texts = summary.get("texts") or []
  ext = summary.get("extents")
  lines: list[str] = []
  spans: list[tuple[int, int, Bbox]] = []
  pos = 0
  for layer, text, x, y in texts:
    text = " ".join(str(text).split())
    if not text:
      continue
    if ext and ext[2] > ext[0] and ext[3] > ext[1]:
      fx, fy = (x - ext[0]) / (ext[2] - ext[0]), 1.0 - (y - ext[1]) / (ext[3] - ext[1])
      box = (max(0.0, fx - PAD), max(0.0, fy - PAD), min(1.0, fx + PAD * (1 + len(text) / 4)), min(1.0, fy + PAD))
      spans.append((pos, pos + len(text), box))
    lines.append(text)
    pos += len(text) + 1
  title = f"{Path(path).name}: {len(summary.get('layers') or [])} layers, {sum((summary.get('counts') or {}).values())} entities"
  return [Unit("page", title, _clip("\n".join(lines)), spans=spans,
               meta={"layers": list(summary.get("layers") or [])[:50], "insunits": summary.get("insunits")})]


def extract_ifc(path: str) -> list[Unit]:
  """One `storey` unit per IfcBuildingStorey plus a summary `text` unit."""
  from toolkit.engcalc.cad_ifc import ifc_summary

  s = ifc_summary(path)
  units = [Unit("storey", str(name), f"{name} elevation {elev}", meta={"elevation": elev})
           for name, elev in s.get("storeys") or []]
  counts = ", ".join(f"{k} x{v}" for k, v in (s.get("counts") or {}).items())
  units.append(Unit("text", f"{s.get('project') or Path(path).name} ({s.get('schema')}, {s.get('length_unit')})",
                    f"{s.get('n_elements', 0)} elements: {counts}", meta={"schema": s.get("schema")}))
  return units


def extract_docx(path: str) -> list[Unit]:
  """Heading paragraphs become `section` units; the body is one `text` unit."""
  import docx

  d = docx.Document(path)
  units: list[Unit] = []
  body: list[str] = []
  current: Unit | None = None
  for p in d.paragraphs:
    txt = p.text.strip()
    if not txt:
      continue
    style = (p.style.name if p.style is not None else "") or ""
    if style.lower().startswith(("heading", "title")):
      current = Unit("section", txt[:120], txt)
      units.append(current)
    elif current is not None and len(current.text) < MAX_TEXT:
      current.text += "\n" + txt
    body.append(txt)
  for t in d.tables:
    for row in t.rows:
      body.append("\t".join(c.text.strip() for c in row.cells))
  units.append(Unit("text", _first_line("\n".join(body)), _clip("\n".join(body))))
  return units


def extract_markdown(path: str) -> list[Unit]:
  """`#` headings become `section` units (with their body); the whole file is one `text` unit."""
  text = Path(path).read_text(encoding="utf-8", errors="replace")
  units: list[Unit] = []
  current: Unit | None = None
  for line in text.splitlines():
    m = HEADING_RE.match(line)
    if m:
      current = Unit("section", m.group(2).strip()[:120], m.group(2).strip(), meta={"level": len(m.group(1))})
      units.append(current)
    elif current is not None and line.strip() and len(current.text) < MAX_TEXT:
      current.text += "\n" + line.strip()
  units.append(Unit("text", _first_line(text), _clip(text)))
  return units


EXTRACTORS: dict[str, Callable[[str], list[Unit]]] = {
    ".pdf": extract_pdf, ".xlsx": extract_xlsx, ".xlsm": extract_xlsx, ".csv": extract_csv,
    ".dxf": extract_dxf, ".ifc": extract_ifc, ".docx": extract_docx,
    ".md": extract_markdown, ".txt": extract_markdown, ".rst": extract_markdown,
}


def extract(path: str) -> list[Unit]:
  """Units for `path` by extension; `[]` for unsupported types."""
  fn = EXTRACTORS.get(Path(path).suffix.lower())
  return fn(path) if fn else []
