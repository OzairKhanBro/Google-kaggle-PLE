"""Tests for tools/classify.py on synthetic run directories."""

import csv
import json

from tools import classify


def make_job(run, task, idx, score=None, grade_extra=None, stdout="", result=None, log=""):
  job = run / "attempt1" / "jobs" / "dev" / f"{task}__{idx:03d}"
  (job / "agent").mkdir(parents=True)
  (job / "verifier").mkdir()
  (job / "result.json").write_text(json.dumps(result or {"status": "done"}))
  if score is not None:
    (job / "verifier" / "grade.json").write_text(json.dumps({"score": score, **(grade_extra or {})}))
  (job / "verifier" / "test-stdout.txt").write_text(stdout)
  (job / "agent" / "serve.log").write_text(log)
  return job


def labels(run, **kw):
  rows = classify.classify_run(run, overrides=kw.get("overrides", {}), dev_set=kw.get("dev_set", {}))
  return {(r["task"], r["trial"]): r["label"] for r in rows}


def test_four_synthetic_cases(tmp_path):
  make_job(tmp_path, "a-task", 1, score=1.0)
  make_job(tmp_path, "b-task", 2, score=0.0, stdout="FAIL: hard constraint violated: slab depth")
  make_job(tmp_path, "c-task", 3, score=0.1, log="t=100 done elapsed=600 budget=21600")
  make_job(tmp_path, "d-task", 4, score=0.3, grade_extra={"grading": "rubric"})
  got = labels(tmp_path)
  assert got == {("a-task", 0): "ok", ("b-task", 0): "hard_constraint",
                 ("c-task", 0): "early_stop", ("d-task", 0): "judge_low"}


def test_timeout_crash_missing_zero(tmp_path):
  make_job(tmp_path, "t", 1, score=0.0, result={"status": "AgentTimeoutError"})
  make_job(tmp_path, "c", 2, result={"status": "error", "exception_info": "boom"})
  make_job(tmp_path, "m", 3, score=0.0, stdout="solution.py: no such file")
  make_job(tmp_path, "z", 4, score=0.0)
  got = labels(tmp_path)
  assert got == {("t", 0): "timeout", ("c", 0): "crash", ("m", 0): "no_deliverable", ("z", 0): "no_deliverable"}


def test_override_wins_and_trials_indexed(tmp_path):
  make_job(tmp_path, "x", 1, score=0.0, stdout="unit mismatch")
  make_job(tmp_path, "x", 2, score=0.0, stdout="unit mismatch")
  got = labels(tmp_path, overrides={("x", "1"): ("wrong_clause", "manual")})
  assert got == {("x", 0): "unit_error", ("x", 1): "wrong_clause"}


def test_override_csv_and_write(tmp_path):
  p = tmp_path / "labels.csv"
  p.write_text("task,trial,label,note\nx,0,wrong_path,why\n")
  assert classify.load_overrides(p) == {("x", "0"): ("wrong_path", "why")}
  out = tmp_path / "runs" / "failures.csv"
  classify.write_failures([{"run": "r", "task": "x", "trial": 0, "score": 0.0, "label": "ok",
                            "source": "s", "reason": ""}], out)
  assert list(csv.DictReader(out.open()))[0]["label"] == "ok"
