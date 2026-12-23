"""Document graph: nodes and cross-reference edges over a mirror, find() with bboxes, index cap, time-box."""

from __future__ import annotations

import json
import os
import time

import ezdxf
import openpyxl
import pymupdf
import pytest

from stamp import docgraph
from stamp.docgraph import DocGraph, Hit
from toolkit.engcalc import docgraph_extract as dx

WORKDIR = "/filesystem/x__blind"


def _pdf(path) -> None:
  doc = pymupdf.open()
  p1 = doc.new_page(width=612, height=792)
  p1.insert_text((72, 100), "GENERAL NOTES", fontsize=14)
  p1.insert_text((72, 140), "For the foundation plan see S-201 and detail 3/S-501.", fontsize=10)
  p1.insert_text((72, 160), "Seismic design per ASCE 7-22 §12.8-2; concrete per ACI 318 22.5.", fontsize=10)
  p2 = doc.new_page(width=612, height=792)
  p2.insert_text((72, 100), "FOUNDATION PLAN", fontsize=14)
  p2.insert_text((72, 140), "Pile cap at grid B/3 supports column C3.", fontsize=10)
  p2.insert_text((520, 760), "S-201", fontsize=12)  # title-block sheet id (bottom right)
  p3 = doc.new_page(width=612, height=792)
  p3.insert_text((72, 100), "MECHANICAL NOTES", fontsize=14)
  p3.insert_text((72, 140), "AHU-1 serves Level 2; feeders per NEC 310.16; see M-101.", fontsize=10)
  doc.save(str(path))
  doc.close()


def _xlsx(path) -> None:
  wb = openpyxl.Workbook()
  ws = wb.active
  ws.title = "Equipment Schedule"
  ws.append(["Tag", "Service", "CFM"])
  ws.append(["AHU-1", "Level 2 office", 12000])
  ws.append(["P-3", "CHW pump", 450])
  wb.save(str(path))


def _dxf(path) -> None:
  doc = ezdxf.new()
  msp = doc.modelspace()
  msp.add_line((0, 0), (1000, 500))
  msp.add_text("SEE DETAIL 3/A-501", dxfattribs={"insert": (100, 50)})
  msp.add_text("CT-2", dxfattribs={"insert": (900, 450)})
  doc.saveas(str(path))


@pytest.fixture
def mirror(tmp_path):
  root = tmp_path / "ws"
  (root / "input").mkdir(parents=True)
  _pdf(root / "input" / "plans.pdf")
  _xlsx(root / "input" / "schedule.xlsx")
  _dxf(root / "input" / "site.dxf")
  (root / "input" / "spec.md").write_text(
      "# Project Spec\n\n## 03 30 00 Cast-in-Place Concrete\nConcrete per ACI 318 22.5.\n\n## Mechanical\nAHU-1 is 12000 CFM.\n"
  )
  (root / "README.txt").write_text("Read the plans.\n")
  return root


def _build(root, **kw) -> DocGraph:
  return docgraph.build(str(root), workdir=WORKDIR, **kw)


# --- extraction ----------------------------------------------------------------------


def test_extract_refs_classifies_tokens():
  refs = dx.extract_refs("see S-201, detail 3/A-501, ASCE 7-22 §12.8-2, NEC 310.16, ACI 318 22.5, "
                         "grid B/3, AHU-1, P-3, CT-2, XFMR-T1, 03 30 00, ISO-9001")
  keys = {r.key for r in refs}
  assert "sheet:S-201" in keys and "sheet:A-501" in keys
  assert "spec:ASCE 7 §12.8-2" in keys and "spec:NEC §310.16" in keys and "spec:ACI 318 §22.5" in keys
  assert "grid:B/3" in keys
  assert {"tag:AHU-1", "tag:P-3", "tag:CT-2", "tag:XFMR-T1"} <= keys
  assert "spec:03 30 00" in keys
  assert "tag:ISO-9001" not in keys  # standards bodies are not equipment
  detail = next(r for r in refs if r.label.lower().startswith("detail"))
  assert detail.key == "sheet:A-501" and detail.kind == "detail"


def test_pdf_units_carry_word_bboxes(mirror):
  units = dx.extract(str(mirror / "input" / "plans.pdf"))
  assert [u.page for u in units] == [1, 2, 3]
  assert units[0].title == "GENERAL NOTES"
  assert units[1].sheet_id == "S-201"
  x0, y0, x1, y1 = dx.bbox_for(units[0], *_span(units[0].text, "S-201"))
  assert 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1
  assert y0 < 0.25  # line at y=140 of 792


