"""compare.py: synthetic run dirs in the cost.py results.json format."""

import json

import pytest

from tools import compare

MODEL = "google-cloud/gemini-4-neon"  # $3 in, $15 out per 1M


def _run(tmp_path, name, scores, judge=None, unmeasured=(), tokens_in=100_000):
  run = tmp_path / name
  run.mkdir()
  rows = [{"id": t, "score": s, "measured": True, "status": "done", "seconds": 1, "trial": 1,
           "tokens": {"input": tokens_in, "cache": 0, "output": 0}} for t, s in scores.items()]
  rows += [{"id": t, "score": 0, "measured": False, "status": "error", "seconds": 1, "trial": 1,
            "tokens": {"input": 0, "cache": 0, "output": 0}} for t in unmeasured]
  data = {"judge_model": judge, "results": rows} if judge else rows
  (run / "results.json").write_text(json.dumps(data))
  return run


def _pair(tmp_path, **kw):
  a = _run(tmp_path, "a", {"t1": 0.2, "t2": 0.4, "t3": 0.6, "only-a": 1.0}, judge="j1", **kw)
  b = _run(tmp_path, "b", {"t1": 0.3, "t2": 0.5, "t3": 0.7, "only-b": 1.0}, judge="j1",
           tokens_in=200_000)
  return a, b


def test_known_delta_and_disjoint(tmp_path):
  a, b = _pair(tmp_path)
  text = compare.compare(a, b, MODEL)
  assert "n_common: 3" in text
  assert "only in A: 1 ['only-a']" in text and "only in B: 1 ['only-b']" in text
  assert "+0.1000" in text and "[+0.1000, +0.1000]" in text
  assert "mean delta cost USD (B-A): +0.3000" in text
  assert "| t1 | 0.200 | 0.300 | +0.100 |" in text


def test_unmeasured_counted_not_dropped(tmp_path):
  a = _run(tmp_path, "a", {"t1": 0.2}, judge="j", unmeasured=["t2"])
  b = _run(tmp_path, "b", {"t1": 0.4, "t2": 0.8}, judge="j")
  text = compare.compare(a, b)
  assert "A=1 ['t2']" in text and "B=0 []" in text
  assert "measured in both: 1" in text and "+0.2000 (95% CI" in text
  assert "lower-bound mean delta (unmeasured counted as 0, all common tasks): +0.5000" in text
  assert "| t2 | unmeasured | 0.800 | n/a |" in text


def test_judge_mismatch_refuses(tmp_path, capsys):
  a = _run(tmp_path, "a", {"t1": 0.2}, judge="j1")
  b = _run(tmp_path, "b", {"t1": 0.4}, judge="j2")
  with pytest.raises(compare.JudgeMismatch):
    compare.compare(a, b)
  assert compare.main([str(a), str(b)]) == 2
  assert "judge differs" in capsys.readouterr().err


def test_different_agent_models_same_judge_compare(tmp_path):
  a = _run(tmp_path, "stamp-full-gemini-4-neon-20261204-101221", {"t1": 0.2})
  b = _run(tmp_path, "stamp-full-gemini-4-hydrogen-20261204-111221", {"t1": 0.4})
  for d in (a, b):
    (d / "run_meta.json").write_text('{"judge_model": "j"}')
  assert "t1" in compare.compare(a, b)


def test_run_meta_judge_mismatch(tmp_path):
  a = _run(tmp_path, "a", {"t1": 0.2})
  b = _run(tmp_path, "b", {"t1": 0.4})
  (a / "run_meta.json").write_text('{"judge_model": "j1"}')
  (b / "run_meta.json").write_text('{"judge_model": "j2"}')
  with pytest.raises(compare.JudgeMismatch):
    compare.compare(a, b)


def test_bootstrap_contains_delta_and_is_deterministic():
  deltas = [0.05, 0.1, 0.15, 0.1, 0.1, 0.08, 0.12]
  lo, hi = compare.bootstrap_ci(deltas, 2000, seed=3)
  assert lo <= 0.1 <= hi
  assert (lo, hi) == compare.bootstrap_ci(deltas, 2000, seed=3)
