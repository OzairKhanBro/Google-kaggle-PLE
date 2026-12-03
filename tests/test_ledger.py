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
  rows = {r["id"]: r for r in json.loads(path.read_text())["rows"]}
  assert rows["R1"]["status"] == "met" and rows["R1"]["hard"] is True
  assert rows["R2"]["status"] == "open"
  reloaded = Ledger(str(path))
  assert [r["id"] for r in reloaded.rows] == ["R1", "R2"]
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
  by_id = {r["id"]: r for r in led.rows}
  assert by_id["H1"]["status"] == "violated"
  assert by_id["H2"]["status"] == "met"
  assert by_id["M1"]["status"] == "met"
  assert by_id["H3"]["status"] == "met" and "inconclusive" in by_id["H3"]["evidence"]
  assert any("H1" in f and "violated" in f for f in flips)
  assert any("H2" in f and "met" in f for f in flips)
  assert not any("M1" in f for f in flips)
