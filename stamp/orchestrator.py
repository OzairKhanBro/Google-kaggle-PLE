"""Phase state graph for one task (spec 3.1, rev 2026-12-03).

    recon -> plan -> skeleton -> build <-> recompute -> verify <-> fix -> finalize -> done

`GRAPH` (defined in `stamp.graph`, re-exported here) maps each node to its
out-edges `Edge(guard, dst, label, knob)`; the first edge whose guard holds
is taken, so the order inside a list is the priority. Every optional edge is gated by one env knob (`STAMP_PHASES`,
`STAMP_MAX_FIX_ROUNDS`, ...), which makes `configs/*.env` literal edge toggles
and lets `tools/figures.py` draw the graph from `graph_edges()`.

`run(session, ...)` walks the graph and leaves the summary in
`session.final_message`; `serve.solve` returns that to taskbridge, which
sends `done`. Keyword arguments inject the recon probe, workspace and
toolkit shipping (A6), the acceptance gates, snapshot and LLM verifier (A7)
and the model adapter; when omitted they are imported lazily and, if absent,
replaced by fallbacks (deliverables parsed from the instruction, an
`exec`-based existence check, "verification unknown").

Task kind (`Briefing.kind`, A6) changes the walk without changing the graph:
`world` tasks snapshot the deliverable roots at recon and use the snapshot
diff (`verify.world_acceptance`) wherever `blind`/`geometry` tasks use the
file gate; `geometry` tasks get `share_plan=0.05, share_build_until=0.65`
unless the config overrides them.

Hard rules live here, not in prompts:

- skeleton gate: if no deliverable exists at `cfg.share_skeleton_gate` of
  the time, the next builder turn is `SKELETON_DIRECTIVE`;
- a builder "done" is accepted only after the deliverables exist and the
  verifier returns PASS, or when no time is left for another round;
- a Fix+Verify round starts only while `Budget.can_start_fix_round(last
  measured round)` holds;
- T is the soft limit `cfg.max_total_sec` (1 h), capped by the task timeout.
  When it arrives with a deliverable missing or unfinished, the run is extended
  once by `cfg.soft_grace_sec` to finish the files;
- past `cfg.max_cost_usd` the builder is told to finish and no new round starts;
- deliverables are copied aside before a Fix round, and a file the round broke
  is put back;
- every phase deadline is capped at `Budget.final_deadline` (T - margin);
  Finalize is deterministic (acceptance, `pkill -f /tmp/stamp`, summary);
- `session.final_message` is refreshed after every node, and on
  `Cancelled` the run returns at once so taskbridge sends `done`.
"""

from __future__ import annotations

import asyncio
import dataclasses
import importlib
import inspect
import os
import posixpath
import re
import tempfile
import time
from types import SimpleNamespace
from typing import Any, Callable

from stamp import prompts, taskbridge
from stamp.agent import Agent
from stamp.budget import Budget
from stamp.config import Config
from stamp.context import History
from stamp.graph import (  # noqa: F401  (GRAPH, Edge, Guard, State, graph_edges re-exported for figures/tests)
    GRAPH, MIN_VERIFY_SEC, Edge, Guard, State, _missing, deliverables_exist, g_done_rejected, g_fix, g_flips_to_builder, g_skeleton_gate,
    graph_edges, kind_shares, next_node, only_register_ids, unfinished,
)
from stamp.ledger import Ledger
from stamp.llm import LLM
from stamp.tools import Toolbox, ToolResult

DEFAULT_TOTAL_SEC = 3600.0
BUILD_PHASES = {"skeleton", "build", "fix"}
MIN_FIX_SEC = 120.0
EARLIER_SUMMARY = "\n\nEarlier summary (where the two differ, the text above is current):\n"
MIN_GRACE_SEC = 120.0  # a shorter extension is not worth a builder turn
GRACE_FROM_SHARE = 0.25  # the extension is for runs that used up their time, not for a builder that gave up early
SUMMARY_CHARS = 12000
KEEP_DIR = "/tmp/stamp-keep"  # task-container copies of the deliverables, taken before a Fix round
KEEP_MAX_MB = 200
READER_SEC = 300.0
READER_CHARS = 2500
WRITE_TOOLS = ("write_file", "edit_file", "push")
CODE_TOOLS = ("bash", "python", "hpython")
READ_TOOLS = ("read_file", "view_image", "doc_find", "doc_neighbors", "clause_find", "playbook", "read_docs")
READS_AFTER_DIRECTIVE = 2  # the builder went on reading for 20 minutes when it was only asked to stop
DELIVERABLE_EXT = (".zip", ".xlsx", ".docx", ".md", ".py", ".ifc", ".csv", ".json", ".pdf", ".dxf", ".txt")
_ABS_PATH = re.compile(r"(?<![\w/])(/[\w][\w.\-]*(?:/[\w.\-]+)+)")
_REL_PATH = re.compile(r"(?<![\w/])(output/[\w.\-/]+)")


@dataclasses.dataclass
class Briefing:
  """Minimal stand-in for `stamp.recon.Briefing` when recon is unavailable."""

  deliverables: list[str]
  python: str = "unknown"
  packages: dict[str, str] = dataclasses.field(default_factory=dict)
  has_pip: bool = False
  tree: list[Any] = dataclasses.field(default_factory=list)
  mcp_index: Any = None
  total_mb: float = 0.0
  vision_ok: bool = True
  kind: str = "blind"

  def markdown(self) -> str:
    return "## Briefing\n(no container probe; deliverable paths parsed from the instruction)\n" + \
        "Deliverables:\n" + prompts.bullet(self.deliverables)


