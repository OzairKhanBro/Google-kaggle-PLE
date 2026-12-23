"""Writeup figures. Usage: python tools/figures.py {arch|pareto|failures} [options]

  arch      writeup/figures/fig1_architecture.svg  SVG generated from the runtime phase graph
  pareto    fig2_score_vs_cost.{png,svg}  from runs/ledger.csv: mean score vs mean usd per
            (config, model); error bars = std over trials; Pareto frontier; plateau = the
            frontier point after which score gain per $ drops below --threshold (default 0.01)
  failures  fig3_failure_breakdown.{png,svg}  from runs/failures.csv joined with dev_set.yaml
            domain: stacked bars of failure-class counts per discipline

Matplotlib only, 1600 px wide at 200 dpi. Colors follow the dataviz skill's validated default
palette (categorical slots in fixed order, 2px surface gaps between stacked segments, direct
labels, legend). PNG/SVG charts use the light surface.
"""

from __future__ import annotations

import argparse
import csv
import pathlib
import statistics
import sys
from collections import defaultdict
from html import escape

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from stamp.config import Config  # noqa: E402
from stamp.orchestrator import graph_edges  # noqa: E402
from tools.classify import load_dev_set  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIG_DIR = ROOT / "writeup" / "figures"
DPI = 200
WIDTH_IN = 8.0  # 1600 px at 200 dpi

SURFACE, INK, INK2, MUTED, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#898781", "#e1e0d9"
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
MARKERS = ["o", "s", "^", "D", "v", "P", "X", "h"]
FONT = {"font.family": "sans-serif", "font.sans-serif": ["DejaVu Sans", "Arial", "sans-serif"]}

# Failure classes in fixed color order; timeout and crash fold into one series (8 hues max).
CLASS_GROUPS = [
    ("no_deliverable", ["no_deliverable"]), ("wrong_path", ["wrong_path"]),
    ("hard_constraint", ["hard_constraint"]), ("wrong_clause", ["wrong_clause"]),
    ("unit_error", ["unit_error"]), ("early_stop", ["early_stop"]),
    ("timeout / crash", ["timeout", "crash"]), ("judge_low", ["judge_low"]),
]


def _style(ax) -> None:
  ax.set_facecolor(SURFACE)
  for s in ("top", "right"):
    ax.spines[s].set_visible(False)
  for s in ("left", "bottom"):
    ax.spines[s].set_color(MUTED)
  ax.tick_params(colors=INK2, labelsize=8)
  ax.grid(axis="y", color=GRID, linewidth=0.8)
  ax.set_axisbelow(True)


def _save(fig, stem: str, out_dir: pathlib.Path) -> list[pathlib.Path]:
  out_dir.mkdir(parents=True, exist_ok=True)
  paths = []
  for ext in ("png", "svg"):
    p = out_dir / f"{stem}.{ext}"
    fig.savefig(p, dpi=DPI, facecolor=SURFACE)
    paths.append(p)
  plt.close(fig)
  return paths


# ---------- Pareto ----------

def pareto_points(ledger: pathlib.Path) -> list[dict]:
  """Per (config, model): mean score/usd over trials (each trial = mean over its tasks), std over trials."""
  trials: dict[tuple, dict] = defaultdict(lambda: defaultdict(list))
  with ledger.open(newline="", encoding="utf-8") as f:
    for r in csv.DictReader(f):
      if r.get("failure_class") == "unmeasured":
        continue
      trial = r["trial"] if r["trial"].isdigit() else r["run"]
      trials[(r["config"], r["model"])][(r["run"], trial)].append((float(r["score"]), float(r["usd"] or 0)))
  pts = []
  for (cfg, mdl), by_trial in trials.items():
    sc = [statistics.fmean(s for s, _ in v) for v in by_trial.values()]
    us = [statistics.fmean(u for _, u in v) for v in by_trial.values()]
    pts.append({"config": cfg, "model": mdl, "score": statistics.fmean(sc), "usd": statistics.fmean(us),
                "score_std": statistics.pstdev(sc), "usd_std": statistics.pstdev(us), "n": len(sc)})
  return pts


def pareto_frontier(pts: list[dict]) -> list[dict]:
  """Non-dominated points (higher score, lower usd), sorted by usd ascending."""
  front, best = [], float("-inf")
  for p in sorted(pts, key=lambda p: (p["usd"], -p["score"])):
    if p["score"] > best:
      front.append(p)
      best = p["score"]
  return front


def plateau(front: list[dict], threshold: float = 0.01) -> dict | None:
  """First frontier point whose step to the next one gains less than `threshold` score per $."""
  for a, b in zip(front, front[1:]):
    d_usd = b["usd"] - a["usd"]
    if d_usd > 0 and (b["score"] - a["score"]) / d_usd < threshold:
      return a
  return front[-1] if front else None


