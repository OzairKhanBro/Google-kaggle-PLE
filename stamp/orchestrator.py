"""Phase state machine for one task (spec 3.1).

    Recon -> Plan -> Skeleton/Build -> Verify -> Fix (<= 2) -> Finalize

`run(session, ...)` drives the phases and leaves the summary in
`session.final_message`; `serve.solve` returns that to taskbridge, which
sends `done`. Keyword arguments inject the recon probe, workspace and
toolkit shipping (Task A6), the acceptance gate and LLM verifier (Task A7)
and the model adapter; when omitted they are imported lazily and, if absent,
replaced by fallbacks (deliverables parsed from the instruction, an
`exec`-based existence check, "verification unknown").

Hard rules live here, not in prompts:

- skeleton gate: if no deliverable exists at `cfg.share_skeleton_gate` of
  the time, the next builder turn is `SKELETON_DIRECTIVE`;
- a builder "done" is accepted only after the deliverables exist and the
  verifier returns PASS, or when no time is left for another round;
- every phase deadline is capped at `Budget.final_deadline` (T - margin);
  Finalize is deterministic (acceptance, `pkill -f /tmp/stamp`, summary);
- `session.final_message` is refreshed after every phase, and on
  `Cancelled` the run returns at once so taskbridge sends `done`.

`cfg.phase_set()` (env `STAMP_PHASES`) switches optional phases off for
ablations: `recon` (briefing, mirror, toolkit), `ledger` (planner, ledger,
skeleton gate, done rejection), `verify` (verifier + fix rounds).
"""

from __future__ import annotations

import asyncio
import dataclasses
import importlib
import inspect
import os
import re
import time
from typing import Any, Callable

from stamp import prompts, taskbridge
from stamp.agent import Agent
from stamp.budget import Budget
from stamp.config import Config
from stamp.context import History
from stamp.ledger import Ledger
from stamp.llm import LLM
from stamp.tools import Toolbox

DEFAULT_TOTAL_SEC = 3600.0
BUILD_PHASES = {"skeleton", "build", "fix"}
MIN_VERIFY_SEC = 120.0
MIN_FIX_SEC = 120.0
SUMMARY_CHARS = 6000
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

  def markdown(self) -> str:
    return "## Briefing\n(no container probe; deliverable paths parsed from the instruction)\n" + \
        "Deliverables:\n" + prompts.bullet(self.deliverables)


@dataclasses.dataclass
class Run:
  """What the run did; returned for tests and logs."""

  phases: list[str] = dataclasses.field(default_factory=list)
  deliverables: list[str] = dataclasses.field(default_factory=list)
  briefing: Any = None
  ledger: Ledger | None = None
  plan: str = ""
  build_text: str = ""
  verify_passed: bool | None = None
  gaps: list[str] = dataclasses.field(default_factory=list)
  fix_rounds: int = 0
  done_rejections: int = 0
  skeleton_directive_sent: bool = False
  acceptance: Any = None
  cancelled: bool = False
  error: str = ""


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