def _span(text: str, token: str) -> tuple[int, int]:
  i = text.index(token)
  return i, i + len(token)


# --- graph -----------------------------------------------------------------------


def test_sheet_refs_become_edges(mirror):
  g = _build(mirror)
  kinds = {n.kind for n in g.nodes.values()}
  assert {"file", "page", "sheet", "table", "callout", "spec-section"} <= kinds
  sheet = g.nodes["sheet:S-201"]
  assert sheet.file == "input/plans.pdf" and sheet.page == 2  # resolved from the title block
  callouts = [g.nodes[e.src] for e in g.edges if e.dst == "sheet:S-201" and e.kind == "sheet"]
  assert any(c.page == 1 and c.file == "input/plans.pdf" and c.bbox for c in callouts)
  assert any(e.dst == "sheet:A-501" and g.nodes[e.src].file == "input/site.dxf" for e in g.edges)
  assert any(e.dst == "sheet:S-501" and e.kind == "detail" for e in g.edges)


def test_spec_sections_indexed(mirror):
  g = _build(mirror)
  assert "spec:ASCE 7 §12.8-2" in g.nodes and "spec:NEC §310.16" in g.nodes
  aci = g.nodes["spec:ACI 318 §22.5"]
  sources = {g.nodes[e.src].file for e in g.edges if e.dst == aci.id}
  assert {"input/plans.pdf", "input/spec.md"} <= sources
  csi = g.nodes["spec:03 30 00"]
  assert csi.file == "input/spec.md" and "Cast-in-Place" in csi.title


def test_equipment_tags_link_schedule_to_drawing(mirror):
  g = _build(mirror)
  srcs = {g.nodes[e.src].file for e in g.edges if e.dst == "tag:AHU-1"}
  assert {"input/plans.pdf", "input/schedule.xlsx", "input/spec.md"} <= srcs
  assert "grid:B/3" in g.nodes
  table = next(n for n in g.nodes.values() if n.kind == "table" and n.file == "input/schedule.xlsx")
  assert "Tag" in table.title and "CFM" in table.title


def test_find_returns_bbox_for_zoom(mirror):
  g = _build(mirror)
  hits = g.find("see S-201 foundation plan")
  assert hits and isinstance(hits[0], Hit)
  top = hits[0]
  assert top.file == f"{WORKDIR}/input/plans.pdf" and top.page == 1
  assert top.bbox and all(0 <= v <= 1 for v in top.bbox) and "S-201" in top.snippet
  assert hits == sorted(hits, key=lambda h: -h.score)
  tag_hits = g.find("AHU-1")
  assert {h.file for h in tag_hits} >= {f"{WORKDIR}/input/plans.pdf", f"{WORKDIR}/input/schedule.xlsx"}
  assert g.find("zzz nothing here") == []
  text = docgraph.format_hits(hits[:3])
  assert "view_image(" in text and "zoom_box=[" in text and f"{WORKDIR}/input/plans.pdf" in text


def test_find_hits_carry_node_ids(mirror):
  g = _build(mirror)
  hit = g.find("NEC 310.16")[0]
  assert hit.node_id in g.nodes
  assert f"id={hit.node_id!r}" in docgraph.format_hits([hit])


# --- neighbors (multi-hop) and cite (ledger traceability) ---------------------------


def test_resolve_accepts_ids_refs_and_words(mirror):
  g = _build(mirror)
  assert g.resolve("sheet:S-201") == "sheet:S-201"
  assert g.resolve("S-201") == "sheet:S-201"
  assert g.resolve("nec 310.16") == "spec:NEC §310.16"
  assert g.resolve("AHU-1") == "tag:AHU-1"
  assert g.resolve("foundation plan") in g.nodes
  assert g.resolve("") is None and g.resolve("zzz nothing here") is None


def test_neighbors_in_lists_what_cites_a_clause(mirror):
  g = _build(mirror)
  steps = g.neighbors("spec:ACI 318 §22.5", direction="in")
  assert steps and all(s.hop == 1 and not s.out and s.kind == "clause" for s in steps)
  assert {s.node.file for s in steps} >= {"input/plans.pdf", "input/spec.md"}
  callout = next(s.node for s in steps if s.node.kind == "callout")
  assert callout.bbox and callout.page == 1


