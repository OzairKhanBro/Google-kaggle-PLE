"""Cost roll-up: fixture run dir with two tasks, hand-computed against the frozen price table."""

import csv
import json

import pytest

from tools import cost

MODEL = "google-cloud/gemini-4-neon"  # $3 in, $15 out, $0.15 cached per 1M


def _fixture(tmp_path):
  run = tmp_path / "stamp-full-gemini-4-neon-x"
  rows = [
      # 1,000,000 in (200,000 cached), 50,000 out: 2.40 + 0.03 + 0.75 = 3.18
      {"id": "t-a", "score": 0.5, "measured": True, "status": "done", "kind": "grade", "seconds": 600,
       "trial": 1, "tokens": {"input": 1_000_000, "cache": 200_000, "output": 50_000}},
      # no self-reported tokens: trajectory has 100,000 in (0 cached), 10,000 out: 0.30 + 0.15 = 0.45
      {"id": "t-b", "score": 0.0, "measured": False, "status": "error", "kind": "image", "seconds": 60,
       "trial": 1, "tokens": {"input": 0, "cache": 0, "output": 0}},
  ]
  run.mkdir()
  (run / "results.json").write_text(json.dumps(rows))
  agent = run / "attempt1" / "jobs" / "dev" / "t-b__abc" / "agent"
  agent.mkdir(parents=True)
  (agent / "trajectory.json").write_text(json.dumps({"steps": [
      {"source": "agent", "metrics": {"prompt_tokens": 60_000, "completion_tokens": 4_000}},
      {"source": "agent", "metrics": {"prompt_tokens": 40_000, "completion_tokens": 6_000}}]}))
  return run


def test_cost_rollup_matches_pricing(tmp_path):
  rows = cost.rollup(_fixture(tmp_path), "full", MODEL)
  a, b = rows
  assert (a["in"], a["cached"], a["out"]) == (1_000_000, 200_000, 50_000)
  assert a["usd"] == pytest.approx(3.18)
  assert (b["in"], b["out"]) == (100_000, 10_000)
  assert b["usd"] == pytest.approx(0.45)


def test_failure_classes():
  c = cost.classify
  assert c({"measured": False, "status": "error", "score": 0}) == "unmeasured"
  assert c({"measured": True, "status": "AgentTimeoutError", "score": 0.4}) == "timeout"
  assert c({"measured": True, "status": "NonZeroAgentExitCodeError", "score": 0}) == "crash"
  assert c({"measured": True, "status": "done", "score": 0}) == "zero_score"
  assert c({"measured": True, "status": "done", "score": 0.5}) == "partial"
  assert c({"measured": True, "status": "done", "score": 1}) == "ok"


def test_ledger_append_and_summary(tmp_path):
  rows = cost.rollup(_fixture(tmp_path), "full", MODEL)
  ledger = tmp_path / "runs" / "ledger.csv"
  cost.append_csv(rows, ledger)
  cost.append_csv(rows, ledger)
  got = list(csv.DictReader(ledger.open()))
  assert len(got) == 4 and list(got[0]) == cost.FIELDS
  assert got[0]["failure_class"] == "partial" and got[1]["failure_class"] == "unmeasured"
  text = cost.summary(rows)
  # score is the mean over measured tasks only (D1: an unmeasured task is not a 0); usd covers all rows
  assert "0.500" in text and "1.815" in text
  assert text.splitlines()[1].split()[2:4] == ["1", "1"]  # n measured, unmeasured