@dataclasses.dataclass
class Run:
  """What the run did; returned for tests and logs."""

  phases: list[str] = dataclasses.field(default_factory=list)  # phases that did work (LLM/recon/finalize)
  path: list[str] = dataclasses.field(default_factory=list)  # every graph node visited, in order
  deliverables: list[str] = dataclasses.field(default_factory=list)
  briefing: Any = None
  kind: str = "blind"
  shares: dict[str, float] = dataclasses.field(default_factory=dict)
  ledger: Ledger | None = None
  plan: str = ""
  build_text: str = ""
  verify_passed: bool | None = None
  gaps: list[str] = dataclasses.field(default_factory=list)
  fix_rounds: int = 0
  done_rejections: int = 0
  incomplete_rejections: int = 0  # done rejections for missing register IDs only (plan 07 T1; at most one)
  skeleton_directive_sent: bool = False
  acceptance: Any = None
  caveats: list[str] = dataclasses.field(default_factory=list)
  cancelled: bool = False
  error: str = ""


# --- helpers for injection -----------------------------------------------------------------------


def _sculta_card() -> str:
  """`sculta spec` output (harness-side binary), or "" when Sculta is unavailable or fails."""
  try:
    from toolkit.engcalc import sculta  # pylint: disable=import-outside-toplevel

    return sculta.spec_text()
  except Exception:  # pylint: disable=broad-except
    return ""


def parse_deliverables(instruction: str) -> list[str]:
  """Fallback deliverable extraction: absolute and `output/` paths with a file extension."""
  found: list[str] = []
  for match in list(_ABS_PATH.finditer(instruction)) + list(_REL_PATH.finditer(instruction)):
    path = match.group(1).rstrip(".,;:)")
    if path.lower().endswith(DELIVERABLE_EXT) and path not in found:
      found.append(path)
  return found


def _call(fn: Callable[..., Any], *args: Any, **optional: Any) -> Any:
  """Calls `fn(*args)` plus those of `optional` its signature accepts."""
  try:
    params = inspect.signature(fn).parameters
  except (TypeError, ValueError):
    params = {}
  accepted = {k: v for k, v in optional.items() if k in params} if params else {}
  return fn(*args, **accepted)


def _import(module: str, name: str) -> Any:
  try:
    return getattr(importlib.import_module(module), name)
  except (ImportError, AttributeError):
    return None


class _GatedLLM:
  """Wraps the model adapter so the orchestrator can act between builder turns.

  Before each builder call it (1) raises `Cancelled` once the session is
  cancelled, so the loop ends instead of calling the model again, and (2)
  asks `gate()` for a harness message to append (the skeleton directive).
  """

  def __init__(self, inner: Any, session: Any, gate: Callable[[], Any]):
    self.inner, self.session, self.gate = inner, session, gate

  async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], **kw: Any) -> Any:
    cancelled = getattr(self.session, "cancelled", None)
    if cancelled is not None and cancelled.is_set():
      raise taskbridge.Cancelled()
    if kw.get("phase") in BUILD_PHASES:
      extra = await self.gate()
      if extra:
        messages.append({"role": "user", "content": extra})
    return await self.inner.chat(messages, tools, **kw)

  def __getattr__(self, name: str) -> Any:
    return getattr(self.inner, name)


class _Toolbox(Toolbox):
  """Toolbox that counts writes touching a deliverable (feeds the recompute edge)."""

  def __init__(self, session: Any, cfg: Any, ws: Any, state: State):
    super().__init__(session, cfg, ws)
    self.graph_state = state

  async def call(self, name: str, args: Any, deadline: float) -> Any:
    if self.graph_state.reads_left is not None:
      if name in WRITE_TOOLS or name in ("python", "hpython"):
        self.graph_state.reads_left = None
      elif name in READ_TOOLS:
        if self.graph_state.reads_left <= 0:
          return self._trace(name, args, ToolResult(prompts.READS_OFF))
        self.graph_state.reads_left -= 1
    result = self._trace(name, args, await super().call(name, args, deadline))
    if not result.text.startswith("error:") and _touches_deliverable(
        name, args, self.graph_state.run.deliverables, self.graph_state.kind):
      self.graph_state.writes_since_recompute += 1
    return result


  def _trace(self, name: str, args: Any, result: Any) -> Any:
    """Appends the call to `<out_dir>/trace.log`, so a run can be followed while it is going on."""
    try:
      os.makedirs(self.out_dir, exist_ok=True)
      with open(os.path.join(self.out_dir, "trace.log"), "a", encoding="utf-8", errors="replace") as fh:
        fh.write(f"--- {time.strftime('%H:%M:%S')} {name} {str(args)[:6000]}\n{result.text[:1500]}\n")
    except OSError:
      pass
    return result


def _touches_deliverable(name: str, args: Any, deliverables: list[str], kind: str) -> bool:
  args = args if isinstance(args, dict) else {}
  if name in WRITE_TOOLS:
    path = str(args.get("path") or "")
    if kind == "world":
      return True
    return any(_same_target(path, d) for d in deliverables)
  if name in CODE_TOOLS:
    text = str(args.get("command") or args.get("code") or "")
    names = {posixpath.basename(d.rstrip("/")) for d in deliverables}
    return any(n and n in text for n in names)
  return False


def _same_target(path: str, deliverable: str) -> bool:
  if not path or not deliverable:
    return False
  root = deliverable.rstrip("/")
  if deliverable.endswith("/") or not posixpath.splitext(root)[1]:
    return path == root or path.startswith(root + "/") or root.endswith("/" + path.strip("/"))
  return path == deliverable or posixpath.basename(path) == posixpath.basename(deliverable)