def fig_pareto(ledger: pathlib.Path, out_dir: pathlib.Path = FIG_DIR, threshold: float = 0.01) -> list[pathlib.Path]:
  """Renders fig2_score_vs_cost.png/svg; returns the written paths."""
  pts = pareto_points(ledger)
  front = pareto_frontier(pts)
  plat = plateau(front, threshold)
  models = sorted({p["model"] for p in pts})
  with plt.rc_context(FONT):
    fig, ax = plt.subplots(figsize=(WIDTH_IN, 4.8), facecolor=SURFACE)
    _style(ax)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    for i, m in enumerate(models):
      color, marker = SERIES[i % len(SERIES)], MARKERS[i % len(MARKERS)]
      sel = [p for p in pts if p["model"] == m]
      ax.errorbar([p["usd"] for p in sel], [p["score"] for p in sel],
                  xerr=[p["usd_std"] for p in sel], yerr=[p["score_std"] for p in sel], fmt=marker,
                  color=color, ecolor=color, elinewidth=1, capsize=3, markersize=8,
                  markeredgecolor=SURFACE, markeredgewidth=1.5, label=m, zorder=3)
    for p in pts:
      ax.annotate(p["config"], (p["usd"], p["score"]), textcoords="offset points", xytext=(7, 6),
                  fontsize=7.5, color=INK2)
    if len(front) > 1:
      ax.plot([p["usd"] for p in front], [p["score"] for p in front], color=INK2, linewidth=1.4,
              linestyle="--", zorder=2, label="Pareto frontier")
    if plat:
      ax.axvline(plat["usd"], color=MUTED, linewidth=1, linestyle=":", zorder=1)
      ax.annotate(f"plateau: {plat['config']}\n(< {threshold:g} score per $ beyond)",
                  (plat["usd"], ax.get_ylim()[0]), textcoords="offset points", xytext=(6, 8),
                  fontsize=8, color=INK)
    ax.set_xlabel("mean cost per task (USD)", color=INK2, fontsize=9)
    ax.set_ylabel("mean score (0-1)", color=INK2, fontsize=9)
    ax.set_title("Score versus cost per configuration and model (error bars: std over trials)",
                 loc="left", color=INK, fontsize=10)
    ax.legend(frameon=False, fontsize=8, labelcolor=INK2, loc="lower right")
    fig.tight_layout()
    return _save(fig, "fig2_score_vs_cost", out_dir)


# ---------- Failure breakdown ----------

def failure_counts(failures: pathlib.Path, dev_set: dict) -> tuple[list[str], dict[str, dict[str, int]]]:
  """Returns (disciplines, {series label: {discipline: count}}) for non-ok runs."""
  group_of = {c: g for g, cs in CLASS_GROUPS for c in cs}
  counts: dict[str, dict[str, int]] = {g: defaultdict(int) for g, _ in CLASS_GROUPS}
  domains: set[str] = {v["domain"] for v in dev_set.values() if v.get("domain")}
  with failures.open(newline="", encoding="utf-8") as f:
    for r in csv.DictReader(f):
      g = group_of.get(r["label"])
      if g is None:
        continue
      dom = dev_set.get(r["task"], {}).get("domain") or "Unknown"
      domains.add(dom)
      counts[g][dom] += 1
  return sorted(domains), counts


def fig_failures(failures: pathlib.Path, dev_set_path: pathlib.Path | None = None,
                 out_dir: pathlib.Path = FIG_DIR) -> list[pathlib.Path]:
  """Renders fig3_failure_breakdown.png/svg; returns the written paths."""
  from tools.classify import DEV_SET
  domains, counts = failure_counts(failures, load_dev_set(dev_set_path or DEV_SET))
  short = [d.replace(" engineering", "") for d in domains]
  with plt.rc_context(FONT):
    fig, ax = plt.subplots(figsize=(WIDTH_IN, 4.8), facecolor=SURFACE)
    _style(ax)
    bottoms = [0] * len(domains)
    for i, (g, _) in enumerate(CLASS_GROUPS):
      vals = [counts[g].get(d, 0) for d in domains]
      if not any(vals):
        continue
      ax.bar(short, vals, bottom=bottoms, width=0.6, color=SERIES[i], edgecolor=SURFACE, linewidth=1.5,
             label=g)
      for x, (v, b) in enumerate(zip(vals, bottoms)):
        if v:
          ax.text(x, b + v / 2, str(v), ha="center", va="center", fontsize=8,
                  color="#0b0b0b" if SERIES[i] == "#eda100" else "#ffffff")
      bottoms = [b + v for b, v in zip(bottoms, vals)]
    ax.yaxis.set_major_locator(matplotlib.ticker.MaxNLocator(integer=True))
    ax.set_ylabel("failed task runs (count)", color=INK2, fontsize=9)
    ax.set_title("Failure classes per discipline", loc="left", color=INK, fontsize=10)
    ax.legend(frameon=False, fontsize=8, labelcolor=INK2, loc="center left", bbox_to_anchor=(1.0, 0.5))
    fig.tight_layout()
    return _save(fig, "fig3_failure_breakdown", out_dir)


