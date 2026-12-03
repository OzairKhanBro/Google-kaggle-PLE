"""Failure classifier for PLE eval runs: labels every task run and writes runs/failures.csv.

Usage: python tools/classify.py RUN_DIR [RUN_DIR ...] [--out runs/failures.csv]
Dev-side only; never imported by the harness at serve time.

Run layout read (per docs/research/01-ple-kit-analysis.md section 6):
  RUN_DIR/attempt*/jobs/*/<task>__<id>/{result.json, agent/serve.log,
                                        verifier/{grade.json, test-stdout.txt}}
Trial = position of the job dir among same-task dirs of the run (sorted).

Labels: no_deliverable | wrong_path | hard_constraint | wrong_clause | unit_error |
        early_stop | timeout | crash | judge_low | ok

Heuristics, applied in this order (first hit wins):
  1. Manual override: writeup/failure_labels.csv (task, trial, label, note); a row
     matches on task and trial (empty trial matches every trial). Always wins.
  2. Score >= 0.9 -> ok.
  3. result.json status/exception mentions "timeout"/"timed out" -> timeout; mentions
     "crash"/"error"/"exception"/"nonzero" and no reward was produced -> crash.
  4. Text of grade.json + test-stdout.txt (case-insensitive regexes):
       wrong_path      "wrong (path|location|folder)", "found at", "expected path",
                       "written to (the )?wrong"
       no_deliverable  "no such file", "not found", "missing", "does not exist",
                       "no deliverable", "empty output"
       hard_constraint "hard constraint", "hard_fail", "hard-fail", "violat", "must not",
                       "acceptance criterion"
       wrong_clause    "clause", "code section", "wrong standard", "incorrect code",
                       "table [0-9]"
       unit_error      "unit", "order of magnitude", "factor of (10|100|1000)",
                       "kn vs", "mm vs", "psi vs"
     checked in the order wrong_path, no_deliverable, hard_constraint, wrong_clause,
     unit_error so the more specific file/path messages win.
  5. serve.log markers: a line with "acceptance" and "fail" -> hard_constraint;
     a `done` line carrying `elapsed=<s>` and `budget=<s>` with elapsed/budget < 0.3
     and score < 0.3 -> early_stop (without markers, result.json `seconds` against
     21600 s, the kit's forced agent timeout, is used).
  6. Fallbacks: score == 0 -> no_deliverable; 0 < score < 0.5 on a rubric task
     (grading type from grade.json "grading" or dev_set.yaml) -> judge_low;
     everything else (including partial scores 0.5-0.9) -> ok.
"""

from __future__ import annotations

import argparse
import csv
import json
import pathlib
import re
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEV_SET = ROOT / "upstream" / "ple" / "eval" / "dev_set.yaml"
OVERRIDES = ROOT / "writeup" / "failure_labels.csv"
LABELS = ("no_deliverable", "wrong_path", "hard_constraint", "wrong_clause", "unit_error",
          "early_stop", "timeout", "crash", "judge_low", "ok")
FIELDS = ["run", "task", "trial", "score", "label", "source", "reason"]
DEFAULT_BUDGET_S = 21600.0

TEXT_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("wrong_path", re.compile(r"wrong (path|location|folder)|found at|expected path|written to (the )?wrong", re.I)),
    ("no_deliverable", re.compile(r"no such file|not found|missing|does not exist|no deliverable|empty output", re.I)),
    ("hard_constraint", re.compile(r"hard[ _-]?constraint|hard[_-]fail|violat|must not|acceptance criterion", re.I)),
    ("wrong_clause", re.compile(r"clause|code section|wrong standard|incorrect code|table [0-9]", re.I)),
    ("unit_error", re.compile(r"\bunits?\b|order of magnitude|factor of (10|100|1000)\b|kn vs|mm vs|psi vs", re.I)),
]


def load_dev_set(path: pathlib.Path = DEV_SET) -> dict[str, dict[str, str]]:
  """Returns {task id: {domain, grading}} from dev_set.yaml (PyYAML if present, else a line parser)."""
  text = path.read_text(encoding="utf-8")
  try:
    import yaml
    return {t["id"]: {"domain": t.get("domain", ""), "grading": t.get("grading", "")}
            for t in yaml.safe_load(text)["tasks"]}
  except ImportError:
    pass
  out: dict[str, dict[str, str]] = {}
  cur: dict[str, str] | None = None
  for line in text.splitlines():
    m = re.match(r"^- id:\s*(\S+)", line)
    if m:
      cur = out.setdefault(m.group(1), {"domain": "", "grading": ""})
      continue
    m = re.match(r"^  (domain|grading):\s*(.+?)\s*$", line)
    if m and cur is not None:
      cur[m.group(1)] = m.group(2)
  return out


def load_overrides(path: pathlib.Path = OVERRIDES) -> dict[tuple[str, str], tuple[str, str]]:
  """Returns {(task, trial or ''): (label, note)} from the manual override CSV (missing file -> empty)."""
  if not path.exists():
    return {}
  with path.open(newline="", encoding="utf-8") as f:
    return {(r["task"].strip(), (r.get("trial") or "").strip()): (r["label"].strip(), r.get("note", ""))
            for r in csv.DictReader(f) if r.get("task") and r.get("label")}


