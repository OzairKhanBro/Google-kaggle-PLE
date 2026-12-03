"""Writeup figures. Usage: python tools/figures.py {arch|pareto|failures} [options]

  arch      writeup/figures/fig1_architecture.svg  hand-written SVG (no fonts, light/dark via CSS)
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

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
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
      trials[(r["config"], r["model"])][r["trial"]].append((float(r["score"]), float(r["usd"] or 0)))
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

def fig_arch(out_dir: pathlib.Path = FIG_DIR) -> list[pathlib.Path]:
  """Writes fig1_architecture.svg (hand-written, themed by prefers-color-scheme, system fonts only)."""
  phases = ["Recon", "Plan", "Skeleton", "Build", "Verify", "Fix", "Finalize"]
  x0, bw, gap, y = 70, 150, 40, 200
  parts = []
  for i, name in enumerate(phases):
    x = x0 + i * (bw + gap)
    cls = "box fix" if name == "Fix" else "box"
    parts.append(f'<rect class="{cls}" x="{x}" y="{y}" width="{bw}" height="70" rx="10"/>'
                 f'<text class="t b" x="{x + bw / 2}" y="{y + 31}" text-anchor="middle">{i + 1}. {name}</text>')
    if i < len(phases) - 1:
      parts.append(f'<line class="arrow" x1="{x + bw + 4}" y1="{y + 35}" x2="{x + bw + gap - 4}" '
                   f'y2="{y + 35}" marker-end="url(#ah)"/>')
  sub = ["inspect task, files,", "requirements ledger", "stub deliverables", "fill in, run code",
         "re-check vs ledger", "repair failures", "final message"]
  sub2 = ["tools, modalities", "+ approach", "at exact paths", "engineering stack", "+ acceptance run",
          "bounded retries", "+ summary"]
  for i, (a, b) in enumerate(zip(sub, sub2)):
    cx = x0 + i * (bw + gap) + bw / 2
    parts.append(f'<text class="t s" x="{cx}" y="{y + 50}" text-anchor="middle">{a}</text>'
                 f'<text class="t s" x="{cx}" y="{y + 63}" text-anchor="middle">{b}</text>')
  vx = x0 + 4 * (bw + gap) + bw / 2
  fx = x0 + 5 * (bw + gap) + bw / 2
  parts.append(f'<path class="arrow dash" d="M {fx} {y + 72} V {y + 110} H {vx} V {y + 74}" marker-end="url(#ah)"/>'
               f'<text class="t s" x="{(vx + fx) / 2}" y="{y + 126}" text-anchor="middle">loop while checks fail and budget remains</text>')
  gx1 = x0 + 2 * (bw + gap) - gap / 2  # between Plan and Skeleton
  gx2 = x0 + 6 * (bw + gap) - gap / 2  # between Fix and Finalize
  for gx, label, l2 in ((gx1, "LEDGER GATE", "every requirement owned"), (gx2, "ACCEPTANCE GATE", "files at paths, constraints met")):
    parts.append(f'<path class="gate" d="M {gx} {y - 36} L {gx + 16} {y - 20} L {gx} {y - 4} L {gx - 16} {y - 20} Z"/>'
                 f'<text class="t b" x="{gx}" y="{y - 62}" text-anchor="middle">{label}</text>'
                 f'<text class="t s" x="{gx}" y="{y - 46}" text-anchor="middle">{l2}</text>')
  W = x0 * 2 + 7 * bw + 6 * gap
  ws_w = W - 80
  svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} 640" width="{W}" height="640" role="img" aria-labelledby="ttl">
<title id="ttl">Phase pipeline: Recon, Plan, Skeleton, Build, Verify, Fix, Finalize, across the harness workspace and the task container, with ledger and acceptance gates</title>
<style>
:root {{ --bg:#fcfcfb; --ink:#0b0b0b; --ink2:#52514e; --line:#898781; --panel:#f4f3ef; --box:#ffffff;
  --accent:#2a78d6; --gate:#eda100; --fix:#eb6834; }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{ --bg:#1a1a19; --ink:#f0efec; --ink2:#c3c2b7;
  --line:#898781; --panel:#242423; --box:#1a1a19; --accent:#3987e5; --gate:#c98500; --fix:#d95926; }} }}
.bg {{ fill:var(--bg); }} .panel {{ fill:var(--panel); stroke:var(--line); stroke-width:1.2; }}
.box {{ fill:var(--box); stroke:var(--accent); stroke-width:2; }} .box.fix {{ stroke:var(--fix); }}
.gate {{ fill:var(--gate); stroke:var(--bg); stroke-width:2; }}
.arrow {{ stroke:var(--ink2); stroke-width:2; fill:none; }} .dash {{ stroke-dasharray:6 4; }}
.t {{ fill:var(--ink); font-family:system-ui,-apple-system,"Segoe UI",sans-serif; font-size:15px; }}
.t.b {{ font-weight:600; }} .t.s {{ fill:var(--ink2); font-size:12px; }} .t.h {{ font-size:17px; font-weight:600; }}
</style>
<defs><marker id="ah" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
<path d="M 0 0 L 10 5 L 0 10 z" fill="var(--ink2)"/></marker></defs>
<rect class="bg" width="{W}" height="640"/>
<rect class="panel" x="40" y="40" width="{ws_w}" height="340" rx="14"/>
<text class="t h" x="60" y="70">Execution context 1: harness workspace (serve process, engineering stack, no task files)</text>
<text class="t s" x="60" y="90">model loop + toolkit (engcalc, doc_find, numpy / scipy / FEA / CAD libraries) + ledger; budgeted per phase</text>
{chr(10).join(parts)}
<rect class="panel" x="40" y="450" width="{ws_w}" height="150" rx="14"/>
<text class="t h" x="60" y="480">Execution context 2: task container (task files, deliverable paths, grader inputs)</text>
<text class="t s" x="60" y="500">bash / read_file / write_file run here through the task bridge; deliverables are written here</text>
<rect class="box" x="{x0}" y="520" width="260" height="56" rx="10"/><text class="t" x="{x0 + 130}" y="553" text-anchor="middle">task files (read)</text>
<rect class="box" x="{x0 + 320}" y="520" width="260" height="56" rx="10"/><text class="t" x="{x0 + 450}" y="553" text-anchor="middle">deliverables (write)</text>
<rect class="box" x="{x0 + 640}" y="520" width="360" height="56" rx="10"/><text class="t" x="{x0 + 820}" y="553" text-anchor="middle">acceptance run against deliverables</text>
<line class="arrow" x1="{x0 + 3 * (bw + gap) + bw / 2}" y1="{y + 72}" x2="{x0 + 3 * (bw + gap) + bw / 2}" y2="440" marker-end="url(#ah)"/>
<text class="t s" x="{x0 + 3 * (bw + gap) + bw / 2 + 10}" y="425">tool calls</text>
<line class="arrow dash" x1="1330" y1="450" x2="1330" y2="{y + 72}" marker-end="url(#ah)"/>
<text class="t s" x="1320" y="425" text-anchor="end">command output, file contents</text>
<text class="t s" x="40" y="625">Fixed order, no model-chosen phases. Dashed: feedback paths. Diamonds: gates that must pass before the next phase starts.</text>
</svg>
'''
  out_dir.mkdir(parents=True, exist_ok=True)
  p = out_dir / "fig1_architecture.svg"
  p.write_text(svg, encoding="utf-8")
  return [p]


def main(argv: list[str] | None = None) -> int:
  ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  sub = ap.add_subparsers(dest="cmd", required=True)
  for name in ("arch", "pareto", "failures"):
    p = sub.add_parser(name)
    p.add_argument("--out-dir", type=pathlib.Path, default=FIG_DIR)
    if name == "pareto":
      p.add_argument("--ledger", type=pathlib.Path, default=ROOT / "runs" / "ledger.csv")
      p.add_argument("--threshold", type=float, default=0.01, help="plateau: min score gain per USD")
    if name == "failures":
      p.add_argument("--failures", type=pathlib.Path, default=ROOT / "runs" / "failures.csv")
      p.add_argument("--dev-set", type=pathlib.Path, default=None)
  a = ap.parse_args(argv)
  if a.cmd == "arch":
    paths = fig_arch(a.out_dir)
  elif a.cmd == "pareto":
    paths = fig_pareto(a.ledger, a.out_dir, a.threshold)
  else:
    paths = fig_failures(a.failures, a.dev_set, a.out_dir)
  print("\n".join(str(p) for p in paths))
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