# ---------- Architecture ----------

def fig_arch(out_dir: pathlib.Path = FIG_DIR, cfg: Config | None = None) -> list[pathlib.Path]:
  """Draw the ordered outgoing transitions of each runtime phase."""
  cfg = cfg or Config()
  phases = cfg.phase_set()
  enabled = {
      "STAMP_RECON_ONLY": cfg.recon_only,
      "STAMP_PLAN": cfg.plan == "on" or (cfg.plan == "auto" and "ledger" in phases),
      "STAMP_SHARE_SKELETON_GATE": cfg.share_skeleton_gate > 0,
      "STAMP_SHARE_SKELETON_BY": cfg.share_skeleton_gate > 0,
      "STAMP_PHASES=ledger": "ledger" in phases,
      "STAMP_PHASES=verify": "verify" in phases,
      "STAMP_MAX_FIX_ROUNDS": cfg.max_fix_rounds > 0,
      "STAMP_SOFT_GRACE_SEC": cfg.soft_grace_sec > 0,
      "STAMP_MAX_DONE_REJECTIONS": "ledger" in phases and cfg.max_done_rejections > 0,
  }
  edges = graph_edges()
  width, height = 1060, 142 + 30 * len(edges)
  lines = []
  previous = None
  for i, (src, dst, guard, knob) in enumerate(edges):
    y = 106 + i * 30
    css = "" if enabled.get(knob, True) else "disabled"
    if src != previous:
      lines.append(f'<line class="rule" x1="32" x2="1028" y1="{y - 20}" y2="{y - 20}"/>')
      lines.append(f'<text class="phase" x="40" y="{y}">{src.title()}</text>')
    lines.append(f'<g class="{css}"><path class="edge" d="M175 {y-5}h32l-5 -4m5 4l-5 4"/>'
                 f'<text x="222" y="{y}">{dst.title()}</text>'
                 f'<text x="352" y="{y}">{escape(guard)}</text>'
                 f'<text class="knob" x="785" y="{y}">{escape(knob)}</text></g>')
    previous = src
  svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title">
<title id="title">STAMP orchestrator state graph</title>
<style>
  :root {{ --bg:#fcfcfb; --fg:#17212a; --muted:#526574; --rule:#ccd7de; --edge:#1765a6; }}
  @media (prefers-color-scheme: dark) {{ :root {{ --bg:#18232d; --fg:#f2f7fa; --muted:#b5c9d7; --rule:#415565; --edge:#8ac8fa; }} }}
  .bg {{ fill:var(--bg); }} text {{ fill:var(--fg); font:15px system-ui,sans-serif; }}
  .title {{ font-size:25px; font-weight:700; }} .phase {{ font-weight:650; }}
  .knob {{ fill:var(--muted); font:12px ui-monospace,monospace; }}
  .rule {{ stroke:var(--rule); }} .edge {{ stroke:var(--edge); fill:none; }}
  .disabled text {{ fill:var(--muted); }} .disabled .edge {{ stroke-dasharray:3 2; }}
</style>
<rect class="bg" width="{width}" height="{height}"/>
<text class="title" x="40" y="41">STAMP orchestrator</text>
<text x="40" y="69">Each phase takes the first eligible transition. Dashed arrows mark switches disabled by this configuration.</text>
{chr(10).join(lines)}
</svg>
'''
  out_dir.mkdir(parents=True, exist_ok=True)
  target = out_dir / "fig1_architecture.svg"
  target.write_text(svg, encoding="utf-8")
  return [target]


def main(argv: list[str] | None = None) -> int:
  ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  sub = ap.add_subparsers(dest="cmd", required=True)
  for name in ("arch", "pareto", "failures"):
    p = sub.add_parser(name)
    p.add_argument("--out-dir", type=pathlib.Path, default=FIG_DIR)
    if name == "arch":
      p.add_argument("--config", type=pathlib.Path, help="STAMP environment file")
    if name == "pareto":
      p.add_argument("--ledger", type=pathlib.Path, default=ROOT / "runs" / "ledger.csv")
      p.add_argument("--threshold", type=float, default=0.01, help="plateau: min score gain per USD")
    if name == "failures":
      p.add_argument("--failures", type=pathlib.Path, default=ROOT / "runs" / "failures.csv")
      p.add_argument("--dev-set", type=pathlib.Path, default=None)
  a = ap.parse_args(argv)
  if a.cmd == "arch":
    env = {}
    if a.config:
      for line in a.config.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
          name, value = line.split("=", 1)
          env[name.strip()] = value.strip()
    paths = fig_arch(a.out_dir, Config.from_env(env))
  elif a.cmd == "pareto":
    paths = fig_pareto(a.ledger, a.out_dir, a.threshold)
  else:
    paths = fig_failures(a.failures, a.dev_set, a.out_dir)
  print("\n".join(str(p) for p in paths))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
