"""Tests for tools/figures.py using small fixture CSVs."""

import xml.etree.ElementTree as ET

from tools import figures

LEDGER = """run,config,model,task,trial,score,in,cached,out,usd,seconds,status,failure_class
r1,E1,neon,t1,0,0.30,1,0,1,2.0,10,done,ok
r1,E1,neon,t2,0,0.40,1,0,1,2.0,10,done,ok
r1,E1,neon,t1,1,0.36,1,0,1,2.2,10,done,ok
r2,E2,neon,t1,0,0.55,1,0,1,6.0,10,done,ok
r3,E3,neon,t1,0,0.62,1,0,1,12.0,10,done,ok
r4,E4,neon,t1,0,0.63,1,0,1,30.0,10,done,ok
r5,E1,hydrogen,t1,0,0.20,1,0,1,3.0,10,done,ok
r6,E1,hydrogen,t1,0,0,0,0,0,0,0,evaluator error,unmeasured
"""
FAILURES = """run,task,trial,score,label,source,reason
r,t1,0,0.0,no_deliverable,fallback,
r,t1,1,0.0,timeout,result.json,
r,t2,0,0.1,crash,result.json,
r,t2,1,0.2,unit_error,grader,
r,t3,0,0.3,judge_low,fallback,
r,t3,1,1.0,ok,score,
"""
DEV = """tasks:
- id: t1
  domain: Civil engineering
  grading: checks
- id: t2
  domain: Structural engineering
  grading: rubric
- id: t3
  domain: Civil engineering
  grading: rubric
"""


def test_plateau_logic():
  pts = figures.pareto_points
  front = [{"config": c, "usd": u, "score": s} for c, u, s in
           [("a", 2, .3), ("b", 6, .55), ("c", 12, .62), ("d", 30, .63)]]
  # gains/$: 0.0625, 0.0117, 0.00056 -> first step below 0.01 is c->d
  assert figures.plateau(front, 0.01)["config"] == "c"
  assert pts


def test_pareto_figure(tmp_path):
  led = tmp_path / "ledger.csv"
  led.write_text(LEDGER)
  paths = figures.fig_pareto(led, tmp_path / "out")
  assert {p.name for p in paths} == {"fig2_score_vs_cost.png", "fig2_score_vs_cost.svg"}
  assert all(p.stat().st_size > 1000 for p in paths)
  front = figures.pareto_frontier(figures.pareto_points(led))
  assert [p["config"] for p in front] == ["E1", "E2", "E3", "E4"]
  local = next(p for p in figures.pareto_points(led) if p["model"] == "hydrogen")
  assert local["score"] == 0.20 and local["n"] == 1


def test_failures_figure(tmp_path):
  (tmp_path / "f.csv").write_text(FAILURES)
  (tmp_path / "dev.yaml").write_text(DEV)
  domains, counts = figures.failure_counts(tmp_path / "f.csv", figures.load_dev_set(tmp_path / "dev.yaml"))
  assert domains == ["Civil engineering", "Structural engineering"]
  assert counts["timeout / crash"]["Civil engineering"] == 1 and counts["timeout / crash"]["Structural engineering"] == 1
  paths = figures.fig_failures(tmp_path / "f.csv", tmp_path / "dev.yaml", tmp_path / "out")
  assert all(p.exists() and p.stat().st_size > 1000 for p in paths)


def test_arch_svg_is_valid(tmp_path):
  (p,) = figures.fig_arch(tmp_path)
  root = ET.parse(p).getroot()
  text = "".join(root.itertext())
  for phase in ("Recon", "Plan", "Skeleton", "Build", "Verify", "Fix", "Finalize"):
    assert phase in text
  assert "http" not in p.read_text().replace("http://www.w3.org/2000/svg", "")
