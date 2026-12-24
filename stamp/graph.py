"""The orchestrator's state graph: nodes, guards and edges (spec 3.1 rev 2026-12-03).

`GRAPH` maps each node to its out-edges `Edge(guard, dst, label, knob)`; the
first edge whose guard holds is taken (`next_node`), so the order inside a
list is the priority. Every optional edge names the env knob that can switch
it off, which makes `configs/*.env` literal edge toggles and lets
`tools/figures.py` draw figure 1 from `graph_edges()`. `State` is the view
the guards may read; `stamp.orchestrator` owns the node bodies.
"""

from __future__ import annotations

import dataclasses
from typing import Any, Callable, NamedTuple

from stamp.budget import Budget
from stamp.config import Config
from stamp.ledger import Ledger

MIN_VERIFY_SEC = 120.0
GEOMETRY_SHARES = {"plan": 0.08, "build_until": 0.65}
PRESENT = ("ok", "placeholder", "incomplete")  # acceptance statuses of a deliverable that exists and opens


@dataclasses.dataclass
class State:
  """What the edge guards may look at (plan A5 [rev]); `run` is the `orchestrator.Run` record."""

  budget: Budget
  ledger: Ledger
  kind: str
  acceptance: Any  # last acceptance Report; None = unknown
  verify_result: Any  # last verifier Gaps; None = not run
  cfg: Config
  run: Any
  enabled: set[str] = dataclasses.field(default_factory=set)  # cfg.phase_set()
  shares: dict[str, float] = dataclasses.field(default_factory=dict)
  verifier_available: bool = True
  builder_done: bool = False  # the builder answered without tools (or was cut) in the last segment
  writes_since_recompute: int = 0  # deliverable writes/pushes since the last recompute
  new_violations: bool = False  # the last recompute flipped a row to violated
  feedback_rounds: int = 0  # recompute -> build bounces taken
  fix_started_at: float | None = None  # clock at the start of the current Fix round
  grace_ready: bool = False  # soft limit reached with an unfinished deliverable and time left to extend
  reads_left: int | None = None  # after the skeleton directive: reads allowed before the first write (None = no limit)
  over_cost: bool = False  # `max_cost_usd` spent: no further fix or feedback rounds

  def now(self) -> float:
    return self.budget.clock()

  def time_cut(self) -> bool:
    return self.now() >= self.budget.final_deadline


Guard = Callable[[State], bool]


class Edge(NamedTuple):
  guard: Guard
  dst: str
  label: str
  knob: str  # the env knob that can switch this edge off ("" = structural)


def g_always(_: State) -> bool:
  return True


def g_recon_only(s: State) -> bool:
  return bool(s.cfg.recon_only)


def g_ledger(s: State) -> bool:
  return "ledger" in s.enabled


def g_plan(s: State) -> bool:
  mode = s.cfg.plan.strip().lower()
  return mode == "on" or (mode == "auto" and g_ledger(s))


def g_skeleton_gate(s: State) -> bool:
  return g_plan(s) and float(s.cfg.share_skeleton_gate or 0) > 0


def g_skeleton_done(s: State) -> bool:
  return deliverables_exist(s.acceptance) or s.budget.elapsed_frac() >= s.shares.get("skeleton_by", s.cfg.share_skeleton_by)


def g_grace(s: State) -> bool:
  return s.grace_ready


def g_time_cut(s: State) -> bool:
  return s.time_cut()


def g_done_rejected(s: State) -> bool:
  """A "done" with a non-ok deliverable goes back to the builder (at most `max_done_rejections` times);
  one that exists but only lacks register IDs sends it back once."""
  if not ("ledger" in s.enabled and bool(_missing(s.acceptance)) and s.run.done_rejections < s.cfg.max_done_rejections
          and s.budget.can_start_fix_round(0.0)):
    return False
  return not only_register_ids(s.acceptance) or getattr(s.run, "incomplete_rejections", 0) < 1


def g_flips_to_builder(s: State) -> bool:
  return (s.fix_started_at is None and s.new_violations and s.writes_since_recompute > 0 and not s.over_cost
          and s.feedback_rounds < s.cfg.max_fix_rounds
          and s.budget.elapsed_frac() < s.shares.get("build_until", s.cfg.share_build_until) and not s.time_cut())


def g_verify(s: State) -> bool:
  return ("verify" in s.enabled and s.verifier_available
          and s.budget.final_deadline - s.now() >= MIN_VERIFY_SEC)


def g_fix(s: State) -> bool:
  gaps = s.verify_result
  if gaps is None or bool(getattr(gaps, "passed", False)) or s.over_cost:
    return False
  return (s.run.fix_rounds < s.cfg.max_fix_rounds and s.budget.can_start_fix_round()
          and s.budget.final_deadline - s.now() >= MIN_VERIFY_SEC + 60)


