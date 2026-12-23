"""Phase state machine: skeleton gate, early-done rule, cancel, final message, ablation flags.

Recon, acceptance and the verifier are injected fakes (Tasks A6/A7 own the
real ones); the model is the scripted fake LLM; the budget clock is a dict
the fakes advance, so no test sleeps.
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

from stamp import orchestrator, prompts, taskbridge
from stamp.config import Config
from stamp.llm import LLM
from tests.fakes import FakeSession, write_script

TOTAL = 3600.0  # the soft limit
INSTRUCTION = "Design the footing. Save the calc to /app/output/calc.xlsx and the memo to /app/output/memo.md."
DELIVERABLES = ["/app/output/calc.xlsx", "/app/output/memo.md"]


class Briefing:
  def __init__(self, deliverables):
    self.deliverables = list(deliverables)
    self.vision_ok = True
    self.python = "3.11.2"

  def markdown(self):
    return "## Briefing\npython 3.11.2; deliverables: " + ", ".join(self.deliverables)


class Recording(FakeSession):
  """FakeSession that records every final_message assignment."""

  def __init__(self, *a, **k):
    self.final_history: list[str] = []
    super().__init__(*a, **k)
    self.final_history.clear()  # drop the base class's empty assignment

  @property
  def final_message(self):
    return self.final_history[-1] if self.final_history else ""

  @final_message.setter
  def final_message(self, value):
    self.final_history.append(value)


def make(tmp_path, replies, *, accept=None, verify=None, time_left=TOTAL, session=None, cfg=None):
  cfg = cfg or Config(fake_llm=True)
  cfg.fake_script = write_script(tmp_path / "script.json", replies)
  cfg.out_dir, cfg.ws_root = str(tmp_path / "out"), str(tmp_path / "ws")
  session = session or Recording(instruction=INSTRUCTION, workdir="/app", time_left=time_left)
  start = time.monotonic()  # the Agent compares deadlines with the real clock
  clock = {"t": start, "start": start}
  calls = {"recon": 0, "accept": [], "verify": []}
  accept = list(accept or [])
  verify = list(verify or [])

  async def recon(sess, task):
    calls["recon"] += 1
    return Briefing(DELIVERABLES)

  async def acceptance(sess, ws, deliverables):
    calls["accept"].append(list(deliverables))
    ok = accept.pop(0) if accept else True
    return SimpleNamespace(ok=ok, items=[(p, "ok" if ok else "missing", "") for p in deliverables])

  async def verifier(agent, briefing, ledger, deliverables, deadline):
    calls["verify"].append(deadline)
    gaps = verify.pop(0) if verify else []
    return SimpleNamespace(passed=not gaps, items=list(gaps))

  llm = LLM(cfg, session)
  kw = dict(recon=recon, acceptance=acceptance, verifier=verifier, llm=llm, cfg=cfg, clock=lambda: clock["t"],
            workspace=False, ship=False)  # the mirror and toolkit shipping are Task A6's; not under test here
  return session, llm, clock, calls, kw


def phase_calls(llm, phase):
  return [c for c in llm.calls if c["phase"] == phase]


def user_texts(messages):
  return [m["content"] for m in messages if m["role"] == "user" and isinstance(m["content"], str)]


async def test_full_pipeline_runs_all_phases(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path,
      [
          {"text": "", "tool_calls": [{"name": "ledger", "arguments": {
              "action": "add", "id": "H1", "text": "q <= 3000 psf", "hard": True}}]},
          {"text": "# Plan\n1. compute bearing\n2. write memo"},
          {"text": "", "tool_calls": [{"name": "write_file", "arguments": {
              "path": "/app/output/memo.md", "content": "memo"}}]},
          {"text": "Delivered calc.xlsx and memo.md; q = 2850 psf."},
      ],
  )
  state = await orchestrator.run(session, **kw)
  assert state.phases == ["recon", "plan", "build", "verify", "finalize"]
  assert calls["recon"] == 1 and len(calls["verify"]) == 1 and state.verify_passed is True
  assert session.files["/app/output/memo.md"] == b"memo"
  assert (tmp_path / "out" / "plan.md").read_text().startswith("# Plan")
  rows = json.loads((tmp_path / "out" / "ledger.json").read_text())  # a list of Requirement dicts (B1b)
  assert rows[0]["id"] == "H1" and rows[0]["hard"] is True and rows[0]["requirement"] == "q <= 3000 psf"
  # planner is read-only and high effort; builder is read-write and medium effort
  plan, build = phase_calls(llm, "plan"), phase_calls(llm, "build")
  assert plan and build
  assert {t["function"]["name"] for t in plan[0]["tools"]} & {"write_file", "bash"} == set()
  assert "write_file" in {t["function"]["name"] for t in build[0]["tools"]}
  assert plan[0]["effort"] == "high" and build[0]["effort"] == "medium"
  # builder sees the plan, the briefing and the exact deliverable paths
  builder_user = user_texts(build[0]["messages"])[0]
  assert INSTRUCTION in builder_user
  assert INSTRUCTION in user_texts(plan[0]["messages"])[0]
  assert "compute bearing" in builder_user and "/app/output/calc.xlsx" in builder_user
  assert "python 3.11.2" in builder_user
  assert any("pkill -f '^python" in c for c in session.execs)
  fm = session.final_message
  assert "/app/output/calc.xlsx" in fm and "/app/output/memo.md" in fm and "2850" in fm
  assert "met" in fm and "violated" in fm


async def test_skeleton_directive_injected_when_missing_at_gate(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path,
      [
          {"text": "plan"},
          {"text": "", "tool_calls": [{"name": "bash", "arguments": {"command": "ls"}}]},
          {"text": "", "tool_calls": [{"name": "write_file", "arguments": {
              "path": "/app/output/memo.md", "content": "placeholder"}}]},
          {"text": "done"},
      ],
      accept=[False, True, True],  # the gate probe says missing; later checks pass
  )

  async def exec_advances(command, timeout_sec=120):
    session.execs.append(command)
    clock["t"] = clock["start"] + 0.36 * TOTAL  # the `ls` lands us past the gate
    return {"exit_code": 0, "output": "", "truncated": False, "timed_out": False}

  session.exec = exec_advances
  state = await orchestrator.run(session, **kw)
  build = phase_calls(llm, "build")
  directive = prompts.render(prompts.SKELETON_DIRECTIVE, deliverables=prompts.bullet(DELIVERABLES))
  users = user_texts(build[-1]["messages"])
  assert directive in users
  # the directive comes right after the bash result and before the write_file turn
  msgs = build[-1]["messages"]
  i = next(k for k, m in enumerate(msgs) if m["role"] == "user" and m["content"] == directive)
  assert msgs[i - 1]["role"] == "tool"
  assert msgs[i + 1]["role"] == "assistant" and msgs[i + 1]["tool_calls"][0]["function"]["name"] == "write_file"
  assert state.skeleton_directive_sent is True
  assert calls["accept"][0] == DELIVERABLES


async def test_no_directive_when_deliverable_exists_at_gate(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path,
      [{"text": "plan"},
       {"text": "", "tool_calls": [{"name": "bash", "arguments": {"command": "ls"}}]},
       {"text": "done"}],
      accept=[True, True, True],
  )

  async def exec_advances(command, timeout_sec=120):
    session.execs.append(command)
    clock["t"] = clock["start"] + 0.40 * TOTAL
    return {"exit_code": 0, "output": "", "truncated": False, "timed_out": False}

  session.exec = exec_advances
  state = await orchestrator.run(session, **kw)
  assert state.skeleton_directive_sent is False
  assert not any(prompts.SKELETON_DIRECTIVE[:40] in u for u in user_texts(phase_calls(llm, "build")[-1]["messages"]))


async def test_early_done_rejected_until_verify_pass(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path,
      [
          {"text": "", "tool_calls": [{"name": "ledger", "arguments": {
              "action": "add", "id": "H1", "text": "x <= 3", "hard": True, "check": "python",
              "status": "met", "check_code": "print('RESULT: violated')"}}]},
          {"text": "plan"},
          {"text": "I am done."},  # builder stops immediately at ~0% elapsed
          {"text": "", "tool_calls": [{"name": "write_file", "arguments": {
              "path": "/app/output/memo.md", "content": "v2"}}]},
          {"text": "Fixed the gap; done."},
          {"text": "Nothing more."},
      ],
      accept=[True, True, True, True],
      verify=[["1. memo.md lacks the bearing check (memo.md line 3)"], []],
  )
  state = await orchestrator.run(session, **kw)
  assert len(calls["verify"]) == 2 and state.verify_passed is True and state.fix_rounds == 1
  build = phase_calls(llm, "build")
  assert len(build) == 3  # "done", then the fix round: write_file + final text
  fix_msg = user_texts(build[-1]["messages"])[-1]
  assert "memo.md lacks the bearing check" in fix_msg
  assert "H1" in fix_msg and "violated" in fix_msg  # ledger recompute flip reported to the builder
  assert state.phases == ["recon", "plan", "build", "verify", "fix", "verify", "finalize"]
  assert "PASS" in session.final_message or "verified" in session.final_message.lower()
  assert session.files["/app/output/memo.md"] == b"v2"


async def test_done_with_missing_deliverable_is_rejected(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path,
      [{"text": "plan"},
       {"text": "All done."},
       {"text": "", "tool_calls": [{"name": "write_file", "arguments": {
           "path": "/app/output/calc.xlsx", "content": "x"}}]},
       {"text": "Really done."}],
      accept=[False, True, True],  # done-check: missing, then ok; finalize ok (the gate never fires here)
  )
  state = await orchestrator.run(session, **kw)
  build = phase_calls(llm, "build")
  rejection = user_texts(build[1]["messages"])[-1]
  assert "not finished" in rejection.lower() or "missing" in rejection.lower()
  assert "/app/output/calc.xlsx" in rejection
  assert state.done_rejections == 1 and state.verify_passed is True
  assert len(calls["verify"]) == 1


async def test_fix_rounds_capped_at_two(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path,
      [{"text": "plan"}, {"text": "done"}, {"text": "fix 1 done"}, {"text": "fix 2 done"}, {"text": "fix 3?"}],
      verify=[["1. gap"], ["1. gap"], ["1. gap"], ["1. gap"]],
  )
  state = await orchestrator.run(session, **kw)
  assert state.fix_rounds == 2 and len(calls["verify"]) == 3 and state.verify_passed is False
  assert "gap" in session.final_message
  assert (tmp_path / "out" / "gaps.md").read_text().strip().endswith("1. gap")


async def test_no_fix_round_without_time(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path, [{"text": "plan"}, {"text": "done"}, {"text": "unexpected fix"}], verify=[["1. gap"]],
  )
  orig = kw["verifier"]

  async def verifier(*a, **k):
    clock["t"] = clock["start"] + 0.90 * TOTAL  # verify ends with 10% left: below min_fix_share
    return await orig(*a, **k)

  kw["verifier"] = verifier
  state = await orchestrator.run(session, **kw)
  assert state.fix_rounds == 0 and len(phase_calls(llm, "build")) == 1
  assert "gap" in session.final_message


async def test_cancel_mid_exec_sends_done(tmp_path):
  import asyncio

  session, llm, clock, calls, kw = make(
      tmp_path,
      [{"text": "plan"},
       {"text": "", "tool_calls": [{"name": "bash", "arguments": {"command": "sleep 600"}}]},
       {"text": "should never be asked"}],
  )
  session.cancelled = asyncio.Event()

  async def exec_cancels(command, timeout_sec=120):
    session.execs.append(command)
    session.cancelled.set()
    raise taskbridge.Cancelled()

  session.exec = exec_cancels
  before = time.monotonic()
  state = await orchestrator.run(session, **kw)  # must return, not raise
  assert time.monotonic() - before < 2
  assert state.cancelled is True
  assert session.final_message.strip()
  assert "/app/output/calc.xlsx" in session.final_message
  assert len(phase_calls(llm, "build")) == 1  # no model call after the cancel
  assert calls["verify"] == []


async def test_final_message_updated_each_phase(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path,
      [{"text": "plan"},
       {"text": "", "tool_calls": [{"name": "write_file", "arguments": {
           "path": "/app/output/memo.md", "content": "m"}}]},
       {"text": "Built: memo at /app/output/memo.md, q = 2850 psf"}],
  )
  await orchestrator.run(session, **kw)
  hist = session.final_history
  assert hist[0]  # set before any model call
  assert len(hist) >= 5  # start, recon, plan, build, verify, finalize
  assert "2850" in hist[-1] and "2850" not in hist[1]
  assert all(h.strip() for h in hist)


async def test_baseline_phases_is_single_loop(tmp_path):
  cfg = Config(fake_llm=True, phases="baseline")
  session, llm, clock, calls, kw = make(
      tmp_path,
      [{"text": "", "tool_calls": [{"name": "write_file", "arguments": {
          "path": "/app/output/memo.md", "content": "m"}}]},
       {"text": "done: memo written"}],
      cfg=cfg,
  )
  state = await orchestrator.run(session, **kw)
  assert state.phases == ["build", "finalize"]
  assert calls["recon"] == 0 and calls["verify"] == []
  assert [c["phase"] for c in llm.calls] == ["build", "build"]
  assert session.files["/app/output/memo.md"] == b"m"
  assert "memo written" in session.final_message


async def test_phase_set_parsing():
  assert Config(phases="full").phase_set() == {"recon", "ledger", "verify"}
  assert Config(phases="baseline").phase_set() == set()
  assert Config(phases="recon").phase_set() == {"recon"}
  assert Config(phases="recon,ledger").phase_set() == {"recon", "ledger"}
  assert Config(phases="recon, ledger ,verify").phase_set() == {"recon", "ledger", "verify"}
  assert Config.from_env({"STAMP_PHASES": "recon,ledger", "STAMP_RECON_ONLY": "1",
                          "STAMP_BRIEFING_LOG": "1"}).briefing_log is True


async def test_recon_phase_only_skips_plan_and_verify(tmp_path):
  cfg = Config(fake_llm=True, phases="recon")
  session, llm, clock, calls, kw = make(
      tmp_path,
      [{"text": "", "tool_calls": [{"name": "write_file", "arguments": {
          "path": "/app/output/memo.md", "content": "m"}}]},
       {"text": "done"}],
      cfg=cfg,
  )
  state = await orchestrator.run(session, **kw)
  assert state.phases == ["recon", "build", "finalize"]
  assert calls["recon"] == 1 and calls["verify"] == []
  assert [c["phase"] for c in llm.calls] == ["build", "build"]
  assert "python 3.11.2" in user_texts(llm.calls[0]["messages"])[0]


async def test_recon_ledger_without_verify(tmp_path):
  cfg = Config(fake_llm=True, phases="recon,ledger")
  session, llm, clock, calls, kw = make(tmp_path, [{"text": "plan"}, {"text": "done"}], cfg=cfg)
  state = await orchestrator.run(session, **kw)
  assert state.phases == ["recon", "plan", "build", "finalize"] and calls["verify"] == []


async def test_briefing_log_block(tmp_path):
  cfg = Config(fake_llm=True, recon_only=True)
  session, llm, clock, calls, kw = make(tmp_path, [{"text": "never"}], cfg=cfg)
  await orchestrator.run(session, **kw)
  block = next(l for l in session.logs if l.startswith("BRIEFING_BEGIN"))
  lines = block.splitlines()
  assert lines[0] == "BRIEFING_BEGIN" and lines[-1] == "BRIEFING_END"
  keys = [l.split(":")[0] for l in lines[1:-1]]
  assert keys == ["python", "pip_count", "packages", "file_types", "mcp_tools"]
  assert "python: 3.11.2" in lines


async def test_recon_only_makes_no_model_calls(tmp_path):
  cfg = Config(fake_llm=True, recon_only=True)
  session, llm, clock, calls, kw = make(tmp_path, [{"text": "never"}], cfg=cfg)
  state = await orchestrator.run(session, **kw)
  assert llm.calls == [] and calls["recon"] == 1
  assert state.phases == ["recon"]
  assert (tmp_path / "out" / "briefing.md").read_text().startswith("## Briefing")
  assert "python 3.11.2" in session.final_message


async def test_fallbacks_without_recon_acceptance_or_verifier(tmp_path, monkeypatch):
  """Without A6/A7 modules the pipeline still runs: deliverables parsed from the instruction."""
  monkeypatch.setattr(orchestrator, "_import", lambda module, name: None)  # stamp.verify exists now: hide it
  session, llm, clock, calls, kw = make(
      tmp_path,
      [{"text": "plan"},
       {"text": "", "tool_calls": [{"name": "write_file", "arguments": {
           "path": "/app/output/memo.md", "content": "m"}}]},
       {"text": "done"}],
  )
  kw.update(recon=None, acceptance=None, verifier=None)
  state = await orchestrator.run(session, **kw)
  assert state.deliverables == DELIVERABLES
  assert state.verify_passed is None  # unknown: no verifier available
  assert "finalize" in state.phases and session.final_message.strip()


# --- [rev] explicit state graph, task kinds, measured fix-round guard ----------------------------


def test_graph_edges_are_exported_with_labels_and_knobs():
  edges = orchestrator.graph_edges()
  assert edges and all(len(e) == 4 for e in edges)
  nodes = set(orchestrator.GRAPH)
  assert nodes == {"recon", "plan", "skeleton", "build", "recompute", "verify", "fix", "finalize"}
  for src, dst, label, knob in edges:
    assert src in nodes and (dst in nodes or dst == "done") and label
  # every node is reachable from recon and finalize always ends in done
  reach, todo = set(), ["recon"]
  while todo:
    n = todo.pop()
    for e in orchestrator.GRAPH.get(n, []):
      if e.dst not in reach:
        reach.add(e.dst)
        todo.append(e.dst)
  assert reach == nodes - {"recon"} | {"done"}
  assert [e.dst for e in orchestrator.GRAPH["finalize"]] == ["done"]
  # the spec's loops are present and nothing else cycles: build -> recompute -> build, verify -> fix -> ... -> verify
  assert ("recompute", "build") in {(s, d) for s, d, _, _ in edges}
  assert ("verify", "fix") in {(s, d) for s, d, _, _ in edges}
  knobs = {k for _, _, _, k in edges if k}
  assert {"STAMP_PHASES=ledger", "STAMP_PHASES=verify", "STAMP_MAX_FIX_ROUNDS", "STAMP_MAX_DONE_REJECTIONS"} <= knobs


async def test_graph_walk_with_edges_disabled(tmp_path):
  """Edge knobs off: ledger off skips plan/skeleton/recompute, verify off skips verify/fix."""
  cfg = Config(fake_llm=True, phases="recon")
  session, llm, clock, calls, kw = make(tmp_path, [{"text": "done"}], cfg=cfg)
  state = await orchestrator.run(session, **kw)
  assert state.path == ["recon", "build", "finalize", "done"]
  assert state.phases == ["recon", "build", "finalize"]
  # ledger on, verify off: plan and the skeleton gate run, recompute follows the build, no verify
  cfg = Config(fake_llm=True, phases="recon,ledger")
  session, llm, clock, calls, kw = make(tmp_path, [{"text": "plan"}, {"text": "done"}], cfg=cfg)
  state = await orchestrator.run(session, **kw)
  assert state.path == ["recon", "plan", "skeleton", "build", "recompute", "finalize", "done"]
  assert state.phases == ["recon", "plan", "build", "finalize"] and calls["verify"] == []
  # full: verify -> finalize once the verifier passes
  session, llm, clock, calls, kw = make(tmp_path, [{"text": "plan"}, {"text": "done"}])
  state = await orchestrator.run(session, **kw)
  assert state.path == ["recon", "plan", "skeleton", "build", "recompute", "verify", "finalize", "done"]


async def test_recompute_after_write_feeds_flips_to_builder(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path,
      [
          {"text": "", "tool_calls": [{"name": "ledger", "arguments": {
              "action": "add", "id": "H1", "text": "x <= 3", "hard": True, "check": "python",
              "status": "met", "check_code": "print('RESULT: violated')"}}]},
          {"text": "plan"},
          {"text": "", "tool_calls": [{"name": "write_file", "arguments": {
              "path": "/app/output/memo.md", "content": "v1"}}]},
          {"text": "Memo written; done."},
          {"text": "", "tool_calls": [{"name": "ledger", "arguments": {
              "action": "update", "id": "H1", "check_code": "print('RESULT: met')"}}]},
          {"text": "Fixed H1; done."},
      ], cfg=Config(fake_llm=True, max_fix_rounds=1),
  )
  state = await orchestrator.run(session, **kw)
  assert state.path == ["recon", "plan", "skeleton", "build", "recompute", "build", "recompute", "verify",
                        "finalize", "done"]
  build = phase_calls(llm, "build")
  feedback = user_texts(build[-1]["messages"])[-1]
  assert "H1" in feedback and "met -> violated" in feedback and "recomputed" in feedback.lower()
  assert state.ledger.get("H1").status == "met"  # the second recompute ran the updated check
  assert state.verify_passed is True and state.phases == ["recon", "plan", "build", "build", "verify", "finalize"]


async def test_recompute_without_write_does_not_bounce_to_builder(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path,
      [{"text": "", "tool_calls": [{"name": "ledger", "arguments": {
          "action": "add", "id": "H1", "text": "x <= 3", "hard": True, "check": "python",
          "status": "met", "check_code": "print('RESULT: violated')"}}]},
       {"text": "plan"}, {"text": "done without writing"}],
  )
  state = await orchestrator.run(session, **kw)
  assert state.path == ["recon", "plan", "skeleton", "build", "recompute", "verify", "finalize", "done"]
  assert len(phase_calls(llm, "build")) == 1


async def test_fix_round_guard_uses_measured_cost_in_orchestrator(tmp_path):
  """Round cost 27%: with 19% left the floor (10% + margin) would allow a third round; the measured cost refuses it."""
  cfg = Config(fake_llm=True, max_fix_rounds=5)
  session, llm, clock, calls, kw = make(
      tmp_path, [{"text": "plan"}, {"text": "done"}, {"text": "fix 1"}, {"text": "fix 2"}, {"text": "fix 3?"}],
      verify=[["1. gap"]] * 5, cfg=cfg,
  )
  orig = kw["verifier"]

  async def verifier(*a, **k):
    clock["t"] += 0.27 * TOTAL  # each verify (and so each Fix+Verify round) costs 27%
    return await orig(*a, **k)

  kw["verifier"] = verifier
  state = await orchestrator.run(session, **kw)
  assert state.fix_rounds == 2 and len(calls["verify"]) == 3
  assert any("no fix round possible" in c for c in state.caveats)


async def test_geometry_kind_shortens_plan_and_extends_build(tmp_path):
  session, llm, clock, calls, kw = make(tmp_path, [{"text": "plan"}, {"text": "done"}])

  async def recon(sess, task):
    b = Briefing(["/app/output/model.ifc"])
    b.kind = "geometry"
    return b

  kw["recon"] = recon
  state = await orchestrator.run(session, **kw)
  assert state.kind == "geometry"
  assert state.shares["plan"] == 0.08 and state.shares["build_until"] == 0.65
  # an explicit override wins
  cfg = Config(fake_llm=True, share_plan=0.10)
  session, llm, clock, calls, kw = make(tmp_path, [{"text": "plan"}, {"text": "done"}], cfg=cfg)
  kw["recon"] = recon
  state = await orchestrator.run(session, **kw)
  assert state.shares["plan"] == 0.10 and state.shares["build_until"] == 0.65
  # blind keeps the config shares
  session, llm, clock, calls, kw = make(tmp_path, [{"text": "plan"}, {"text": "done"}])
  state = await orchestrator.run(session, **kw)
  assert state.kind == "blind" and state.shares == {"plan": 0.12, "skeleton_by": 0.30, "build_until": 0.60,
                                                    "verify": 0.10}


async def test_geometry_kind_gets_sculta_language_card(tmp_path, monkeypatch):
  from toolkit.engcalc import sculta

  monkeypatch.setattr(sculta, "spec_text", lambda topic=None: "SCULTA-CARD box(sx, sy, sz)")

  async def recon(sess, task):
    b = Briefing(["/app/output/model.ifc"])
    b.kind = "geometry"
    return b

  session, llm, clock, calls, kw = make(tmp_path, [{"text": "plan"}, {"text": "done"}])
  kw["recon"] = recon
  await orchestrator.run(session, **kw)
  assert any("SCULTA-CARD" in t for t in user_texts(phase_calls(llm, "plan")[0]["messages"]))
  session, llm, clock, calls, kw = make(tmp_path, [{"text": "plan"}, {"text": "done"}])  # blind: no card
  await orchestrator.run(session, **kw)
  assert not any("SCULTA-CARD" in t for t in user_texts(phase_calls(llm, "plan")[0]["messages"]))


async def test_world_kind_uses_world_acceptance(tmp_path):
  roots = ["/app/output/"]
  session, llm, clock, calls, kw = make(
      tmp_path,
      [{"text": "plan"},
       {"text": "", "tool_calls": [{"name": "write_file", "arguments": {
           "path": "/app/output/site/index.html", "content": "<h1>hi</h1>"}}]},
       {"text": "Rebuilt the site under /app/output/."}],
  )

  async def recon(sess, task):
    b = Briefing(roots)
    b.kind = "world"
    return b

  snaps, world_calls = [], []

  async def snapshot(sess, r):
    snaps.append(list(r))
    return {"/app/output/old.html": (10, 1.0)}

  async def world_acceptance(sess, briefing, before, toolbox=None, mcp_writes=0):
    world_calls.append((before, getattr(briefing, "kind", None)))
    ok = "/app/output/site/index.html" in sess.files
    return SimpleNamespace(ok=ok, items=[(roots[0], "ok" if ok else "untouched", "1 changed file" if ok else "")])

  kw.update(recon=recon, snapshot=snapshot, world_acceptance=world_acceptance)
  state = await orchestrator.run(session, **kw)
  assert state.kind == "world"
  assert snaps == [roots]  # one snapshot of the deliverable roots at recon
  assert world_calls and all(before == {"/app/output/old.html": (10, 1.0)} and k == "world" for before, k in world_calls)
  assert calls["accept"] == []  # the file gate is never used for a world task
  assert state.acceptance.ok is True and state.verify_passed is True
  assert "/app/output/" in session.final_message and "1 changed file" in session.final_message


# --- plan 07 Task 1: an incomplete register sends the builder back once ---------------------------


async def test_incomplete_register_rejects_done_once_and_passes_required_ids(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path,
      [{"text": "plan"}, {"text": "All done."}, {"text": "Added the rows; done."}, {"text": "Still done."}],
  )
  seen = []

  async def recon(sess, task):
    b = Briefing(DELIVERABLES)
    b.required_ids = ["C-01", "C-02"]
    return b

  async def acceptance(sess, ws, deliverables, cfg=None, required_ids=(), ledger=None):
    seen.append((list(required_ids), ledger is not None))
    items = [(p, "incomplete" if p.endswith(".xlsx") else "ok", "missing IDs: C-02" if p.endswith(".xlsx") else "")
             for p in deliverables]
    return SimpleNamespace(ok=False, items=items)

  kw.update(recon=recon, acceptance=acceptance)
  state = await orchestrator.run(session, **kw)
  assert seen and all(ids == ["C-01", "C-02"] and has_ledger for ids, has_ledger in seen)
  build = phase_calls(llm, "build")
  rejection = user_texts(build[1]["messages"])[-1]
  assert "/app/output/calc.xlsx" in rejection and "missing IDs: C-02" in rejection
  assert "/app/output/memo.md" not in rejection
  assert state.done_rejections == 1  # sent back once, not up to max_done_rejections
  assert "incomplete" in session.final_message


# --- plan 07 Task 6: PASS goes stale when finalize fixups change a deliverable ----------------------


class Hashing(Recording):
  """Answers the deliverable hash exec with a digest per path that changes when `version` does."""

  version = 0

  async def exec(self, command, timeout_sec=120):
    self.execs.append(command)
    if "__STAMP_HASH__" in command:
      lines = []
      for n, p in enumerate(DELIVERABLES):
        lines += [f"@@{n}", f"{'ab' * 32 if 'calc' not in p else str(self.version) * 64}  {p}", "10"]
      return {"exit_code": 0, "output": "\n".join(lines)}
    return {"exit_code": 0, "output": ""}


async def _stale_run(tmp_path, monkeypatch, change: bool):
  session = Hashing(instruction=INSTRUCTION, workdir="/app", time_left=TOTAL)

  async def fixups(sess, ws, deliverables, cfg=None):
    if change:
      sess.version += 1
    return ["rebuilt calc.xlsx"] if change else []

  from stamp import verify

  monkeypatch.setattr(verify, "finalize", fixups)
  session, llm, clock, calls, kw = make(tmp_path, [{"text": "plan"}, {"text": "done"}], session=session)
  return session, await orchestrator.run(session, **kw)


async def test_pass_dropped_when_finalize_changes_a_deliverable(tmp_path, monkeypatch):
  session, state = await _stale_run(tmp_path, monkeypatch, change=True)
  assert state.verify_passed is None
  assert "PASS" not in session.final_message
  assert "deliverables changed after verification (finalize fixups): /app/output/calc.xlsx" in session.final_message
  assert sum("__STAMP_HASH__" in c for c in session.execs) == 2  # one at verify, one after the fixups


async def test_pass_kept_when_finalize_changes_nothing(tmp_path, monkeypatch):
  session, state = await _stale_run(tmp_path, monkeypatch, change=False)
  assert state.verify_passed is True and "Independent verification: PASS." in session.final_message
  assert "changed after verification" not in session.final_message