class Orchestrator:
  """State for one task run; `run()` below is the module entry point."""

  def __init__(self, session: Any, cfg: Config, *, recon: Any, acceptance: Any, verifier: Any,
               llm: Any, clock: Callable[[], float] | None, workspace: Any = None, ship: Any = None,
               world_acceptance: Any = None, snapshot: Any = None):
    self.session, self.cfg = session, cfg
    self.clock: Callable[[], float] = clock or time.monotonic
    self.enabled = cfg.phase_set()
    self.recon = recon if recon is not None else _import("stamp.recon", "probe")
    self.workspace_cls = workspace if workspace is not None else _import("stamp.workspace", "Workspace")
    self.ship = ship if ship is not None else _import("stamp.inject", "ship")
    self.acceptance = acceptance if acceptance is not None else _import("stamp.verify", "acceptance")
    self.world_acceptance = world_acceptance if world_acceptance is not None else _import("stamp.verify",
                                                                                          "world_acceptance")
    self.snapshot = snapshot if snapshot is not None else _import("stamp.verify", "snapshot")
    self.verifier = verifier if verifier is not None else _import("stamp.verify", "verifier")
    self.llm = llm if llm is not None else LLM(cfg, session)
    self.budget = Budget(_total_sec(session, cap=cfg.max_total_sec), cfg=cfg, clock=self.clock,
                         hard_sec=_total_sec(session))
    self.state = Run()
    self.ledger = Ledger(os.path.join(cfg.out_dir, "ledger.json"))
    self.state.ledger = self.ledger
    self.st = State(self.budget, self.ledger, "blind", None, None, cfg, self.state, set(self.enabled),
                    kind_shares(cfg, "blind"), self.verifier is not None)
    self.ws: Any = None
    self.toolbox: Toolbox | None = None
    self.snapshot_before: dict[str, Any] | None = None
    self.notes: list[str] = []
    self.histories: list[History] = []
    self.caveats = self.state.caveats
    self.gate_checked = False
    self.cost_warned = False
    self.graced = False
    self.kept: dict[int, str] | None = None  # deliverable index -> acceptance status when it was copied aside
    self.builder: Agent | None = None
    self.last_flips: list[str] = []
    self.pending: str | None = None  # next harness message for the builder
    self.verified_hashes: dict[int, str] | None = None  # deliverable digests the verifier saw (plan 07 T6)
    self.nodes: dict[str, Callable[[], Any]] = {
        "recon": self._recon, "plan": self._plan, "skeleton": self._skeleton, "build": self._build,
        "recompute": self._recompute, "verify": self._verify, "fix": self._fix, "finalize": self._finalize,
    }

  # --- entry ------------------------------------------------------------------------

  async def run(self) -> Run:
    self.session.final_message = "Task started; no deliverable written yet."
    try:
      await self._walk()
    except taskbridge.Cancelled:
      self.state.cancelled = True
      self.caveats.append("the run was cancelled before it finished")
      self._refresh("cancelled")
      return self.state
    except asyncio.CancelledError:
      self.state.cancelled = True
      self._refresh("cancelled")
      raise
    except Exception as exc:  # pylint: disable=broad-except
      self.state.error = f"{type(exc).__name__}: {str(exc)[:500]}"
      self.caveats.append(f"harness error: {self.state.error}")
      self._refresh("error")
      await self._log(f"harness error: {self.state.error}")
      try:
        if "finalize" not in self.state.path:
          await self._finalize()
      except taskbridge.Cancelled:
        self.state.cancelled = True
      self._refresh("error")
    return self.state

  async def _walk(self) -> None:
    node = "recon"
    while node != "done":
      self.state.path.append(node)
      await self.nodes[node]()
      self.st.over_cost = self._over_cost()
      self.st.grace_ready = False
      self.st.grace_ready = next_node(node, self.st) == "finalize" and await self._grace_ready()
      target = next_node(node, self.st)
      if self.st.grace_ready:
        await self._start_grace()
      elif node == "recompute" and target == "build":
        self.st.feedback_rounds += 1
      node = target
    self.state.path.append("done")

  # --- soft limits -------------------------------------------------------------------

  async def _grace_ready(self) -> bool:
    """True once: the run is about to finalize near the soft limit, a deliverable is unfinished, the task has time left."""
    if (self.graced or self.budget.left_sec() > GRACE_FROM_SHARE * self.budget.total
        or self.cfg.soft_grace_sec <= 0 or self.budget.hard_end - self.budget.end < MIN_GRACE_SEC):
      return False
    report = await self._acceptance()
    if report is None or report.ok:
      return False
    self.st.acceptance = self.state.acceptance = report
    return True

  async def _start_grace(self) -> None:
    self.graced, self.st.grace_ready = True, False
    self.gate_checked = True  # the grace message already names the files
    granted = self.budget.extend(self.cfg.soft_grace_sec)
    self.st.fix_started_at = None
    self.pending = prompts.render(prompts.GRACE, missing=prompts.bullet(_missing(self.st.acceptance)),
                                  minutes=max(1, int(granted // 60)))
    self.caveats.append(f"the {int(self.budget.total // 60)}-minute plan was extended by {int(granted // 60)} minutes "
                        "to finish the deliverables")
    await self._log(f"soft limit reached with unfinished deliverables; extended by {granted:.0f}s")

  def _over_cost(self) -> bool:
    cap = float(self.cfg.max_cost_usd or 0)
    return cap > 0 and float(getattr(self.llm, "cost_usd", 0.0) or 0.0) >= cap

  # --- node: recon -------------------------------------------------------------------

  async def _recon(self) -> None:
    cfg, session = self.cfg, self.session
    briefing = None
    if "recon" in self.enabled and self.recon is not None:
      self.state.phases.append("recon")
      try:
        briefing = await asyncio.wait_for(
            _call(self.recon, session, getattr(session, "task", None), llm=self.llm, cfg=cfg,
                  workspace=None if cfg.recon_only else self.workspace_cls,
                  ship=None if cfg.recon_only else self.ship),
            timeout=min(cfg.recon_timeout_sec, max(1, self.budget.left_sec() - self.budget.margin_sec - 60)))
      except taskbridge.Cancelled:
        raise
      except Exception as exc:  # pylint: disable=broad-except
        await self._log(f"recon failed; using the instruction only: {type(exc).__name__}: {str(exc)[:300]}")
    if briefing is None:
      from stamp.recon import classify_kind

      listed = parse_deliverables(session.instruction)
      briefing = Briefing(listed)
      briefing.kind = classify_kind(session.instruction, listed, getattr(session, "mcp_servers", None))
    deliverables = list(getattr(briefing, "deliverables", None) or []) or parse_deliverables(session.instruction)
    self.state.briefing, self.state.deliverables = briefing, deliverables
    kind = str(getattr(briefing, "kind", "") or "blind")
    self.state.kind = self.st.kind = kind if kind in ("blind", "world", "geometry") else "blind"
    self.state.shares = self.st.shares = kind_shares(cfg, self.st.kind)
    if getattr(briefing, "vision_ok", True) is False:
      cfg.vision_ok = False
    self.ws = getattr(briefing, "workspace", None)
    cfg.site_dir = getattr(briefing, "site_dir", "") or cfg.site_dir
    self._setup_tools()
    if self.st.kind == "world":
      await self._take_snapshot(deliverables)
    if cfg.recon_only or cfg.briefing_log:
      await self._log(briefing_block(briefing))
    if cfg.recon_only:
      _write(os.path.join(cfg.out_dir, "briefing.md"), _md(briefing))
      self.session.final_message = "Recon only (no model call).\n\n" + _md(briefing)
      return
    self._refresh("recon")

  async def _take_snapshot(self, roots: list[str]) -> None:
    if self.snapshot is None:
      self.caveats.append("world task without a snapshot function; falling back to the file gate")
      return
    try:
      self.snapshot_before = await self.snapshot(self.session, roots)
    except taskbridge.Cancelled:
      raise
    except Exception as exc:  # pylint: disable=broad-except
      self.snapshot_before = {}
      await self._log(f"snapshot failed: {type(exc).__name__}: {str(exc)[:300]}")

  # --- tools and histories ---------------------------------------------------------------

  def _setup_tools(self) -> None:
    self.toolbox = _Toolbox(self.session, self.cfg, self.ws, self.st)
    self.toolbox.in_prompt = set(getattr(self.state.briefing, "sources", None) or ())
    hooks: dict[str, Callable[..., Any]] = {"note": self._note}
    if self.cfg.readers:
      hooks["read_docs"] = self._read_docs
    if "ledger" in self.enabled:
      hooks["ledger"] = lambda row: self.ledger.apply(**row)
      self.ledger.listeners.append(self._ledger_changed)
    self.toolbox.hooks.update(hooks)

  async def _read_docs(self, tasks: list[dict[str, Any]], deadline: float) -> str:
    """Answers each `{question, paths}` with its own read-only agent and history, all at the same time."""
    until = min(deadline - 30, time.monotonic() + READER_SEC)

    async def read(task: dict[str, Any]) -> str:
      paths = [str(p) for p in task.get("paths") or []] if isinstance(task.get("paths"), list) else []
      agent = Agent(self.llm, self.toolbox, self.cfg, self.session, History(self.cfg))
      user = prompts.render(prompts.READER, question=task["question"], paths=prompts.bullet(paths))
      try:
        text = await agent.run(self._system(), user, role="reader", effort="low", deadline=until, phase="read",
                               wrap_up=prompts.READER_WRAP_UP)
      except (taskbridge.Cancelled, asyncio.CancelledError):
        raise
      except Exception as exc:  # pylint: disable=broad-except
        text = f"error: the reader failed: {type(exc).__name__}: {str(exc)[:200]}"
      return f"### {str(task['question'])[:200]}\n{(text or 'no answer in the time available')[:READER_CHARS]}"

    return "\n\n".join(await asyncio.gather(*(read(t) for t in tasks)))

  def _note(self, text: str) -> str:
    self.notes.append(text)
    return f"noted ({len(self.notes)} notes)"

  def _ledger_changed(self) -> None:
    text = self.ledger.summary_md()
    for h in self.histories:
      h.ledger_text = text

  def _history(self) -> History:
    h = History(self.cfg)
    h.notes = self.notes
    h.ledger_text = self.ledger.summary_md()
    self.histories.append(h)
    return h

  def _system(self) -> str:
    return prompts.render(
        prompts.SYSTEM_BASE, workdir=self.session.workdir, time_total_min=int(self.budget.total // 60),
        deliverables=prompts.bullet(self.state.deliverables))

  def _playbook_index(self) -> str:
    from stamp.tools import PLAYBOOK_DIR  # local: keeps the module list short

    index = PLAYBOOK_DIR / "INDEX.md"
    try:
      text = index.read_text(encoding="utf-8")
    except OSError:
      text = "(no playbooks shipped)"
    if self.st.kind == "geometry":  # [rev2] B3c: the Sculta language card (~485 tokens) for 3-D work
      card = _sculta_card()
      if card:
        text += ("\n\n## Sculta geometry kernel (3-D solids; `sculta` CLI in bash, `toolkit.engcalc.sculta` in python; "
                 "playbook `3d-modeling-sculta`; `bob` only for photoreal renders or animation, never for clearances: "
                 "playbook `3d-rendering-bob`)\n" + card)
    return text

  def _agent(self, history: History) -> Agent:
    llm = _GatedLLM(self.llm, self.session, self._gate)
    return Agent(llm, self.toolbox, self.cfg, self.session, history)

  # --- node: plan -----------------------------------------------------------------------

  async def _plan(self) -> None:
    self.state.phases.append("plan")
    agent = self._agent(self._history())
    deadline = self.budget.deadline_in(self.budget.phase_len(self.st.shares["plan"]))
    user = prompts.render(
        prompts.PLANNER, minutes=max(1, int(self.budget.phase_len(self.st.shares["plan"]) // 60)), briefing=_md(self.state.briefing), playbooks=self._playbook_index(),
        deliverables=prompts.bullet(self.state.deliverables), instruction=self.session.instruction)
    text = await agent.run(
        self._system(), user, role="ro", effort=self.cfg.effort_plan,
        deadline=deadline, phase="plan", wrap_up=prompts.PLANNER_WRAP_UP)
    added = self.ledger.add_lines(text)
    if added:
      await self._log(f"ledger: {added} rows taken from the plan text")
    self.ledger.lock()
    self.state.plan = text or "(the planner produced no plan)"
    _write(os.path.join(self.cfg.out_dir, "plan.md"), self.state.plan)
    self._refresh("plan")

  # --- nodes: skeleton, build, fix (one builder conversation) ------------------------------

  async def _gate(self) -> str | None:
    """Between builder turns: the cost notice, then the skeleton gate (once, at `share_skeleton_gate` elapsed)."""
    if not self.cost_warned and self._over_cost():
      self.cost_warned = True
      self.caveats.append(f"the cost budget of ${self.cfg.max_cost_usd:g} was reached")
      return prompts.COST_LIMIT
    if self.gate_checked or not g_skeleton_gate(self.st):
      return None
    if self.budget.elapsed_frac() < self.cfg.share_skeleton_gate:
      return None
    self.gate_checked = True
    report = await self._acceptance()
    if report is None or deliverables_exist(report):
      return None
    self.state.skeleton_directive_sent = True
    self.st.reads_left = READS_AFTER_DIRECTIVE
    await self._log("skeleton gate: no deliverable yet; directive injected")
    return prompts.render(prompts.SKELETON_DIRECTIVE, deliverables=prompts.bullet(self.state.deliverables))

  def _long_deadline(self) -> float:
    """The latest end of a builder turn while the package is unfinished: all the time but one verification."""
    if self.graced:
      return self.budget.final_deadline
    verify_len = max(MIN_VERIFY_SEC, self.budget.phase_len(self.st.shares["verify"]))
    return max(self.budget.final_deadline - verify_len, self.budget.deadline_in(MIN_FIX_SEC))

  async def _build_turn(self, user: str | None, resume: bool = False) -> None:
    """One builder turn. `share_build_until` ends it only when the package is finished by then.

    On a slow model the fixed end cut a file that had been 7 minutes in the writing, with nothing delivered.
    """
    soft = self.budget.phase_deadline(self.st.shares["build_until"])
    if not self.graced and self.clock() < soft:
      await self._builder_turn("build", user, self._long_deadline(), resume=resume, pause_at=soft)
      if not self.builder.paused:
        return
      if self.clock() < soft:  # the repeated-error breaker ended the turn, not the clock
        self.builder.paused, self.st.builder_done = False, True
        await self._checked()
        return
      report = await self._checked()
      if report is None or not unfinished(report):
        await self._builder_turn("build", prompts.BUILD_TIME_UP, self.budget.deadline_in(MIN_FIX_SEC))
        return
      await self._log("build time is over with unfinished deliverables; the builder goes on")
      user, resume = None, True
    late = self.graced or resume or bool(unfinished(self.st.acceptance))
    await self._builder_turn("build", user, self._long_deadline() if late else self.budget.deadline_in(MIN_FIX_SEC), resume=resume)

  async def _skeleton(self) -> None:
    """Start the builder and yield once a deliverable is written or the skeleton window ends."""
    cutoff = self.budget.phase_deadline(self.st.shares["skeleton_by"])
    await self._builder_turn("build", self._builder_prompt(), self._long_deadline(),
                             pause_at=cutoff,
                             pause_when=lambda: self.st.writes_since_recompute > 0 or self.clock() >= cutoff)

  async def _build(self) -> None:
    """Continues the builder: starts it, answers a rejected "done", or feeds back recompute flips."""
    if self.graced and self.pending:
      user, self.pending = self.pending, None
      if self.builder is None:
        user = self._builder_prompt() + "\n\n" + user
    elif self.builder is None:
      user = self._builder_prompt()
    elif self.builder.paused:
      await self._build_turn(None, resume=True)
      return
    elif g_done_rejected(self.st):
      self.state.done_rejections += 1
      if only_register_ids(self.st.acceptance):
        self.state.incomplete_rejections += 1
      user = prompts.render(prompts.NOT_DONE, missing=prompts.bullet(_missing(self.st.acceptance)))
    elif self.pending:
      user, self.pending = self.pending, None
    else:
      return  # nothing to say: the builder is done (edges decide what follows)
    await self._build_turn(user)

  async def _fix(self) -> None:
    state, cfg = self.state, self.cfg
    state.fix_rounds += 1
    self.st.fix_started_at = self.clock()
    await self._keep_deliverables()
    gaps = self.st.verify_result
    user = prompts.render(
        prompts.FIX_ROUND, round=state.fix_rounds, max_rounds=cfg.max_fix_rounds,
        gaps="\n".join(getattr(gaps, "items", None) or []),
        flips=("Ledger checks recomputed; status changes: " + "; ".join(self.last_flips)) if self.last_flips else "")
    available = self.budget.final_deadline - self.clock()
    verify_len = max(MIN_VERIFY_SEC, min(available - 60, self.budget.phase_len(self.st.shares["verify"])))
    deadline = self.budget.final_deadline - verify_len
    await self._builder_turn("fix", user, deadline)

  async def _builder_turn(self, phase: str, user: str | None, deadline: float, *, resume: bool = False,
                          **pause: Any) -> None:
    if self.builder is None:
      self.builder = self._agent(self._history())
    if not resume:
      self.state.phases.append(phase)
      self.st.writes_since_recompute = 0
    self.toolbox.publish = list(self.state.deliverables)
    try:
      text = await self.builder.run(
          self._system(), user, role="rw", effort=self.cfg.effort_build, deadline=deadline, phase="build", **pause)
    finally:
      self.toolbox.publish = None  # planner and verifier must not change the task
    if text:
      self.state.build_text = _merge_summary(self.state.build_text, text)
    self.st.builder_done = not self.builder.paused
    self._refresh(phase)
    if not self.builder.paused and not self.st.time_cut() and ({"ledger", "verify"} & self.enabled):
      await self._checked()
      await self._restore_broken()

  async def _checked(self) -> Any:
    """Repairs the zips and refreshes the acceptance report."""
    repair = _import("stamp.verify", "repair_zips")
    if repair is not None and self.st.kind != "world":
      for line in await repair(self.session, self.state.deliverables):
        await self._log(line)
    self.st.acceptance = self.state.acceptance = await self._acceptance()
    return self.st.acceptance

  async def _keep_deliverables(self) -> None:
    """Copies the file deliverables aside in the task container before a Fix round."""
    from stamp.tools import sq  # local: avoids a second tools import at module level

    self.kept = None
    report = self.state.acceptance
    if self.st.kind == "world" or report is None or not self.state.deliverables:
      return
    status = {p: s for p, s, _ in (getattr(report, "items", None) or [])}
    paths = {n: _abs(p, self.session.workdir) for n, p in enumerate(self.state.deliverables) if status.get(p) == "ok"}
    if not paths:
      return
    listed = " ".join(sq(p) for p in paths.values())
    copies = " && ".join(f"cp -a {sq(p)} {KEEP_DIR}/{n}" for n, p in paths.items())
    cmd = (f"rm -rf {KEEP_DIR}; [ \"$(du -cm {listed} | tail -1 | cut -f1)\" -le {KEEP_MAX_MB} ] && mkdir -p {KEEP_DIR} "
           f"&& {copies} && echo STAMP_KEPT")
    try:
      result = await self.session.exec(cmd, timeout_sec=120)
    except taskbridge.Cancelled:
      raise
    except Exception as exc:  # pylint: disable=broad-except
      await self._log(f"could not copy the deliverables aside: {type(exc).__name__}: {str(exc)[:200]}")
      return
    if "STAMP_KEPT" in str(result.get("output") or ""):
      self.kept = {n: "ok" for n in paths}

  async def _restore_broken(self) -> None:
    """Puts back each deliverable that was ok before the Fix round and is not now, then re-checks."""
    from stamp.tools import sq  # local: avoids a second tools import at module level

    if not self.kept or self.state.acceptance is None:
      return
    status = {p: s for p, s, _ in (getattr(self.state.acceptance, "items", None) or [])}
    broken = [n for n in self.kept if status.get(self.state.deliverables[n], "ok") != "ok"]
    if not broken:
      return
    self.kept = {n: s for n, s in self.kept.items() if n not in broken}  # restore a file at most once per round
    names = [self.state.deliverables[n] for n in broken]
    full = {n: _abs(self.state.deliverables[n], self.session.workdir) for n in broken}
    try:
      await self.session.exec("; ".join(f"[ -e {KEEP_DIR}/{n} ] && rm -rf {sq(p)} && cp -a {KEEP_DIR}/{n} {sq(p)}"
                                        for n, p in full.items()), timeout_sec=120)
    except taskbridge.Cancelled:
      raise
    except Exception as exc:  # pylint: disable=broad-except
      await self._log(f"could not restore {names}: {type(exc).__name__}: {str(exc)[:200]}")
      return
    self.caveats.append("a fix round damaged these files, so the version from before it was restored: " + ", ".join(names))
    await self._log(f"fix round broke {names}; restored the earlier version")
    self.st.acceptance = self.state.acceptance = await self._acceptance()

  def _builder_prompt(self) -> str:
    return prompts.render(
        prompts.BUILDER, briefing=_md(self.state.briefing), plan=self.state.plan or "(no planning phase)",
        ledger=self.ledger.summary_md() or "(empty; add rows as you find requirements)",
        playbooks=self._playbook_index(), deliverables=prompts.bullet(self.state.deliverables),
        instruction=self.session.instruction)

  # --- node: recompute (deterministic) --------------------------------------------------------

  async def _recompute(self) -> None:
    verify_len = self.budget.phase_len(self.st.shares["verify"])
    flips = await self.ledger.recompute(self.toolbox, deadline=self.budget.deadline_in(verify_len / 2))
    self.last_flips = flips
    self.st.new_violations = any(f.endswith("-> violated") for f in flips)
    if g_flips_to_builder(self.st):  # the edge the walk will take next: prepare the builder's message
      self.pending = prompts.render(prompts.LEDGER_FLIPS, flips=prompts.bullet(flips))
    else:
      self.pending = None
    self._refresh("recompute")

  # --- node: verify --------------------------------------------------------------------------

  async def _verify(self) -> None:
    self.state.phases.append("verify")
    self.st.reads_left = None
    deadline = self.budget.deadline_in(self.budget.phase_len(self.st.shares["verify"]))
    agent = self._agent(self._history())
    gaps = None
    if self.st.kind != "world":
      self.verified_hashes = await self._hash_deliverables()
      stage = _import("stamp.verify", "stage")
      if stage is not None and self.ws is not None and self.state.acceptance is not None:
        self.state.acceptance.staged = await stage(self.ws, self.state.deliverables)
    try:
      missing = unfinished(self.state.acceptance) if self.st.kind != "world" else []
      if missing:
        # nothing to verify yet: the deterministic list is the verdict, and the time goes to the builder
        await self._log("verify: deliverables are missing or unfinished; going straight back to the builder")
        gaps = SimpleNamespace(passed=False, items=[f"{n}. not delivered or unfinished: {m}" for n, m in enumerate(missing, 1)])
      else:
        gaps = await _call(self.verifier, agent, self.state.briefing, self.ledger, self.state.deliverables, deadline,
                           acceptance_report=self.state.acceptance)
    except taskbridge.Cancelled:
      raise
    except Exception as exc:  # pylint: disable=broad-except
      await self._log(f"verifier failed: {type(exc).__name__}: {str(exc)[:300]}")
    if self.st.fix_started_at is not None:
      self.budget.record_round(self.clock() - self.st.fix_started_at)
      self.st.fix_started_at = None
    self.st.verify_result = gaps
    if gaps is None:  # an earlier round's verdict is about an earlier version
      self.state.verify_passed, self.state.gaps = None, []
      self.caveats.append("the last version was not verified: the verifier gave no usable verdict")
    if gaps is not None:
      self.state.verify_passed = bool(getattr(gaps, "passed", False))
      self.state.gaps = list(getattr(gaps, "items", None) or [])
      _write(os.path.join(self.cfg.out_dir, "gaps.md"),
             "PASS" if self.state.verify_passed else "\n".join(self.state.gaps))
      if not self.state.verify_passed and not g_fix(self.st):
        self.caveats.append(f"{len(self.state.gaps)} verifier gap(s) left open: no fix round possible")
    self._refresh("verify")

  # --- acceptance (A7 or fallback) --------------------------------------------------------------

  async def _acceptance(self) -> Any:
    """Deterministic deliverable check for the task kind; None when unknown."""
    deliverables = self.state.deliverables
    if self.st.kind == "world" and self.world_acceptance is not None and self.snapshot_before is not None:
      try:
        return await self.world_acceptance(self.session, self.state.briefing, self.snapshot_before,
                                           toolbox=self.toolbox)
      except taskbridge.Cancelled:
        raise
      except Exception as exc:  # pylint: disable=broad-except
        await self._log(f"world acceptance failed: {type(exc).__name__}: {str(exc)[:300]}")
    if not deliverables:
      return None
    if self.acceptance is not None:
      try:
        return await _call(self.acceptance, self.session, self.ws, deliverables, cfg=self.cfg,
                           required_ids=list(getattr(self.state.briefing, "required_ids", None) or ()),
                           required_files=list(getattr(self.state.briefing, "required_files", None) or ()),
                           ledger=self.ledger if "ledger" in self.enabled else None)
      except taskbridge.Cancelled:
        raise
      except Exception as exc:  # pylint: disable=broad-except
        await self._log(f"acceptance failed: {type(exc).__name__}: {str(exc)[:300]}")
    return await self._exists(deliverables)

  async def _exists(self, deliverables: list[str]) -> Any:
    from stamp.tools import sq  # local: avoids a second tools import at module level

    cmd = "; ".join(f"if [ -s {sq(_abs(p, self.session.workdir))} ]; then echo OK {sq(p)}; else echo MISSING {sq(p)}; fi"
                    for p in deliverables)
    try:
      result = await self.session.exec(cmd, timeout_sec=30)
    except taskbridge.Cancelled:
      raise
    except Exception as exc:
      await self._log(f"existence check failed: {type(exc).__name__}: {str(exc)[:220]}")
      return None
    items, ok = [], True
    for line in str(result.get("output") or "").splitlines():
      status, _, path = line.partition(" ")
      if status in ("OK", "MISSING") and path:
        items.append((path, "ok" if status == "OK" else "missing", ""))
        ok = ok and status == "OK"
    if len(items) != len(deliverables):
      return None
    return _Report(ok, items)

  # --- node: finalize ----------------------------------------------------------------------

  async def _finalize(self) -> None:
    self.state.phases.append("finalize")
    fixups = _import("stamp.verify", "finalize")
    if fixups is not None and self.state.deliverables and self.st.kind != "world":
      try:
        for line in await fixups(self.session, self.ws, self.state.deliverables) or []:
          await self._log(f"finalize: {line}")
      except taskbridge.Cancelled:
        raise
      except Exception as exc:  # pylint: disable=broad-except
        await self._log(f"finalize fixups failed: {type(exc).__name__}: {str(exc)[:300]}")
      await self._stale_pass_check()
    try:
      self._refresh("finalize")  # world acceptance reads the final message: refresh before the check
      self.st.acceptance = self.state.acceptance = await self._acceptance()
      await self._restore_broken()
    except taskbridge.Cancelled:
      raise
    try:
      await self.session.exec(f"rm -rf {KEEP_DIR}; "
                              "pkill -f '^python(3([.][0-9]+)?)? /tmp/stamp/' || true", timeout_sec=10)
    except taskbridge.Cancelled:
      raise
    except Exception:  # pylint: disable=broad-except
      pass
    self._refresh("finalize")

  async def _hash_deliverables(self) -> dict[int, str] | None:
    """`{index: "sha256 size"}` per deliverable from one exec (a directory: its sorted file digests);
    None when the exec fails."""
    from stamp.tools import sq  # local: avoids a second tools import at module level

    parts = [": __STAMP_HASH__"]
    for n, p in enumerate(self.state.deliverables):
      q = sq(_abs(p, self.session.workdir))
      parts.append(f"echo '@@{n}'; if [ -d {q} ]; then find {q} -type f -exec sha256sum {{}} + 2>/dev/null | sort; "
                   f"elif [ -f {q} ]; then sha256sum {q} | cut -c1-64; stat -c %s {q} 2>/dev/null || wc -c < {q}; "
                   f"else echo missing; fi")
    try:
      result = await self.session.exec("; ".join(parts), timeout_sec=120)
    except taskbridge.Cancelled:
      raise
    except Exception as exc:  # pylint: disable=broad-except
      await self._log(f"deliverable hash failed: {type(exc).__name__}: {str(exc)[:200]}")
      return None
    out: dict[int, list[str]] = {}
    cur: list[str] | None = None
    for line in str(result.get("output") or "").splitlines():
      m = re.fullmatch(r"@@(\d+)", line.strip())
      if m:
        cur = out.setdefault(int(m.group(1)), [])
      elif cur is not None and line.strip():
        cur.append(line.strip())
    return {n: " ".join(v) for n, v in out.items()} if out else None

  async def _stale_pass_check(self) -> None:
    """Drops a PASS whose deliverables the finalize fixups changed (plan 07 T6)."""
    if self.state.verify_passed is not True or not self.verified_hashes:
      return
    after = await self._hash_deliverables()
    if after is None:
      return
    changed = [p for n, p in enumerate(self.state.deliverables)
               if n in self.verified_hashes and self.verified_hashes.get(n) != after.get(n)]
    if changed:
      self.state.verify_passed = None
      self.caveats.append("deliverables changed after verification (finalize fixups): " + ", ".join(changed))

  # --- final message ---------------------------------------------------------------------------

  def _refresh(self, phase: str) -> None:
    """Rebuilds `session.final_message` from what is known after `phase`."""
    state, lines = self.state, []
    report = state.acceptance
    status = {p: (s, d) for p, s, d in (getattr(report, "items", None) or [])} if report is not None else {}
    lines.append("Deliverables:")
    if state.deliverables:
      for p in state.deliverables:
        s, d = status.get(p, ("unknown", ""))
        lines.append(f"- {p} ({s}{': ' + d if d else ''})")
    else:
      lines.append("- (see the summary below)")
    if self.ledger.rows:
      c = self.ledger.counts()
      lines.append(f"\nConstraints: {c['met']} met, {c['violated']} violated, {c['open']} open, {c['n/a']} n/a.")
      for row_id in self.ledger.violated_hard():
        row = self.ledger.get(row_id)
        lines.append(f"- VIOLATED hard constraint {row_id}: {row.requirement if row else ''} "
                     f"({row.evidence if row else ''})")
    if state.verify_passed is True:
      lines.append("\nIndependent verification: PASS.")
    elif state.verify_passed is False:
      lines.append("\nIndependent verification found open gaps:")
      lines.extend(f"- {g}" for g in state.gaps[:20])
    if state.build_text:
      lines.append("\nSummary:\n" + state.build_text[:SUMMARY_CHARS])
    elif state.plan:
      lines.append("\nPlan (build not finished):\n" + state.plan[:2000])
    caveats = list(self.caveats)
    if phase not in ("finalize", "cancelled", "error"):
      caveats.append(f"run still in progress at phase {phase!r}")
    if caveats:
      lines.append("\nCaveats:")
      lines.extend(f"- {c}" for c in caveats)
    self.session.final_message = "\n".join(lines)

  async def _log(self, text: str) -> None:
    try:
      await self.session.log(text)
    except taskbridge.Cancelled:
      raise
    except Exception:  # pylint: disable=broad-except
      pass


# --- helpers ------------------------------------------------------------------------------


@dataclasses.dataclass
class _Report:
  ok: bool
  items: list[tuple[str, str, str]]


def _merge_summary(old: str, new: str) -> str:
  """The latest summary, plus the last full one when the latest only reports a change to it."""
  head, _, full = old.partition(EARLIER_SUMMARY)
  full = full or head
  if not full or len(new) >= 0.7 * len(full):
    return new
  return f"{new}{EARLIER_SUMMARY}{full}"


def _abs(path: str, workdir: str) -> str:
  return path if path.startswith("/") else os.path.join(workdir, path)


def _md(briefing: Any) -> str:
  fn = getattr(briefing, "markdown", None)
  try:
    return str(fn()) if callable(fn) else str(briefing)
  except Exception:  # pylint: disable=broad-except
    return str(briefing)


def _write(path: str, text: str) -> None:
  try:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
      fh.write(text)
  except OSError:
    pass


def _total_sec(session: Any, cap: float = 0) -> float:
  """Task budget in seconds: the agent timeout (or time left), capped by `cap` when positive."""
  limits = getattr(session, "limits", None) or {}
  total = limits.get("agent_timeout_sec") if isinstance(limits, dict) else None
  if not isinstance(total, (int, float)) or total <= 0:
    left = session.time_left() if callable(getattr(session, "time_left", None)) else None
    total = left if isinstance(left, (int, float)) and left > 0 else DEFAULT_TOTAL_SEC
  if cap and cap > 0:
    total = min(total, cap)
  return float(total)


def briefing_block(briefing: Any) -> str:
  """`BRIEFING_BEGIN` ... `BRIEFING_END` inventory lines for the recon log."""
  packages = getattr(briefing, "packages", None) or {}
  names = sorted(packages) if isinstance(packages, dict) else [str(p) for p in packages]
  kinds: dict[str, int] = {}
  for entry in getattr(briefing, "tree", None) or []:
    kind = entry[2] if isinstance(entry, (list, tuple)) and len(entry) > 2 else getattr(entry, "kind", "other")
    kinds[str(kind)] = kinds.get(str(kind), 0) + 1
  mcp = getattr(briefing, "mcp_index", None) or {}
  servers = []
  if isinstance(mcp, dict):
    for server, tools in mcp.items():
      count = len(tools) if isinstance(tools, (list, dict)) else 1
      servers.append(f"{server}={count}")
  return "\n".join([
      "BRIEFING_BEGIN",
      f"python: {getattr(briefing, 'python', 'unknown')}",
      f"pip_count: {len(names)}",
      "packages: " + ", ".join(names),
      "file_types: " + ", ".join(f"{k}={v}" for k, v in sorted(kinds.items(), key=lambda kv: -kv[1])),
      "mcp_tools: " + ", ".join(servers),
      "BRIEFING_END",
  ])


async def run(session: Any, *, recon: Any = None, acceptance: Any = None, verifier: Any = None,
              llm: Any = None, cfg: Config | None = None, clock: Callable[[], float] | None = None,
              workspace: Any = None, ship: Any = None, world_acceptance: Any = None,
              snapshot: Any = None) -> Run:
  """Runs the task on `session` and leaves the summary in `session.final_message`.

  Args:
    session: Active `taskbridge.Session` (or a test double).
    recon: `async (session, task) -> Briefing`; default `stamp.recon.probe`.
    acceptance: `async (session, ws, deliverables) -> Report`; default `stamp.verify.acceptance`
      (also given `cfg=`, `required_ids=` and `ledger=` when its signature accepts them).
    verifier: `async (agent, briefing, ledger, deliverables, deadline) -> Gaps`; default `stamp.verify.verifier`.
    llm: Model adapter with `chat`; default `LLM(cfg, session)`.
    cfg: Config; default `Config.from_env()`.
    clock: Monotonic clock for the budget (tests).
    workspace: `Workspace` class (default `stamp.workspace.Workspace`); `False` disables the mirror.
    ship: `async (session, briefing) -> site_dir` (default `stamp.inject.ship`); `False` disables.
    world_acceptance: `async (session, briefing, snapshot_before, toolbox=) -> Report` for `world`
      tasks; default `stamp.verify.world_acceptance`.
    snapshot: `async (session, roots) -> dict` taken at recon for `world` tasks; default `stamp.verify.snapshot`.

  Returns:
    The `Run` record.
  """
  def orchestrate(config: Config) -> Orchestrator:
    return Orchestrator(session, config, recon=recon, acceptance=acceptance, verifier=verifier, llm=llm, clock=clock,
                        workspace=workspace, ship=ship, world_acceptance=world_acceptance, snapshot=snapshot)

  if cfg is not None:
    return await orchestrate(cfg).run()

  cfg = Config.from_env()
  os.makedirs(cfg.ws_root, exist_ok=True)
  os.makedirs(cfg.out_dir, exist_ok=True)
  with tempfile.TemporaryDirectory(dir=cfg.ws_root) as mirror, tempfile.TemporaryDirectory(dir=cfg.out_dir) as out:
    cfg.ws_root, cfg.out_dir = mirror, out
    return await orchestrate(cfg).run()