def _json(path: pathlib.Path) -> Any:
  try:
    return json.loads(path.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return None


def _text(path: pathlib.Path) -> str:
  try:
    return path.read_text(encoding="utf-8", errors="replace")
  except OSError:
    return ""


def _num(value: Any) -> float | None:
  return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _score(grade: Any, result: Any) -> float:
  """Score from grade.json (`score`, else `reward`) or result.json verifier rewards; 0 when absent."""
  for src in (grade, result):
    if not isinstance(src, dict):
      continue
    for key in ("score", "reward"):
      if _num(src.get(key)) is not None:
        return max(0.0, min(1.0, _num(src[key]) / (_num(src.get("reward_scale")) or 1.0)))
    rewards = (src.get("verifier_result") or {}).get("rewards") if isinstance(src.get("verifier_result"), dict) else None
    if isinstance(rewards, dict) and _num(rewards.get("reward")) is not None:
      return max(0.0, min(1.0, _num(rewards["reward"])))
  return 0.0


def _log_timing(log: str) -> tuple[float | None, float | None, bool]:
  """Returns (elapsed_s, budget_s, saw_done) from a `done` line's elapsed=/budget= fields."""
  for line in log.splitlines():
    if re.search(r"\bdone\b", line, re.I):
      e = re.search(r"elapsed=([0-9.]+)", line)
      b = re.search(r"budget=([0-9.]+)", line)
      return (float(e.group(1)) if e else None, float(b.group(1)) if b else None, True)
  return (None, None, False)


def classify_run(run_dir: pathlib.Path | str, overrides: dict | None = None,
                 dev_set: dict | None = None) -> list[dict[str, Any]]:
  """Labels every task run under `run_dir`; returns rows {run, task, trial, score, label, source, reason}."""
  run_dir = pathlib.Path(run_dir)
  overrides = load_overrides() if overrides is None else overrides
  try:
    dev_set = load_dev_set() if dev_set is None else dev_set
  except OSError:
    dev_set = {}
  jobs = sorted(p for p in run_dir.glob("attempt*/jobs/*/*__*") if p.is_dir())
  seen: dict[str, int] = {}
  rows = []
  for job in jobs:
    task = job.name.rsplit("__", 1)[0]
    trial = seen.get(task, 0)
    seen[task] = trial + 1
    result = _json(job / "result.json")
    grade = _json(job / "verifier" / "grade.json")
    score = _score(grade, result)
    label, source, reason = _decide(job, task, trial, score, result, grade, overrides, dev_set)
    rows.append({"run": run_dir.name, "task": task, "trial": trial, "score": round(score, 4),
                 "label": label, "source": source, "reason": reason})
  return rows


def _decide(job: pathlib.Path, task: str, trial: int, score: float, result: Any, grade: Any,
            overrides: dict, dev_set: dict) -> tuple[str, str, str]:
  ov = overrides.get((task, str(trial))) or overrides.get((task, ""))
  if ov:
    return ov[0], "override", ov[1]
  if score >= 0.9:
    return "ok", "score", ""
  status = ""
  if isinstance(result, dict):
    status = json.dumps({k: result.get(k) for k in ("status", "kind", "exception_info", "error")
                         if k in result}, default=str).lower()
  has_reward = isinstance(grade, dict) and grade.get("score", grade.get("reward")) is not None
  if "timeout" in status or "timed out" in status:
    return "timeout", "result.json", "agent timeout"
  if not has_reward and re.search(r"crash|error|exception|nonzero|non_zero", status):
    return "crash", "result.json", "no reward and error status"
  text = (json.dumps(grade) if grade is not None else "") + "\n" + _text(job / "verifier" / "test-stdout.txt")
  for label, rx in TEXT_RULES:
    m = rx.search(text)
    if m:
      return label, "grader", f"matched '{m.group(0)}'"
  log = _text(job / "agent" / "serve.log")
  for line in log.splitlines():
    if re.search(r"acceptance", line, re.I) and re.search(r"fail", line, re.I):
      return "hard_constraint", "serve.log", line.strip()[:160]
  elapsed, budget, done = _log_timing(log)
  if elapsed is None and isinstance(result, dict) and _num(result.get("seconds")) is not None:
    elapsed = _num(result["seconds"])
  if elapsed is not None and (done or budget is not None) and score < 0.3:
    if elapsed / (budget or DEFAULT_BUDGET_S) < 0.3:
      return "early_stop", "serve.log", f"done at {elapsed:.0f}s of {(budget or DEFAULT_BUDGET_S):.0f}s"
  if score == 0:
    return "no_deliverable", "fallback", "zero score, no other reason"
  grading = (grade.get("grading") if isinstance(grade, dict) else None) or dev_set.get(task, {}).get("grading", "")
  if 0 < score < 0.5 and grading == "rubric":
    return "judge_low", "fallback", "rubric score below 0.5"
  return "ok", "fallback", ""


def write_failures(rows: list[dict[str, Any]], path: pathlib.Path) -> None:
  """Writes `rows` to the failures CSV (overwrites)."""
  path.parent.mkdir(parents=True, exist_ok=True)
  with path.open("w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=FIELDS)
    w.writeheader()
    w.writerows(rows)


def main(argv: list[str] | None = None) -> int:
  ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  ap.add_argument("run_dirs", nargs="+", type=pathlib.Path)
  ap.add_argument("--out", type=pathlib.Path, default=ROOT / "runs" / "failures.csv")
  a = ap.parse_args(argv)
  rows = [r for d in a.run_dirs for r in classify_run(d)]
  write_failures(rows, a.out)
  counts: dict[str, int] = {}
  for r in rows:
    counts[r["label"]] = counts.get(r["label"], 0) + 1
  print(f"{len(rows)} runs -> {a.out}: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