GRAPH: dict[str, list[Edge]] = {
    "recon": [
        Edge(g_recon_only, "done", "recon only (no model call)", "STAMP_RECON_ONLY"),
        Edge(g_plan, "plan", "planning on (auto follows ledger)", "STAMP_PLAN"),
        Edge(g_always, "build", "planning off", ""),
    ],
    "plan": [
        Edge(g_skeleton_gate, "skeleton", "skeleton gate armed", "STAMP_SHARE_SKELETON_GATE"),
        Edge(g_always, "build", "no skeleton gate", ""),
    ],
    "skeleton": [
        Edge(g_grace, "build", "soft limit, deliverable unfinished: extend once", "STAMP_SOFT_GRACE_SEC"),
        Edge(g_time_cut, "finalize", "T - margin reached", "STAMP_FINISH_MARGIN_SEC"),
        Edge(g_skeleton_done, "build", "deliverable exists, or share_skeleton_by elapsed",
             "STAMP_SHARE_SKELETON_BY"),
        Edge(g_always, "build", "builder stopped early: done check", ""),
    ],
    "build": [
        Edge(g_grace, "build", "soft limit, deliverable unfinished: extend once", "STAMP_SOFT_GRACE_SEC"),
        Edge(g_time_cut, "finalize", "T - margin reached", "STAMP_FINISH_MARGIN_SEC"),
        Edge(g_done_rejected, "build", "deliverable missing: done rejected", "STAMP_MAX_DONE_REJECTIONS"),
        Edge(g_ledger, "recompute", "ledger on: recompute checks", "STAMP_PHASES=ledger"),
        Edge(g_verify, "verify", "verify on and time left", "STAMP_PHASES=verify"),
        Edge(g_always, "finalize", "builder done, no verify", ""),
    ],
    "recompute": [
        Edge(g_grace, "build", "soft limit, deliverable unfinished: extend once", "STAMP_SOFT_GRACE_SEC"),
        Edge(g_time_cut, "finalize", "T - margin reached", "STAMP_FINISH_MARGIN_SEC"),
        Edge(g_flips_to_builder, "build", "new violations after a write", "STAMP_MAX_FIX_ROUNDS"),
        Edge(g_verify, "verify", "verify on and time left", "STAMP_PHASES=verify"),
        Edge(g_always, "finalize", "builder done, no verify", ""),
    ],
    "verify": [
        Edge(g_grace, "build", "soft limit, deliverable unfinished: extend once", "STAMP_SOFT_GRACE_SEC"),
        Edge(g_fix, "fix", "gaps and can_start_fix_round(measured round)", "STAMP_MAX_FIX_ROUNDS"),
        Edge(g_always, "finalize", "PASS, or no time for another round", ""),
    ],
    "fix": [
        Edge(g_grace, "build", "soft limit, deliverable unfinished: extend once", "STAMP_SOFT_GRACE_SEC"),
        Edge(g_time_cut, "finalize", "T - margin reached", "STAMP_FINISH_MARGIN_SEC"),
        Edge(g_ledger, "recompute", "ledger on: recompute checks", "STAMP_PHASES=ledger"),
        Edge(g_verify, "verify", "verify on and time left", "STAMP_PHASES=verify"),
        Edge(g_always, "finalize", "no verify", ""),
    ],
    "finalize": [Edge(g_always, "done", "always", "")],
}


def graph_edges() -> list[tuple[str, str, str, str]]:
  """`(src, dst, label, knob)` for every edge, in priority order (for `tools/figures.py`)."""
  return [(src, e.dst, e.label, e.knob) for src, edges in GRAPH.items() for e in edges]


def next_node(node: str, state: State) -> str:
  """The destination of the first edge out of `node` whose guard holds."""
  for edge in GRAPH[node]:
    if edge.guard(state):
      return edge.dst
  raise RuntimeError(f"no edge out of {node!r} applies")


def kind_shares(cfg: Config, kind: str) -> dict[str, float]:
  """Time shares for `kind`: geometry shortens Plan and extends Build unless the config overrides them."""
  shares = {"plan": cfg.share_plan, "skeleton_by": cfg.share_skeleton_by, "build_until": cfg.share_build_until,
            "verify": cfg.share_verify}
  if kind == "geometry":
    defaults = Config()
    if cfg.share_plan == defaults.share_plan:
      shares["plan"] = GEOMETRY_SHARES["plan"]
    if cfg.share_build_until == defaults.share_build_until:
      shares["build_until"] = GEOMETRY_SHARES["build_until"]
  return shares


def _missing(report: Any) -> list[str]:
  """The non-ok deliverables of a failed acceptance; `incomplete` and `placeholder` ones say what is missing."""
  if report is None or getattr(report, "ok", True):
    return []
  return [f"{p} ({s}: {d})" if s in ("incomplete", "placeholder", "partial") else p
          for p, s, d in (getattr(report, "items", None) or []) if s != "ok"] or ["(see acceptance report)"]


def only_incomplete(report: Any) -> bool:
  """True when every non-ok deliverable exists and opens (`incomplete` register or `placeholder` content)."""
  bad = [s for _, s, _ in (getattr(report, "items", None) or []) if s != "ok"]
  return bool(bad) and all(s in PRESENT for s in bad)


def only_register_ids(report: Any) -> bool:
  """True when missing register IDs are the only thing wrong: the check is advisory, so it must not loop."""
  bad = [s for _, s, _ in (getattr(report, "items", None) or []) if s != "ok"]
  return bool(bad) and all(s == "incomplete" for s in bad)


def unfinished(report: Any) -> list[str]:
  """What code alone knows to be unfinished; a model verifier could only repeat it."""
  return [] if only_register_ids(report) else _missing(report)


def deliverables_exist(report: Any) -> bool:
  """True when the acceptance report is ok, or lists only deliverables that exist (perhaps unfinished)."""
  return report is not None and (bool(getattr(report, "ok", False)) or only_incomplete(report))