class Orchestrator:
  """State for one task run; `run()` below is the module entry point."""

  def __init__(self, session: Any, cfg: Config, *, recon: Any, acceptance: Any, verifier: Any,
               llm: Any, clock: Callable[[], float] | None, workspace: Any = None, ship: Any = None):
    self.session, self.cfg = session, cfg
    self.clock: Callable[[], float] = clock or time.monotonic
    self.enabled = cfg.phase_set()
    self.recon = recon if recon is not None else _import("stamp.recon", "probe")
    self.workspace_cls = workspace if workspace is not None else _import("stamp.workspace", "Workspace")
    self.ship = ship if ship is not None else _import("stamp.inject", "ship")
    self.acceptance = acceptance if acceptance is not None else _import("stamp.verify", "acceptance")
    self.verifier = verifier if verifier is not None else _import("stamp.verify", "verifier")
    self.llm = llm if llm is not None else LLM(cfg, session)
    total = _total_sec(session)
    self.budget = Budget(total, cfg=cfg, clock=self.clock)
    self.state = Run()
    self.ws: Any = None
    self.toolbox: Toolbox | None = None
    self.ledger = Ledger(os.path.join(cfg.out_dir, "ledger.json"))
    self.notes: list[str] = []
    self.histories: list[History] = []
    self.caveats: list[str] = []
    self.gate_checked = False
    self.builder: Agent | None = None
    self.builder_history: History | None = None

  # --- entry ------------------------------------------------------------------------

  async def run(self) -> Run:
    self.session.final_message = "Task started; no deliverable written yet."
    try:
      await self._phases()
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
      await self._log(f"harness error: {self.state.error}")
      try:
        await self._finalize()
      except taskbridge.Cancelled:
        self.state.cancelled = True
      self._refresh("error")
    return self.state

  async def _phases(self) -> None:
    await self._recon()
    if self.cfg.recon_only:
      return
    self._setup_tools()
    if "ledger" in self.enabled:
      await self._plan()
    await self._build_verify_fix()
    await self._finalize()

  # --- phase 0: recon -------------------------------------------------------------------

  async def _recon(self) -> None:
    cfg, session = self.cfg, self.session
    briefing = None
    if "recon" in self.enabled and self.recon is not None:
      self.state.phases.append("recon")
      try:
        briefing = await asyncio.wait_for(
            _call(self.recon, session, getattr(session, "task", None), llm=self.llm, cfg=cfg),
            timeout=cfg.recon_timeout_sec)
      except taskbridge.Cancelled:
        raise
      except Exception as exc:  # pylint: disable=broad-except
        await self._log(f"recon failed; using the instruction only: {type(exc).__name__}: {str(exc)[:300]}")
    if briefing is None:
      briefing = Briefing(parse_deliverables(session.instruction))
    deliverables = list(getattr(briefing, "deliverables", None) or []) or parse_deliverables(session.instruction)
    self.state.briefing, self.state.deliverables = briefing, deliverables
    if getattr(briefing, "vision_ok", True) is False:
      cfg.vision_ok = False
    if "recon" in self.enabled:
      await self._mirror_and_inject(briefing)
    if cfg.recon_only or cfg.briefing_log:
      await self._log(briefing_block(briefing))
    if cfg.recon_only:
      _write(os.path.join(cfg.out_dir, "briefing.md"), _md(briefing))
      self.session.final_message = "Recon only (no model call).\n\n" + _md(briefing)
      return
    self._refresh("recon")

  async def _mirror_and_inject(self, briefing: Any) -> None:
    cfg, session = self.cfg, self.session
    if self.workspace_cls:
      try:
        ws = self.workspace_cls(session, session.workdir, cfg.ws_root)
        if await ws.mirror(cfg.mirror_max_mb):
          self.ws = ws
        else:
          self.caveats.append("input tree not mirrored (too large); hpython worked without the inputs")
      except taskbridge.Cancelled:
        raise
      except Exception as exc:  # pylint: disable=broad-except
        await self._log(f"mirror failed: {type(exc).__name__}: {str(exc)[:300]}")
    if self.ship:
      try:
        cfg.site_dir = str(await _call(self.ship, session, briefing, cfg=cfg) or "")
      except taskbridge.Cancelled:
        raise
      except Exception as exc:  # pylint: disable=broad-except
        await self._log(f"toolkit injection failed: {type(exc).__name__}: {str(exc)[:300]}")

  # --- tools and histories ---------------------------------------------------------------

  def _setup_tools(self) -> None:
    self.toolbox = Toolbox(self.session, self.cfg, self.ws)
    hooks: dict[str, Callable[..., str]] = {"note": self._note}
    if "ledger" in self.enabled:
      hooks["ledger"] = lambda row: self.ledger.apply(**row)
      self.ledger.listeners.append(self._ledger_changed)
    self.toolbox.hooks.update(hooks)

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
      return index.read_text(encoding="utf-8")
    except OSError:
      return "(no playbooks shipped)"

  def _agent(self, history: History) -> Agent:
    llm = _GatedLLM(self.llm, self.session, self._gate)
    return Agent(llm, self.toolbox, self.cfg, self.session, history)

  # --- phase 1: plan -----------------------------------------------------------------------

  async def _plan(self) -> None:
    self.state.phases.append("plan")
    agent = self._agent(self._history())
    user = prompts.render(
        prompts.PLANNER, briefing=_md(self.state.briefing), playbooks=self._playbook_index(),
        deliverables=prompts.bullet(self.state.deliverables))
    text = await agent.run(
        self._system(), user, role="ro", effort=self.cfg.effort_plan,
        deadline=self.budget.phase_deadline(self.cfg.share_plan), phase="plan")
    self.state.plan = text or "(the planner produced no plan)"
    _write(os.path.join(self.cfg.out_dir, "plan.md"), self.state.plan)
    self._refresh("plan")

  # --- phases 2-5: skeleton, build, verify, fix ---------------------------------------------

  async def _gate(self) -> str | None:
    """Skeleton gate: once, at `share_skeleton_gate` elapsed, with no deliverable."""
    if self.gate_checked or "ledger" not in self.enabled:
      return None
    if self.budget.elapsed_frac() < self.cfg.share_skeleton_gate:
      return None
    self.gate_checked = True
    report = await self._acceptance()
    if report is None or report.ok:
      return None
    self.state.skeleton_directive_sent = True
    await self._log("skeleton gate: no deliverable yet; directive injected")
    return prompts.render(prompts.SKELETON_DIRECTIVE, deliverables=prompts.bullet(self.state.deliverables))

  async def _build_verify_fix(self) -> None:
    cfg, budget, state = self.cfg, self.budget, self.state
    self.builder_history = self._history()
    self.builder = self._agent(self.builder_history)
    user = self._builder_prompt()
    phase = "build"
    deadline = budget.phase_deadline(cfg.share_build_until)
    while True:
      state.phases.append(phase)
      text = await self.builder.run(
          self._system(), user, role="rw", effort=cfg.effort_build, deadline=deadline, phase="build")
      if text:
        state.build_text = text
      self._refresh(phase)
      if self.clock() >= budget.final_deadline:
        return
      if "ledger" in self.enabled:
        report = await self._acceptance()
        state.acceptance = report
        missing = _missing(report)
        if missing and state.done_rejections < cfg.max_done_rejections and budget.can_start_fix_round():
          state.done_rejections += 1
          user = prompts.render(prompts.NOT_DONE, missing=prompts.bullet(missing))
          phase = "build"
          deadline = max(budget.phase_deadline(cfg.share_build_until), budget.deadline_in(MIN_FIX_SEC))
          continue
      if "verify" not in self.enabled or self.verifier is None:
        return
      verify_len = budget.phase_len(cfg.share_verify)
      if budget.final_deadline - self.clock() < MIN_VERIFY_SEC:
        self.caveats.append("no time left for verification")
        return
      flips = await self.ledger.recompute(self.toolbox, deadline=budget.deadline_in(verify_len / 2))
      gaps = await self._verify(budget.deadline_in(verify_len))
      self._refresh("verify")
      if gaps is None or gaps.passed:
        return
      if state.fix_rounds >= cfg.max_fix_rounds or not budget.can_start_fix_round():
        self.caveats.append(f"{len(gaps.items)} verifier gap(s) left open: no fix round possible")
        return
      state.fix_rounds += 1
      user = prompts.render(
          prompts.FIX_ROUND, round=state.fix_rounds, max_rounds=cfg.max_fix_rounds,
          gaps="\n".join(gaps.items),
          flips=("Ledger checks recomputed; status changes: " + "; ".join(flips)) if flips else "")
      phase = "fix"
      deadline = max(budget.final_deadline - verify_len, budget.deadline_in(MIN_FIX_SEC))

  def _builder_prompt(self) -> str:
    return prompts.render(
        prompts.BUILDER, briefing=_md(self.state.briefing), plan=self.state.plan or "(no planning phase)",
        ledger=self.ledger.summary_md() or "(empty; add rows as you find requirements)",
        playbooks=self._playbook_index(), deliverables=prompts.bullet(self.state.deliverables))

  async def _verify(self, deadline: float) -> Any:
    self.state.phases.append("verify")
    agent = self._agent(self._history())
    try:
      gaps = await self.verifier(agent, self.state.briefing, self.ledger, self.state.deliverables, deadline)
    except taskbridge.Cancelled:
      raise
    except Exception as exc:  # pylint: disable=broad-except
      await self._log(f"verifier failed: {type(exc).__name__}: {str(exc)[:300]}")
      self.caveats.append("the verifier could not run")
      return None
    if gaps is None:
      return None
    self.state.verify_passed = bool(getattr(gaps, "passed", False))
    self.state.gaps = list(getattr(gaps, "items", None) or [])
    _write(os.path.join(self.cfg.out_dir, "gaps.md"),
           "PASS" if self.state.verify_passed else "\n".join(self.state.gaps))
    return gaps

  # --- acceptance (A7 or fallback) --------------------------------------------------------------

  async def _acceptance(self) -> Any:
    """Deterministic deliverable check; None when unknown."""
    deliverables = self.state.deliverables
    if not deliverables:
      return None
    if self.acceptance is not None:
      try:
        return await self.acceptance(self.session, self.ws, deliverables)
      except taskbridge.Cancelled:
        raise
      except Exception as exc:  # pylint: disable=broad-except
        await self._log(f"acceptance failed: {type(exc).__name__}: {str(exc)[:300]}")
    return await self._exists(deliverables)

  async def _exists(self, deliverables: list[str]) -> Any:
    from stamp.tools import sq  # local: avoids a second tools import at module level

    cmd = "; ".join(f"if [ -s {sq(_abs(p, self.session.workdir))} ]; then echo OK {sq(p)}; else echo MISSING {sq(p)}; fi"
                    for p in deliverables)
    result = await self.session.exec(cmd, timeout_sec=30)
    items, ok = [], True
    for line in str(result.get("output") or "").splitlines():
      status, _, path = line.partition(" ")
      if status in ("OK", "MISSING") and path:
        items.append((path, "ok" if status == "OK" else "missing", ""))
        ok = ok and status == "OK"
    if not items:
      return None
    return _Report(ok, items)

  # --- phase 6: finalize ----------------------------------------------------------------------

  async def _finalize(self) -> None:
    self.state.phases.append("finalize")
    fixups = _import("stamp.verify", "finalize")
    if fixups is not None and self.state.deliverables:
      try:
        await fixups(self.session, self.ws, self.state.deliverables)
      except taskbridge.Cancelled:
        raise
      except Exception as exc:  # pylint: disable=broad-except
        await self._log(f"finalize fixups failed: {type(exc).__name__}: {str(exc)[:300]}")
    try:
      self.state.acceptance = await self._acceptance()
    except taskbridge.Cancelled:
      raise
    try:
      await self.session.exec("pkill -f /tmp/stamp || true", timeout_sec=10)
    except taskbridge.Cancelled:
      raise
    except Exception:  # pylint: disable=broad-except
      pass
    self._refresh("finalize")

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
        row = self.ledger.get(row_id) or {}
        lines.append(f"- VIOLATED hard constraint {row_id}: {row.get('text', '')} ({row.get('evidence', '')})")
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