def test_neighbors_hop_from_sheet_to_its_page_and_refs(mirror):
  g = _build(mirror)
  one = g.neighbors("sheet:S-201", depth=1, direction="out")
  page = next(s.node for s in one if s.kind == "located-at")
  assert page.file == "input/plans.pdf" and page.page == 2
  two = g.neighbors("sheet:S-201", depth=2, direction="out")
  assert any(s.hop == 2 and s.node.id == "grid:B/3" for s in two)  # grid B/3 is on the S-201 page


def test_neighbors_filters_kinds_depth_and_limit(mirror):
  g = _build(mirror)
  steps = g.neighbors("tag:AHU-1", depth=9, kinds={"callout"})
  assert steps and all(s.node.kind == "callout" for s in steps)
  assert max(s.hop for s in g.neighbors("tag:AHU-1", depth=9)) <= docgraph.MAX_DEPTH
  assert len(g.neighbors("tag:AHU-1", depth=3, limit=2)) == 2
  assert g.neighbors("no-such-node") == []
  ids = [s.node.id for s in g.neighbors("tag:AHU-1", depth=3)]
  assert len(ids) == len(set(ids)) and "tag:AHU-1" not in ids


def test_neighbors_survive_reload(mirror, tmp_path):
  g = _build(mirror, out_dir=str(tmp_path / "out"))
  g2 = DocGraph.load(str(tmp_path / "out" / "docgraph.json"))
  key = lambda steps: sorted((s.hop, s.node.id, s.kind, s.out) for s in steps)
  assert key(g2.neighbors("sheet:S-201", depth=2)) == key(g.neighbors("sheet:S-201", depth=2))


def test_cite_gives_ledger_source(mirror):
  g = _build(mirror)
  assert g.cite("spec:03 30 00") == {"file": f"{WORKDIR}/input/spec.md", "page": "", "clause": "03 30 00"}
  callout = next(s.node for s in g.neighbors("spec:NEC §310.16", direction="in") if s.node.kind == "callout")
  src = g.cite(callout.id)
  assert src == {"file": f"{WORKDIR}/input/plans.pdf", "page": "3", "clause": "NEC §310.16"}
  assert g.cite("nope") == {"file": "", "page": "", "clause": ""}
  text = docgraph.format_neighbors(g, "spec:NEC §310.16", g.neighbors("spec:NEC §310.16", direction="in"))
  assert "ledger source:" in text and "<-clause-" in text and "view_image(" in text


def test_index_md_under_4000_chars(mirror):
  for i in range(300):
    (mirror / "input" / f"note{i:03d}.md").write_text(f"# Note {i}\nsee S-{i:03d} and AHU-{i}\n")
  g = _build(mirror)
  md = g.index_markdown(max_chars=4000)
  assert len(md) <= 4000
  assert "doc_find" in md and "S-201" in md and "plans.pdf" in md
  assert len(g.index_markdown(max_chars=800)) <= 800


def test_build_persists_and_reloads(mirror, tmp_path):
  g = _build(mirror, out_dir=str(tmp_path / "out"))
  path = tmp_path / "out" / "docgraph.json"
  assert path.is_file()
  data = json.loads(path.read_text())
  assert data["workdir"] == WORKDIR and len(data["nodes"]) == len(g.nodes)
  g2 = DocGraph.load(str(path))
  assert [h.file for h in g2.find("AHU-1")] == [h.file for h in g.find("AHU-1")]


def test_build_respects_time_budget(mirror, monkeypatch):
  slow = {"n": 0}

  def slow_extract(path):
    slow["n"] += 1
    time.sleep(0.15)
    return []

  monkeypatch.setitem(dx.EXTRACTORS, ".md", slow_extract)
  for i in range(10):
    (mirror / "input" / f"n{i}.md").write_text("x")
  g = _build(mirror, timeout_sec=0.2)
  assert g.partial is True and slow["n"] < 10
  assert any(n.kind == "file" for n in g.nodes.values())


def test_build_skips_large_files(mirror, monkeypatch):
  monkeypatch.setattr(docgraph, "MAX_FILE_BYTES", 10)
  g = _build(mirror)
  files = {n.file for n in g.nodes.values() if n.kind == "file"}
  assert "input/plans.pdf" not in files and "README.txt" not in files  # README is 15 bytes
  assert g.skipped and any("plans.pdf" in s for s in g.skipped)


def test_build_tolerates_broken_files(mirror):
  (mirror / "input" / "broken.pdf").write_bytes(b"not a pdf")
  (mirror / "input" / "broken.xlsx").write_bytes(b"nope")
  g = _build(mirror)
  assert "file:input/broken.pdf" in g.nodes  # file node still listed
  assert any("broken" in e for e in g.errors)
