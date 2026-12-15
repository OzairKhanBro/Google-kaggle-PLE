"""Paired comparison of two eval runs (markdown to stdout).

Usage: python -m tools.compare RUN_A RUN_B [--model M] [--resamples 10000] [--seed 0]
Reads runs with tools/cost.py's loader. Tasks join on id; an unmeasured task is never dropped
silently: it is counted per side, excluded from the paired stats, and counted as 0 in a lower bound.
Judge: read from `run_meta.json` (written by tools/ablate.py from JUDGE_MODEL), else `judge`/`judge_model`
in results.json (top level or per row). Two known, differing judges refuse the comparison; an unknown
judge is reported, not guessed. The agent model is deliberately NOT a judge: comparing two agent
models under one judge is a valid comparison.
Dev-side only; never imported by the harness at serve time.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import random
import statistics
import sys
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from tools import cost  # noqa: E402

JUDGE_KEYS = ("judge_model", "judge")


class JudgeMismatch(ValueError):
  """Raised when the two runs were scored by different judges (or models)."""


def judge_of(run_dir: pathlib.Path) -> str:
  """Returns the judge id recorded in the run (run_meta.json, then results.json), else ''."""
  meta = run_dir / "run_meta.json"
  if meta.is_file():
    judge = json.loads(meta.read_text(encoding="utf-8")).get("judge_model")
    if judge:
      return str(judge)
  data = json.loads((run_dir / "results.json").read_text(encoding="utf-8"))
  holders = [data] if isinstance(data, dict) else []
  holders += cost.load_rows(run_dir)
  for h in holders:
    for k in JUDGE_KEYS:
      if isinstance(h, dict) and h.get(k):
        return str(h[k])
  return ""


def load_tasks(run_dir: pathlib.Path, model: str = "") -> dict[str, dict[str, Any]]:
  """Returns {task: {measured, score, usd}} (rows of one task are averaged; measured if any is)."""
  per: dict[str, list[dict[str, Any]]] = {}
  for r in cost.rollup(run_dir, run_dir.name, model):
    per.setdefault(r["task"], []).append(r)
  out = {}
  for task, rs in per.items():
    ok = [r for r in rs if r["failure_class"] != "unmeasured"]
    out[task] = {"measured": bool(ok),
                 "score": statistics.fmean(r["score"] for r in ok) if ok else 0.0,
                 "usd": statistics.fmean(r["usd"] for r in rs)}
  return out


def bootstrap_ci(deltas: list[float], resamples: int = 10_000, seed: int = 0) -> tuple[float, float]:
  """Returns the 95% percentile bootstrap CI of the mean of paired `deltas` (seeded)."""
  if not deltas:
    return (float("nan"), float("nan"))
  rng = random.Random(seed)
  n = len(deltas)
  means = sorted(sum(rng.choices(deltas, k=n)) / n for _ in range(resamples))
  return (means[int(0.025 * resamples)], means[int(0.975 * resamples) - 1])


def compare(a_dir: pathlib.Path, b_dir: pathlib.Path, model: str = "", resamples: int = 10_000,
            seed: int = 0) -> str:
  """Returns the markdown report; raises JudgeMismatch when judges differ."""
  ja, jb = judge_of(a_dir), judge_of(b_dir)
  if ja and jb and ja != jb:
    raise JudgeMismatch(f"judge differs between runs: A={ja!r} B={jb!r}; refusing to compare")
  a, b = load_tasks(a_dir, model), load_tasks(b_dir, model)
  common = sorted(set(a) & set(b))
  only_a, only_b = sorted(set(a) - set(b)), sorted(set(b) - set(a))
  unmeas = {"A": sorted(t for t in a if not a[t]["measured"]), "B": sorted(t for t in b if not b[t]["measured"])}
  both = [t for t in common if a[t]["measured"] and b[t]["measured"]]
  deltas = [b[t]["score"] - a[t]["score"] for t in both]
  lb = [(b[t]["score"] if b[t]["measured"] else 0.0) - (a[t]["score"] if a[t]["measured"] else 0.0)
        for t in common]
  lines = [f"# Compare: A={a_dir.name} vs B={b_dir.name}", "",
           f"- judge/model: A={ja or 'unknown'}, B={jb or 'unknown'}",
           f"- n_common: {len(common)}; measured in both: {len(both)}",
           f"- only in A: {len(only_a)} {only_a}; only in B: {len(only_b)} {only_b}",
           f"- unmeasured (not a success, excluded from paired stats): A={len(unmeas['A'])} {unmeas['A']}, "
           f"B={len(unmeas['B'])} {unmeas['B']}"]
  if deltas:
    lo, hi = bootstrap_ci(deltas, resamples, seed)
    lines.append(f"- mean delta score (B-A, measured in both): {statistics.fmean(deltas):+.4f} "
                 f"(95% CI [{lo:+.4f}, {hi:+.4f}], {resamples} paired resamples, seed {seed})")
  else:
    lines.append("- mean delta score (B-A): n/a (no task measured in both)")
  if lb:
    lines.append(f"- lower-bound mean delta (unmeasured counted as 0, all common tasks): "
                 f"{statistics.fmean(lb):+.4f}")
  if both and model:
    lines.append(f"- mean delta cost USD (B-A): {statistics.fmean(b[t]['usd'] - a[t]['usd'] for t in both):+.4f}")
  else:
    lines.append("- mean delta cost USD: n/a (pass --model to price tokens)" if not model
                 else "- mean delta cost USD: n/a")
  lines += ["", "| task | score A | score B | delta |", "|---|---|---|---|"]
  for t in common:
    sa = f"{a[t]['score']:.3f}" if a[t]["measured"] else "unmeasured"
    sb = f"{b[t]['score']:.3f}" if b[t]["measured"] else "unmeasured"
    d = f"{b[t]['score'] - a[t]['score']:+.3f}" if t in both else "n/a"
    lines.append(f"| {t} | {sa} | {sb} | {d} |")
  return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
  ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  ap.add_argument("run_a", type=pathlib.Path)
  ap.add_argument("run_b", type=pathlib.Path)
  ap.add_argument("--model", default="", help="priced model name for cost deltas")
  ap.add_argument("--resamples", type=int, default=10_000)
  ap.add_argument("--seed", type=int, default=0)
  a = ap.parse_args(argv)
  try:
    print(compare(a.run_a, a.run_b, a.model, a.resamples, a.seed))
  except JudgeMismatch as e:
    print(f"error: {e}", file=sys.stderr)
    return 2
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