def _missing(report: Any) -> list[str]:
  if report is None or getattr(report, "ok", True):
    return []
  return [p for p, s, _ in (getattr(report, "items", None) or []) if s != "ok"] or ["(see acceptance report)"]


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


def _total_sec(session: Any) -> float:
  limits = getattr(session, "limits", None) or {}
  total = limits.get("agent_timeout_sec") if isinstance(limits, dict) else None
  if not isinstance(total, (int, float)) or total <= 0:
    left = session.time_left() if callable(getattr(session, "time_left", None)) else None
    total = left if isinstance(left, (int, float)) and left > 0 else DEFAULT_TOTAL_SEC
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
              workspace: Any = None, ship: Any = None) -> Run:
  """Runs the task on `session` and leaves the summary in `session.final_message`.

  Args:
    session: Active `taskbridge.Session` (or a test double).
    recon: `async (session, task) -> Briefing`; default `stamp.recon.probe`.
    acceptance: `async (session, ws, deliverables) -> Report`; default `stamp.verify.acceptance`.
    verifier: `async (agent, briefing, ledger, deliverables, deadline) -> Gaps`; default `stamp.verify.verifier`.
    llm: Model adapter with `chat`; default `LLM(cfg, session)`.
    cfg: Config; default `Config.from_env()`.
    clock: Monotonic clock for the budget (tests).
    workspace: `Workspace` class (default `stamp.workspace.Workspace`); `False` disables the mirror.
    ship: `async (session, briefing) -> site_dir` (default `stamp.inject.ship`); `False` disables.

  Returns:
    The `Run` record.
  """
  cfg = cfg or Config.from_env()
  orch = Orchestrator(session, cfg, recon=recon, acceptance=acceptance, verifier=verifier, llm=llm, clock=clock,
                      workspace=workspace, ship=ship)
  return await orch.run()
