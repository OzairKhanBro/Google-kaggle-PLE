"""Constraint ledger: rows, persistence, summary, recompute via hpython."""

from __future__ import annotations

import json
import time

from stamp.config import Config
from stamp.ledger import Ledger
from stamp.tools import Toolbox
from tests.fakes import FakeSession


def test_add_update_list_and_persist(tmp_path):
  path = tmp_path / "ledger.json"
  led = Ledger(str(path))
  out = led.apply("add", id="R1", text="Footing bearing <= 3000 psf", source="geotech.pdf p.4", hard=True)
  assert "R1" in out
  led.apply("add", id="R2", text="Memo <= 2 pages", hard=False)
  assert led.apply("update", id="R1", status="met", evidence="q = 2850 psf (calc.py)").startswith("R1")
  assert "error" in led.apply("update", id="ZZ", status="met")
  assert "error" in led.apply("update", id="R2", status="bogus")
  rows = {r["id"]: r for r in json.loads(path.read_text())}  # persisted as a list of Requirement dicts
  assert rows["R1"]["status"] == "met" and rows["R1"]["hard"] is True
  assert rows["R1"]["requirement"] == "Footing bearing <= 3000 psf"
  assert rows["R2"]["status"] == "open"
  reloaded = Ledger(str(path))
  assert [r.id for r in reloaded.rows] == ["R1", "R2"]
  listing = led.apply("list")
  assert "R1" in listing and "R2" in listing


def test_counts_and_summary(tmp_path):
  led = Ledger(str(tmp_path / "l.json"))
  led.apply("add", id="A", text="a", hard=True, status="met")
  led.apply("add", id="B", text="b", hard=True, status="violated", evidence="x > limit")
  led.apply("add", id="C", text="c", hard=False)
  assert led.counts() == {"met": 1, "violated": 1, "open": 1, "n/a": 0}
  md = led.summary_md()
  assert "met 1" in md and "violated 1" in md and "open 1" in md
  assert "B" in md and "x > limit" in md
  assert led.violated_hard() == ["B"]


async def test_ledger_recompute_flips_status(tmp_path):
  cfg = Config()
  cfg.out_dir, cfg.ws_root = str(tmp_path / "out"), str(tmp_path / "ws")
  tb = Toolbox(FakeSession(), cfg)
  led = Ledger(str(tmp_path / "l.json"))
  led.apply("add", id="H1", text="x <= 3", hard=True, check="python", status="met",
            check_code="x = 5\nprint('RESULT: met' if x <= 3 else 'RESULT: violated')")
  led.apply("add", id="H2", text="y >= 1", hard=True, check="python", status="open",
            check_code="print('RESULT: met')")
  led.apply("add", id="M1", text="manual", check="manual", status="met")
  led.apply("add", id="H3", text="broken check", check="python", status="met", check_code="raise ValueError('boom')")
  flips = await led.recompute(tb, deadline=time.monotonic() + 60)
  by_id = {r.id: r for r in led.rows}
  assert by_id["H1"].status == "violated"
  assert by_id["H2"].status == "met"
  assert by_id["M1"].status == "met"
  assert by_id["H3"].status == "open" and "inconclusive" in by_id["H3"].evidence
  assert by_id["H1"].check["last_run"] and by_id["M1"].check["last_run"] is None
  assert any("H1" in f and "violated" in f for f in flips)
  assert any("H2" in f and "met" in f for f in flips)
  assert not any("M1" in f for f in flips)


def test_ledger_rows_are_register_requirements(tmp_path):
  """Ledger rows are `toolkit.engcalc.register.Requirement`; every column survives the xlsx export."""
  import openpyxl

  from toolkit.engcalc.register import HEADERS, Requirement

  led = Ledger(str(tmp_path / "l.json"))
  led.apply("add", id="H1", requirement="Footing bearing <= 3000 psf", kind="numeric", hard=True,
            source={"file": "geotech.pdf", "page": 4, "clause": "4.2"}, required="3000", provided="2850",
            unit="psf", check="python", check_code="print('RESULT: met')", status="met",
            evidence="q = 2850 psf", deliverable="/app/output/calc.xlsx")
  led.apply("add", id="S1", text="Memo <= 2 pages", hard=False, source="brief.md")  # legacy `text` alias
  assert all(isinstance(r, Requirement) for r in led.rows)
  r = led.get("H1")
  assert r.kind == "numeric" and r.unit == "psf" and r.deliverable == "/app/output/calc.xlsx"
  assert r.source == {"file": "geotech.pdf", "page": "4", "clause": "4.2"}
  assert r.check == {"mode": "python", "code": "print('RESULT: met')", "last_run": None}
  assert led.get("S1").requirement == "Memo <= 2 pages" and led.get("S1").check["mode"] == "manual"
  out = led.to_register_xlsx(tmp_path / "register.xlsx")
  ws = openpyxl.load_workbook(out).active
  assert [c.value for c in ws[1]] == HEADERS
  assert [c.value for c in ws[2]] == ["H1", "Footing bearing <= 3000 psf", "geotech.pdf p.4 §4.2", "3000", "2850",
                                      "met", "q = 2850 psf"]
  assert ws["C3"].value == "brief.md"
  # persisted JSON is the canonical dict list and reloads identically
  data = json.loads((tmp_path / "l.json").read_text())
  assert isinstance(data, list) and [Requirement.from_dict(d) for d in data] == led.rows
  assert "geotech.pdf p.4 §4.2" in led.summary_md()


def test_open_hard(tmp_path):
  led = Ledger(str(tmp_path / "l.json"))
  led.apply("add", id="A", text="a", hard=True, status="open")
  led.apply("add", id="B", text="b", hard=True, status="violated")
  led.apply("add", id="C", text="c", hard=True, status="met")
  led.apply("add", id="D", text="d", hard=False, status="open")
  led.apply("add", id="E", text="e", hard=True, status="n/a")
  assert [r.id for r in led.open_hard()] == ["A", "B"]


def test_locked_hard_row_cannot_be_weakened(tmp_path):
  led = Ledger(str(tmp_path / "l.json"))
  led.apply("add", id="H1", text="VD <= 3%", hard=True, required="3", check_code="print('RESULT: violated')")
  led.apply("add", id="S1", text="soft", hard=False)
  led.lock()
  for change in ({"hard": False}, {"required": "10"}, {"requirement": "VD ok"}, {"status": "n/a"}):
    assert led.apply("update", id="H1", **change).startswith("error:"), change
  assert led.apply("add", id="H1", text="VD ok", hard=False).startswith("error:"), "re-adding is an update"
  assert led.apply("update", id="H1", status="met").startswith("error:"), "met needs evidence"
  assert (led.get("H1").hard, led.get("H1").required, led.get("H1").status) == (True, "3", "open")
  assert led.amendments == {}
  assert led.apply("update", id="S1", requirement="other").startswith("S1"), "soft rows stay editable"
  # a cited correction is allowed and recorded, and so is a replaced check
  assert led.apply("update", id="H1", required="5", reason="E-601 note 4 allows 5%").startswith("H1")
  led.apply("update", id="H1", check_code="print('RESULT: met')")
  assert "E-601 note 4" in led.amendments["H1"][0] and "check code was replaced" in led.amendments["H1"][1]
