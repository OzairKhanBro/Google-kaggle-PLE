"""Cost roll-up for one eval run: parses results.json into ledger rows.

Usage: python tools/cost.py RUN_DIR --config NAME [--model M] [--append runs/ledger.csv]
Dev-side only; never imported by the harness at serve time.
"""

from __future__ import annotations

import argparse
import csv
import json
import pathlib
import sys
import warnings
from collections import defaultdict
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from stamp import pricing  # noqa: E402
from stamp.llm import Usage  # noqa: E402

FIELDS = ["run", "config", "model", "task", "trial", "score", "in", "cached", "out",
          "usd", "seconds", "status", "failure_class"]


def load_rows(run_dir: pathlib.Path) -> list[dict[str, Any]]:
  """Returns the per-trial rows of `run_dir/results.json` (list or dict-wrapped)."""
  data = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
  if isinstance(data, dict):
    for key in ("results", "rows", "tasks", "trials"):
      if isinstance(data.get(key), list):
        return data[key]
    return []
  return data


def _int(value: Any) -> int:
  return int(value) if isinstance(value, (int, float)) else 0


def trajectory_usage(run_dir: pathlib.Path, task: str) -> tuple[int, int, int]:
  """Returns (input, cached, output) tokens from the task's latest trajectory.json, or zeros.

  Uses ATIF `final_metrics` when present, else sums per-step `metrics`.
  """
  paths = sorted(run_dir.glob(f"attempt*/jobs/*/{task}__*/agent/trajectory.json"))
  if not paths:
    return (0, 0, 0)
  try:
    data = json.loads(paths[-1].read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return (0, 0, 0)
  if not isinstance(data, dict):
    return (0, 0, 0)
  final = data.get("final_metrics") or {}
  if _int(final.get("total_prompt_tokens")) or _int(final.get("total_completion_tokens")):
    return (_int(final.get("total_prompt_tokens")), _int(final.get("total_cached_tokens")),
            _int(final.get("total_completion_tokens")))
  tin = tc = tout = 0
  for step in data.get("steps") or []:
    m = step.get("metrics") if isinstance(step, dict) else None
    if isinstance(m, dict):
      tin += _int(m.get("prompt_tokens"))
      tc += _int(m.get("cached_tokens"))
      tout += _int(m.get("completion_tokens"))
  return (tin, tc, tout)


def classify(row: dict[str, Any]) -> str:
  """Heuristic failure class: unmeasured, timeout, crash, zero_score, partial or ok."""
  if not row.get("measured", True):
    return "unmeasured"
  text = f"{row.get('status', '')} {row.get('kind', '')}".lower()
  if "timeout" in text or "timed out" in text:
    return "timeout"
  if any(w in text for w in ("crash", "error", "exit")):
    return "crash"
  score = float(row.get("score") or 0)
  if score <= 0:
    return "zero_score"
  return "ok" if score >= 0.999 else "partial"


def rollup(run_dir: pathlib.Path, config: str, model: str = "") -> list[dict[str, Any]]:
  """Builds the ledger rows for `run_dir` (`in` includes cached tokens)."""
  out = []
  for row in load_rows(run_dir):
    task = str(row.get("id", ""))
    tok = row.get("tokens") or {}
    tin, tc, tout = _int(tok.get("input")), _int(tok.get("cache")), _int(tok.get("output"))
    if not (tin or tout):
      tin, tc, tout = trajectory_usage(run_dir, task)
    with warnings.catch_warnings():
      warnings.simplefilter("ignore")
      usd = pricing.price(model, Usage(input_tokens=tin, cache_read_tokens=tc, output_tokens=tout)) if model else 0.0
    out.append({
        "run": run_dir.name, "config": config, "model": model, "task": task,
        "trial": row.get("trial", 0), "score": float(row.get("score") or 0),
        "in": tin, "cached": tc, "out": tout, "usd": round(usd, 6),
        "seconds": row.get("seconds") or 0, "status": row.get("status", ""),
        "failure_class": classify(row),
    })
  return out


def append_csv(rows: list[dict[str, Any]], path: pathlib.Path) -> None:
  """Appends `rows` to the ledger CSV, writing a header when the file is new."""
  path.parent.mkdir(parents=True, exist_ok=True)
  new = not path.exists() or path.stat().st_size == 0
  with path.open("a", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=FIELDS)
    if new:
      w.writeheader()
    w.writerows(rows)


def summary(rows: list[dict[str, Any]]) -> str:
  """Returns a table per config/model: measured n, unmeasured count, mean score over measured
  tasks, and mean usd and minutes over all rows."""
  groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
  for r in rows:
    groups[(r["config"], r["model"])].append(r)
  lines = [f"{'config':<20} {'model':<28} {'n':>3} {'unmeas':>6} {'score':>7} {'usd':>8} {'min':>7}"]
  for (cfg, mdl), rs in sorted(groups.items()):
    measured = [r for r in rs if r.get("failure_class") != "unmeasured"]
    n, total = len(measured), len(rs)
    score = f"{sum(r['score'] for r in measured)/n:>7.3f}" if n else f"{'-':>7}"
    lines.append(f"{cfg:<20} {mdl:<28} {n:>3} {total - n:>6} {score} "
                 f"{sum(r['usd'] for r in rs)/total:>8.3f} {sum(float(r['seconds']) for r in rs)/total/60:>7.1f}")
  return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
  ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  ap.add_argument("run_dir", type=pathlib.Path)
  ap.add_argument("--config", required=True)
  ap.add_argument("--model", default="", help="priced model name, e.g. google-cloud/gemini-4-neon")
  ap.add_argument("--append", type=pathlib.Path, help="ledger CSV to append to")
  a = ap.parse_args(argv)
  rows = rollup(a.run_dir, a.config, a.model)
  if a.append:
    append_csv(rows, a.append)
  print(summary(rows))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
