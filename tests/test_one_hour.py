"""Behaviour added with the 1 h soft limit: parallel calls, soft limits, fix-round safety, honest gates."""

from __future__ import annotations

import asyncio
import dataclasses
import io
import json
import os
import time
import zipfile
from types import SimpleNamespace

import pytest

from stamp import orchestrator, taskbridge, verify
from stamp.agent import WRAP_UP_MESSAGE, Agent
from stamp.config import Config
from stamp.context import History
from stamp.ledger import Ledger
from stamp.llm import Reply, Speed, ToolCall, Usage
from stamp.tools import Toolbox, ToolResult
from tests.fakes import ExecSession, FakeSession
from tests.test_orchestrator import DELIVERABLES, TOTAL, Briefing, make, phase_calls, user_texts


class Scripted:
  """LLM double: replies in order, then "done"."""

  def __init__(self, *replies):
    self.replies, self.n = list(replies), 0

  async def chat(self, messages, tools, **kw):
    self.n += 1
    return self.replies.pop(0) if self.replies else say("done")


def say(text, finish="stop"):
  return Reply(text, [], Usage(), finish, {"role": "assistant", "content": text or None})


def call(*calls):
  tcs = [ToolCall(f"c{n}", name, args) for n, (name, args) in enumerate(calls)]
  return Reply("", tcs, Usage(), "tool_calls", {"role": "assistant", "content": None})


def agent_for(tmp_path, llm, toolbox, **knobs):
  cfg = Config(out_dir=str(tmp_path / "out"), ws_root=str(tmp_path / "ws"), **knobs)
  return Agent(llm, toolbox, cfg, FakeSession(), History(cfg))


async def go(agent, role="rw"):
  return await agent.run("s", "u", role=role, effort="low", deadline=time.monotonic() + 600)


class Slow:
  """Tools that take 50 ms and record how many run at once and in which order they start and end."""

  def __init__(self):
    self.now = self.peak = 0
    self.log = []

  def schemas(self, role):
    return []

  async def call(self, name, args, deadline):
    self.now += 1
    self.peak = max(self.peak, self.now)
    self.log.append(("start", args["k"]))
    await asyncio.sleep(0.05 if args["k"] else 0.1)
    self.log.append(("end", args["k"]))
    self.now -= 1
    return ToolResult(f"result {args['k']}")


# --- parallel tool calls -------------------------------------------------------------------------


async def test_reads_run_in_parallel_and_keep_call_order(tmp_path):
  tb = Slow()
  a = agent_for(tmp_path, Scripted(call(*[("read_file", {"k": k}) for k in range(6)])), tb)
  await go(a)
  assert tb.peak == 4  # cfg.parallel_tools
  tools = [m for m in a.history.messages if m["role"] == "tool"]
  assert [m["content"].split("\n")[0] for m in tools] == [f"result {k}" for k in range(6)]
  assert [m["tool_call_id"] for m in tools] == [f"c{k}" for k in range(6)]


async def test_a_write_waits_for_the_reads_before_it_and_blocks_those_after(tmp_path):
  tb = Slow()
  await go(agent_for(tmp_path, Scripted(call(("read_file", {"k": 0}), ("read_file", {"k": 1}), ("bash", {"k": 2}),
                                             ("read_file", {"k": 3}), ("read_file", {"k": 4}))), tb))
  start2, end2 = tb.log.index(("start", 2)), tb.log.index(("end", 2))
  assert max(tb.log.index(("end", 0)), tb.log.index(("end", 1))) < start2
  assert end2 < min(tb.log.index(("start", 3)), tb.log.index(("start", 4)))


async def test_scripts_are_parallel_only_for_read_only_roles(tmp_path):
  for role, knobs, peak in (("rw", {}, 1), ("ro", {}, 3), ("ro", {"parallel_tools": 1}, 1)):
    tb = Slow()
    await go(agent_for(tmp_path, Scripted(call(*[("hpython", {"k": k}) for k in range(3)])), tb, **knobs), role=role)
    assert tb.peak == peak, (role, knobs)


async def test_cancel_in_a_parallel_batch_stops_the_siblings(tmp_path):
  finished = []

  class TB(Slow):
    async def call(self, name, args, deadline):
      if args["k"] == 0:
        raise taskbridge.Cancelled()
      await asyncio.sleep(0.05)
      finished.append(args["k"])

  with pytest.raises(taskbridge.Cancelled):
    await go(agent_for(tmp_path, Scripted(call(("read_file", {"k": 0}), ("read_file", {"k": 1}))), TB()))
  await asyncio.sleep(0.1)
  assert finished == []


# --- cut-off replies and the error breaker -----------------------------------------------------------


async def test_cut_or_empty_reply_is_not_done(tmp_path):
  llm = Scripted(say("", "length"), say(""), say("Delivered memo.md."))
  a = agent_for(tmp_path, llm, Slow())
  assert await go(a) == "Delivered memo.md."
  assert llm.n == 3
  assert all(m.get("content") for m in a.history.messages if m["role"] == "assistant")
  assert "cut off at the output limit" in a.history.messages[3]["content"]
  llm = Scripted(*[say("")] * 10)
  assert await go(agent_for(tmp_path, llm, Slow())) == ""
  assert llm.n == 4, "the nudges are bounded"


async def test_the_thinking_of_a_reply_that_hit_the_output_limit_is_given_back(tmp_path):
  """D1f: two replies of 6,144 tokens were all thinking; 13 minutes of work was lost."""
  spent = dataclasses.replace(say("", "length"), thinking="x" * 20000 + " zone 3 needs 20 gage")
  a = agent_for(tmp_path, Scripted(spent, say("Delivered memo.md.")), Slow())
  await go(a)
  told = a.history.messages[3]["content"]
  assert "zone 3 needs 20 gage" in told and "output limit" in told and len(told) < 10000



async def test_failing_commands_trip_the_breaker(tmp_path):
  class Shell(Slow):
    async def call(self, name, args, deadline):
      return ToolResult(args["out"])

  def runs(n, out):
    return [call(("bash", {"out": out(k), "k": k})) for k in range(n)]

  llm = Scripted(*runs(40, lambda k: f"line {k}\nKeyError: 'span'\n[exit code 1]"))
  a = agent_for(tmp_path, llm, Shell())
  await go(a)
  assert llm.n == 12
  assert sum("same error has occurred" in str(m["content"]) for m in a.history.messages) == 3
  llm = Scripted(*runs(15, lambda k: "(no output)\n[exit code 1]"))  # different greps without a match
  await go(agent_for(tmp_path, llm, Shell()))
  assert llm.n == 16


# --- soft limits -----------------------------------------------------------------------------------


async def test_soft_limit_is_extended_once_for_an_unfinished_deliverable(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path, [{"text": "plan"}, {"text": "", "tool_calls": [{"name": "bash", "arguments": {"command": "x"}}]},
                 {"text": "Finished in the extension."}, {"text": "unused"}],
      accept=[False], time_left=21600.0)  # unfinished at the soft limit, fine after the extension

  async def exec_advances(command, timeout_sec=120):
    session.execs.append(command)
    clock["t"] = max(clock["t"], clock["start"] + TOTAL)  # the command outlives the soft limit
    return {"exit_code": 0, "output": ""}

  session.exec = exec_advances
  state = await orchestrator.run(session, **kw)
  assert state.path.count("build") == 1 and state.path[-2:] == ["finalize", "done"]
  asked = [t for t in user_texts(phase_calls(llm, "build")[-1]["messages"]) if "one extension of about 10 minutes" in t]
  assert len(asked) == 1 and DELIVERABLES[0] in asked[0]
  assert "extended by 10 minutes" in session.final_message and "Finished in the extension." in session.final_message


@pytest.mark.parametrize("accept,time_left,grace", [([True] * 6, 21600.0, 600), ([False] * 6, 3600.0, 600), ([False] * 6, 21600.0, 0)])
async def test_no_extension_when_finished_or_out_of_time_or_off(tmp_path, accept, time_left, grace):
  session, llm, clock, calls, kw = make(
      tmp_path, [{"text": "plan"}, {"text": "", "tool_calls": [{"name": "bash", "arguments": {"command": "x"}}]}, {"text": "d"}],
      accept=accept, time_left=time_left, cfg=Config(fake_llm=True, soft_grace_sec=grace))

  async def exec_advances(command, timeout_sec=120):
    clock["t"] = clock["start"] + TOTAL
    return {"exit_code": 0, "output": ""}

  session.exec = exec_advances
  await orchestrator.run(session, **kw)
  assert "extended by" not in session.final_message


async def test_cost_limit_ends_new_work(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path, [{"text": "plan"}, {"text": "done"}, {"text": "unexpected fix"}], verify=[["1. gap"]],
      cfg=Config(fake_llm=True, max_cost_usd=5.0))
  llm.cost_usd = 5.5
  state = await orchestrator.run(session, **kw)
  assert state.fix_rounds == 0
  assert any("cost budget" in t for t in user_texts(phase_calls(llm, "build")[0]["messages"]))
  assert "cost budget of $5 was reached" in session.final_message


# --- fix rounds --------------------------------------------------------------------------------------


async def test_final_message_keeps_the_findings_after_a_short_fix_reply(tmp_path):
  findings = "Settlement is 82 mm against a 25 mm limit, so Block C fails; aggregate piers are recommended (memo section 4)."
  session, llm, clock, calls, kw = make(
      tmp_path, [{"text": "plan"}, {"text": findings}, {"text": "Fixed clause no."}, {"text": "Fixed typo."}],
      verify=[["1. gap"], ["2. gap"], []])
  await orchestrator.run(session, **kw)
  final = session.final_message
  assert findings in final and "Fixed typo." in final
  assert final.count("Earlier summary") == 1


async def test_a_file_broken_by_a_fix_round_is_restored(tmp_path):
  state_of = {"calc": "ok"}
  session, llm, clock, calls, kw = make(
      tmp_path, [{"text": "plan"}, {"text": "done"}, {"text": "rewrote calc.xlsx"}], verify=[["1. gap"], []])

  async def acceptance(sess, ws, deliverables):
    items = [(p, state_of["calc"] if "calc" in p else "ok", "") for p in deliverables]
    return SimpleNamespace(ok=all(s == "ok" for _, s, _ in items), items=items)

  async def execute(command, timeout_sec=120):
    session.execs.append(command)
    if "echo STAMP_KEPT" in command:
      state_of["calc"] = "error"  # what the fix round is about to do to the file
      return {"exit_code": 0, "output": "STAMP_KEPT\n"}
    if command.startswith("[ -e /tmp/stamp-keep/0 ]"):
      state_of["calc"] = "ok"
    return {"exit_code": 0, "output": ""}

  kw["acceptance"], session.exec = acceptance, execute
  state = await orchestrator.run(session, **kw)
  assert state.acceptance.ok and "the version from before it was restored: /app/output/calc.xlsx" in session.final_message
  restore = [c for c in session.execs if c.startswith("[ -e /tmp/stamp-keep/0 ]")]
  assert len(restore) == 1 and "memo.md" not in restore[0]


# --- honest gates ------------------------------------------------------------------------------------


def _xlsx(*rows):
  import openpyxl

  wb, buf = openpyxl.Workbook(), io.BytesIO()
  for row in rows:
    wb.active.append(row)
  wb.save(buf)
  return buf.getvalue()


def _docx(*paras):
  import docx

  d, buf = docx.Document(), io.BytesIO()
  d.add_heading("Settlement memo", 1)
  for p in paras:
    d.add_paragraph(p)
  d.save(buf)
  return buf.getvalue()


PROSE = "The long-term settlement of footing F-3 is 82 mm, which exceeds the 25 mm limit in specification section 31 20 00."


@pytest.mark.parametrize("name,data,stub", [
    ("a.xlsx", _xlsx(["ID", "Load", "Result"]), True), ("b.xlsx", _xlsx(["ID", "Load"], ["F1", 12.5]), False),
    ("c.docx", _docx("TBD"), True), ("d.docx", _docx(PROSE), False),
    ("e.csv", b"id,load\n", True), ("f.csv", b"id,load\nF1,3\n", False),
    ("g.md", b"# Memo\n## Basis\nTo be completed.\n", True), ("h.md", ("# Memo\n" + PROSE).encode(), False),
])
def test_placeholder_detection(tmp_path, name, data, stub):
  from toolkit.engcalc import selfcheck

  (tmp_path / name).write_bytes(data)
  assert selfcheck.check(tmp_path / name)[0] is True
  assert bool(selfcheck.placeholder(tmp_path / name)) is stub


async def test_header_only_workbook_in_the_zip_is_a_placeholder():
  buf = io.BytesIO()
  with zipfile.ZipFile(buf, "w") as z:
    z.writestr("schedule.xlsx", _xlsx(["ID", "Load"]))
    z.writestr("memo.docx", _docx(PROSE))
  path = "/app/output/submission.zip"
  session = ExecSession(workdir="/app")
  session.files[path] = buf.getvalue()
  session.on("__STAMP_STAT__", lambda c: f"0 file {len(buf.getvalue())}", anywhere=True)
  session.on("python3 -c", lambda c: "None\nschedule.xlsx\nmemo.docx\n")
  report = await verify.acceptance(session, None, [path])
  assert not report.ok and report.items[0][1] == "placeholder"
  assert "schedule.xlsx" in report.items[0][2] and "memo.docx" not in report.items[0][2]


async def test_placeholder_is_sent_back_without_a_model_verifier(tmp_path):
  from stamp.graph import deliverables_exist

  report = SimpleNamespace(ok=False, items=[("/a.xlsx", "placeholder", "every sheet is empty"), ("/b.md", "ok", "")])
  assert deliverables_exist(report)
  assert not deliverables_exist(SimpleNamespace(ok=False, items=[("/a.xlsx", "missing", "")]))
  session, llm, clock, calls, kw = make(tmp_path, [{"text": "plan"}, {"text": "done"}, {"text": "done"}, {"text": "done"}])

  async def acceptance(sess, ws, deliverables):
    return report

  kw["acceptance"] = acceptance
  state = await orchestrator.run(session, **kw)
  assert state.done_rejections == 3 and state.skeleton_directive_sent is False
  assert state.fix_rounds == 2 and calls["verify"] == [], "code already knows what is unfinished"


async def test_only_mcp_writes_count_as_work(tmp_path):
  session = FakeSession(workdir="/app")
  session.mcp_servers = [{"name": "apps", "url": "http://x"}]
  tb = Toolbox(session, Config(out_dir=str(tmp_path), ws_root=str(tmp_path)))

  class Client:
    async def call_tool(self, tool, args):
      return {"content": [{"type": "text", "text": "ok"}]}

  tb._clients["apps"] = Client()
  tb._catalog = [{"name": "sync_box", "server": "apps", "annotations": {"readOnlyHint": False}},
                 {"name": "update_view", "server": "apps", "annotations": {"readOnlyHint": True}}]
  until = time.monotonic() + 60

  async def used(tool, how="mcp_call"):
    before = tb.mcp_writes
    text = (await tb.call(how, {"server": "apps", "tool": tool}, until)).text
    return tb.mcp_writes - before, text.startswith("error:")

  assert await used("list_emails") == (0, False) and await used("getMessage") == (0, False)
  assert await used("send_email") == (1, False) and await used("sync_box") == (1, False)
  assert await used("update_view") == (0, False), "the annotation beats the name"
  assert await used("list_emails", "mcp_read") == (0, False)
  assert await used("send_email", "mcp_read") == (0, True) and await used("mystery", "mcp_read") == (0, True)


async def test_read_file_shows_the_container_version(tmp_path):
  import hashlib

  local, new = tmp_path / "ws" / "out.xlsx", _xlsx(["NEW", 1])
  local.parent.mkdir()
  local.write_bytes(_xlsx(["OLD", 1]))
  session = ExecSession(workdir="/app")
  session.files["/app/out.xlsx"] = new
  remote = {"out": hashlib.sha256(new).hexdigest() + "  /app/out.xlsx"}
  session.on("if [ -f ", lambda c: remote["out"])
  ws = SimpleNamespace(local=lambda p: str(local))
  tb = Toolbox(session, Config(out_dir=str(tmp_path / "o"), ws_root=str(tmp_path)), ws)
  read = lambda: tb.call("read_file", {"path": "/app/out.xlsx"}, time.monotonic() + 60)
  text = (await read()).text
  assert "NEW" in text and "OLD" not in text and "mirror copy differs" in text
  assert b"OLD" not in new and "OLD" in str(_cells(local)), "unpushed mirror work is not overwritten"
  local.write_bytes(new)
  assert "mirror copy" not in (await read()).text
  n = len(session.execs)
  await read()
  assert len(session.execs) == n, "no second probe while nothing has written"
  await tb.call("bash", {"command": "true"}, time.monotonic() + 60)
  remote["out"] = "STAMP_ABSENT"
  assert "not in the task container yet" in (await read()).text


def _cells(path):
  import openpyxl

  return [[c.value for c in r] for r in openpyxl.load_workbook(path).active.iter_rows()]


async def test_verifier_gets_the_zip_unpacked_and_cannot_edit_the_ledger(tmp_path):
  root = tmp_path / "ws"
  root.mkdir()
  with zipfile.ZipFile(root / "submission.zip", "w") as z:
    z.writestr("calc.csv", "id,load\nF1,3\n")

  class WS:
    pulled = []

    def __init__(self):
      self.root = str(root)

    async def pull(self, path):
      self.pulled.append(path)
      return "pulled"

    def local(self, path):
      return str(root / "submission.zip")

  staged = await verify.stage(WS(), ["/app/output/submission.zip", "/app/output/data/"])
  target = staged["/app/output/submission.zip"]
  assert WS.pulled == ["/app/output/submission.zip"]
  assert open(f"{target}/calc.csv").read().startswith("id,load")
  report = verify.Report(True, [("/app/output/submission.zip", "ok", "1 members")], staged=staged)
  assert target in report.listing_md()
  tools = verify._VerifierTools(SimpleNamespace(call=None))
  out = await tools.call("ledger", {"action": "update", "id": "H1", "status": "met"}, 0)
  assert out.text.startswith("error:")


# --- parallel readers (STAMP_READERS) ------------------------------------------------------------------


async def test_read_docs_fans_out_to_read_only_agents(tmp_path):
  ask = {"name": "read_docs", "arguments": {"tasks": [
      {"question": "What is the bearing limit?", "paths": ["/app/geo.pdf"]}, {"question": "Which code year?", "paths": []}]}}
  session, llm, clock, calls, kw = make(
      tmp_path, [{"text": "", "tool_calls": [ask]}, {"text": "3000 psf (geo.pdf p.4)"}, {"text": "not found"},
                 {"text": "plan"}, {"text": "done"}], cfg=Config(fake_llm=True, readers=True))
  await orchestrator.run(session, **kw)
  readers = phase_calls(llm, "read")
  assert len(readers) == 2
  names = {t["function"]["name"] for t in readers[0]["tools"]}
  assert names == {"read_file", "view_image", "hpython", "doc_find", "doc_neighbors"}
  assert all(len(r["messages"]) <= 3 for r in readers), "each reader starts from its own history"
  result = [m for m in phase_calls(llm, "plan")[-1]["messages"] if m["role"] == "tool"][0]["content"]
  assert "3000 psf (geo.pdf p.4)" in result and "Which code year?" in result


def test_read_docs_is_off_by_default(tmp_path):
  tb = Toolbox(FakeSession(), Config(out_dir=str(tmp_path)))
  assert "read_docs" not in {s["function"]["name"] for s in tb.schemas("rw")}


async def test_one_long_reply_cannot_leave_a_phase_without_a_result(tmp_path):
  """Colab run 2026-12-24: the planner's last reply ran into the deadline and the plan was empty."""
  from stamp.llm import CutOff

  class Slow:
    seen = []

    async def chat(self, messages, tools, *, tool_choice, effort, deadline, max_output_tokens, **kw):
      self.seen.append((tool_choice, effort, max_output_tokens))
      if tool_choice != "none":
        await asyncio.sleep(max(0, deadline - time.monotonic()))
        raise CutOff()
      self.asked = messages[-1]["content"]
      return say("# Plan\n1. deck gauge")

  llm = Slow()
  a = agent_for(tmp_path, llm, Slow2())
  out = await a.run("s", "u", role="ro", effort="high", deadline=time.monotonic() + 9, wrap_up="write the plan, {secs} s")
  assert llm.asked.startswith("write the plan, ")
  assert out.startswith("# Plan") and [c[0] for c in llm.seen] == ["auto", "none"]
  assert llm.seen[1][1:] == ("low", 6000)


async def test_a_pause_waits_for_the_running_reply_and_its_tool_call(tmp_path):
  """Colab run 2026-12-24 09:21: the skeleton window ended while the model was 5 minutes into writing a file."""
  class Writer:
    n = 0

    async def chat(self, messages, tools, *, deadline, **kw):
      self.n += 1
      await asyncio.sleep(min(0.4, max(0, deadline - time.monotonic())))
      return call(("write_file", {"k": self.n}))

  llm, tools = Writer(), Slow()
  a = agent_for(tmp_path, llm, tools)
  now = time.monotonic()
  await a.run("s", "u", role="rw", effort="medium", deadline=now + 60, pause_at=now + 0.2)
  assert a.paused and llm.n == 1 and tools.log == [("start", 1), ("end", 1)]


async def test_a_cut_off_reply_is_not_lost(tmp_path):
  """Colab run 2026-12-24 09:21: the planner thought for 5 minutes, was cut off, and started from nothing."""
  from stamp.llm import CutOff

  class Slow:
    async def chat(self, messages, tools, *, tool_choice, deadline, **kw):
      self.messages = [str(m["content"]) for m in messages]
      await asyncio.sleep(max(0, deadline - time.monotonic()))
      raise CutOff("drift governs at 48 psf. " * 20, "R1 | hard | 48 psf" if tool_choice == "none" else "")

  llm = Slow()
  a = agent_for(tmp_path, llm, Slow2())
  out = await a.run("s", "u", role="ro", effort="high", deadline=time.monotonic() + 9, wrap_up="write the plan, {secs} s")
  assert any("cut off by the clock" in m and "drift governs at 48 psf" in m for m in llm.messages)
  assert out == "R1 | hard | 48 psf", "an unfinished wrap-up is returned"


async def test_a_lost_file_makes_the_next_one_shorter(tmp_path, monkeypatch):
  from stamp import agent as agent_mod
  from stamp.llm import CutOff

  monkeypatch.setattr(agent_mod, "LOST_SEC", 0)

  class Long:
    async def chat(self, messages, tools, *, deadline, **kw):
      raise CutOff()

  a = agent_for(tmp_path, Long(), Slow2())
  await a._chat([], "medium", "auto", "build", time.monotonic() + 60)
  assert "Write it in parts" in a.history.messages[-1]["content"]


class Slow2:
  def schemas(self, role):
    return []


# --- findings of the first scored Colab run (roof-deck-design, 2026-12-24) -------------------------------


async def test_the_extension_also_covers_a_run_that_ends_in_verification(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path, [{"text": "plan"}, {"text": "done"}, {"text": "Finished in the extension."}],
      verify=[["1. gap"], []], accept=[True, False], time_left=21600.0)
  orig = kw["verifier"]

  async def verifier(*a, **k):
    clock["t"] = max(clock["t"], clock["start"] + 0.93 * TOTAL)  # no time for a fix round, before the hard cut
    return await orig(*a, **k)

  kw["verifier"] = verifier
  state = await orchestrator.run(session, **kw)
  assert "extended by 10 minutes" in session.final_message and "Finished in the extension." in session.final_message
  assert state.path.count("build") == 2


async def test_missing_deliverables_skip_the_model_verifier(tmp_path):
  session, llm, clock, calls, kw = make(
      tmp_path, [{"text": "plan"}, {"text": "done"}, {"text": "wrote them"}],
      accept=[False, True, True, True], cfg=Config(fake_llm=True, max_done_rejections=0))
  state = await orchestrator.run(session, **kw)
  assert state.path[:7] == ["recon", "plan", "skeleton", "build", "recompute", "verify", "fix"]
  assert len(calls["verify"]) == 1 and state.verify_passed is True, "only the delivered version is verified"
  assert "unfinished: /app/output/calc.xlsx" in user_texts(phase_calls(llm, "build")[-1]["messages"])[-1]


async def test_zip_without_the_named_files_is_partial():
  from stamp import recon
  from stamp.graph import deliverables_exist

  text = ("Read task.md. Write output/submission.zip holding deck_design.xlsx, roof_plan.dxf and register.xlsx. "
          "Loads are in loads.csv; the blank register.xlsx is in templates/.")
  tree = ["/w/task.md", "/w/project/loads.csv", "/w/templates/register.xlsx"]
  names = recon.required_files(text, tree)
  assert names == ["deck_design.xlsx", "roof_plan.dxf", "register.xlsx"]
  buf = io.BytesIO()
  with zipfile.ZipFile(buf, "w") as z:
    z.writestr("deck_design.xlsx", _xlsx(["zone", "gage"], ["Z1", 20]))
  path = "/w/output/submission.zip"
  session = ExecSession(workdir="/w")
  session.files[path] = buf.getvalue()
  session.on("__STAMP_STAT__", lambda c: f"0 file {len(buf.getvalue())}", anywhere=True)
  session.on("python3 -c", lambda c: "None\ndeck_design.xlsx\n")
  report = await verify.acceptance(session, None, [path], required_files=names)
  assert report.items[0][1] == "partial" and "roof_plan.dxf, register.xlsx" in report.items[0][2]
  assert not deliverables_exist(report)
  assert (await verify.acceptance(session, None, [path], required_files=names[:1])).ok


async def test_wrong_path_gets_a_suggestion(tmp_path):
  root = tmp_path / "ws"
  (root / "project" / "30_structural").mkdir(parents=True)
  (root / "project" / "30_structural" / "LAT-2026-003_Lateral_Analysis_Report.pdf").write_bytes(b"x")
  session = FakeSession(workdir="/w")

  async def read_file(path):
    raise taskbridge.TaskError(f"could not read {path}: no such file or directory")

  session.read_file = read_file
  ws = SimpleNamespace(local=lambda p: None, mirrored=True, root=str(root), workdir="/w")
  tb = Toolbox(session, Config(out_dir=str(tmp_path / "o")), ws)
  out = await tb.call("read_file", {"path": "/filesystem/project/Lateral_Analysis_Report.pdf"}, time.monotonic() + 60)
  assert out.text.startswith("error:")
  assert "Did you mean: /w/project/30_structural/LAT-2026-003_Lateral_Analysis_Report.pdf" in out.text


async def test_a_tool_call_written_as_text_is_not_an_answer(tmp_path):
  """gemini-3.6-flash, 2026-12-24."""
  llm = Scripted(say('[call:read_file{path:"/app/a.txt"}, call:read_file{path:"/app/b.txt"}]'), say("M = 156 kNm"))
  a = agent_for(tmp_path, llm, Slow())
  assert await go(a) == "M = 156 kNm" and "written as text" in a.history.messages[3]["content"]
  assert await go(agent_for(tmp_path, Scripted(say("Call: the owner asked for 3 spans.")), Slow())) == "Call: the owner asked for 3 spans."


class SlowModel(Scripted):
  """Speeds of run D1f: a T4 that reads 492 and writes 16 tokens a second, 39k tokens in the conversation."""

  def __init__(self, *replies):
    super().__init__(*replies)
    self.speed, self.asked = Speed(), []
    self.speed.see(Usage(36081, 0, 20), 73.3)
    self.speed.see(Usage(39121, 39056, 2014), 121.8)

  async def chat(self, messages, tools, **kw):
    self.asked.append((kw["tool_choice"], kw["deadline"] - time.monotonic(), kw["max_output_tokens"]))
    return await super().chat(messages, tools, **kw)


def read_once():
  return dataclasses.replace(call(("read_file", {"k": 1})), usage=Usage(39000, 38900, 61))


async def test_a_plan_gets_the_time_to_read_the_prompt_again_and_to_be_written(tmp_path):
  llm = SlowModel(read_once(), say("plan"))
  a = agent_for(tmp_path, llm, Slow(), effort_wrap_up="none")
  await a.run("s", "u", role="ro", effort="high", deadline=time.monotonic() + 432, wrap_up="write the plan, {secs} s")
  left = 432 - llm.asked[1][1]  # what remains for the plan itself when the thinking is cut
  assert 39061 / 492 + 1500 / 16.6 < left < 0.6 * 432
  # the wrap-up call itself: its answer ends before the clock does
  llm = SlowModel(read_once(), say("plan"))
  a = agent_for(tmp_path, llm, Slow(), effort_wrap_up="none")
  a._size = 39061
  reread, _ = a._wrap_cost("high", "none")
  assert reread == pytest.approx(79.4, abs=1) and a._wrap_cost("none", "none")[0] == 0
  assert a._fitting(181 - reread) / llm.speed.write < 181 - reread
  assert a._fitting(-5) == 300


async def test_the_builder_loses_no_time_to_a_long_last_message(tmp_path):
  llm = SlowModel(read_once(), say("done"))
  a = agent_for(tmp_path, llm, Slow(), effort_wrap_up="none")
  await a.run("s", "u", role="rw", effort="medium", deadline=time.monotonic() + 1800)
  assert 1800 - llm.asked[1][1] == pytest.approx(105, abs=2)


async def test_wrap_up_asks_each_role_for_its_own_result(tmp_path, monkeypatch):
  """Colab run 2026-12-24 07:18: the planner was asked what it had delivered and wrote a status report as the plan."""
  asked, real = {}, Agent.run

  async def run(self, *a, **kw):
    asked[kw["phase"]] = kw.get("wrap_up", WRAP_UP_MESSAGE).format(secs=9)
    return await real(self, *a, **kw)

  monkeypatch.setattr(Agent, "run", run)
  session, _, _, _, kw = make(tmp_path, [{"text": "R1 | hard | q <= 3000 psf | task.md\n\nCompute bearing first."},
                                         {"text": "done"}, {"text": "PASS"}])
  kw["verifier"] = verify.verifier
  await orchestrator.run(session, **kw)
  assert "plan.md" in asked["plan"] and "R1 | hard |" in asked["plan"]
  assert "`PASS` or `GAPS`" in asked["verify"]
  assert "what was delivered" in asked["build"] and "what was delivered" not in asked["plan"] + asked["verify"]
  rows = json.loads((tmp_path / "out" / "ledger.json").read_text())
  assert [(r["id"], r["hard"], r["requirement"]) for r in rows] == [("R1", True, "q <= 3000 psf")]


def test_ledger_rows_from_a_plan_written_without_tools(tmp_path):
  led = Ledger(str(tmp_path / "ledger.json"))
  led.apply("add", id="R2", requirement="kept as recorded", hard=True)
  text = ("## Constraints\nR1 | hard | Deflection <= L/240 | criteria.pdf p.3\n| R2 | soft | other | x |\n"
          "- **R3** | soft | Report in ft\nR4 has no fields\n")
  assert led.add_lines(text) == 2
  rows = {r.id: r for r in led.rows}
  assert rows["R1"].hard and rows["R1"].requirement == "Deflection <= L/240" and "criteria.pdf" in rows["R1"].source_text()
  assert rows["R2"].requirement == "kept as recorded"
  assert not rows["R3"].hard and rows["R1"].status == "open"
  assert led.add_lines("no rows here") == 0


async def test_a_repeated_read_tells_the_model_to_note_the_values(tmp_path):
  """Colab run 2026-12-24 07:18: after each trim the builder read the same four files again, 20 reads in 10 minutes."""
  session = FakeSession(workdir="/app")
  session.files["/app/a.txt"] = "\n".join(f"load case {i} = {i} kN" for i in range(400)).encode()
  session.files["/app/b.txt"] = b"other"
  read = lambda name: call(("read_file", {"path": name}))  # noqa: E731
  llm = Scripted(read("a.txt"), read("b.txt"), read("a.txt"), read("a.txt"))
  cfg = Config(out_dir=str(tmp_path / "out"), ws_root=str(tmp_path / "ws"), result_chars=2000)
  a = Agent(llm, Toolbox(session, cfg), cfg, session, History(cfg))
  await go(a)
  first, other, second, third = [m["content"] for m in a.history.messages if m["role"] == "tool"]
  assert "start_line" in first and "[harness]" not in first + other
  assert "read 2 of exactly this content" in second and "`note`" in second
  assert "read 3 of exactly this content" in third


def _run_locally(session):
  import subprocess

  def run(command):
    r = subprocess.run(["bash", "-c", command], capture_output=True, text=True)
    return {"exit_code": r.returncode, "output": r.stdout + r.stderr}

  return session.on("[ ! -s ", run)


async def test_zip_with_absolute_paths_and_a_stale_file_is_repaired(tmp_path):
  """Colab run 2026-12-24 07:18: all four files sat under filesystem/.../output/ and the filled register was never re-zipped."""
  out = (tmp_path / "output").resolve()
  out.mkdir()
  target, own = out / "submission.zip", str(out).strip("/")
  (out / "register.csv").write_text("id\n")
  (out / "notes.md").write_text("draft, not delivered")
  with zipfile.ZipFile(target, "w") as z:
    z.writestr(f"{own}/register.csv", "id\n")
    z.writestr(f"{own}/design/basis.md", PROSE)
    z.writestr("plan.dxf", "0")
  made = target.stat().st_mtime
  (out / "register.csv").write_text("id\nR1\n")
  (out / "plan.dxf").write_text("older, so the zip's own version stays")
  os.utime(out / "register.csv", (made + 5, made + 5))
  os.utime(out / "plan.dxf", (made - 5, made - 5))
  session = _run_locally(ExecSession(workdir=str(tmp_path)))
  notes = await verify.repair_zips(session, [str(target), str(out / "other.txt")])
  assert len(notes) == 1 and "2 file(s) moved" in notes[0] and "1 replaced" in notes[0]
  with zipfile.ZipFile(target) as z:
    assert {n: z.read(n).decode() for n in z.namelist()} == {
        "register.csv": "id\nR1\n", "design/basis.md": PROSE, "plan.dxf": "0"}
  before = target.read_bytes()
  assert await verify.repair_zips(session, [str(target)]) == [] and target.read_bytes() == before
  assert await verify.repair_zips(session, [str(out / "missing.zip")]) == []


def test_a_workbook_with_mostly_header_only_sheets_is_a_placeholder(tmp_path):
  import openpyxl
  from toolkit.engcalc import selfcheck

  def book(name, empty, full):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for n in range(empty + full):
      ws = wb.create_sheet(f"S{n}")
      ws.append(["ID", "Load"])
      if n >= empty:
        ws.append(["F1", 12.5])
    wb.save(tmp_path / name)
    return selfcheck.placeholder(tmp_path / name)

  assert "4 of 6 sheets" in book("a.xlsx", 4, 2) and "S0" in book("a.xlsx", 4, 2)
  assert book("b.xlsx", 1, 1) == "" and book("c.xlsx", 2, 3) == ""


def test_result_sheets_that_hold_only_zeros_are_a_placeholder(tmp_path):
  """D1f: three result sheets of zeros were delivered as a finished design."""
  import openpyxl
  from toolkit.engcalc import selfcheck

  def book(*sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for n, rows in enumerate(sheets):
      ws = wb.create_sheet(f"S{n}")
      for row in rows:
        ws.append(row)
    wb.save(tmp_path / "a.xlsx")
    return selfcheck.placeholder(tmp_path / "a.xlsx")

  head = ["zone", "demand", "capacity", "ratio"]
  zeros = [head] + [[f"Z{n}", 0, 0.0, 0] for n in range(4)]
  real = [head] + [[f"Z{n}", 0, 210.5, 0] for n in range(4)]
  told = book(zeros, zeros, real)
  assert "S0, S1" in told and "S2" not in told and "never invent" in told
  assert book(zeros) and not book(real, real)
  assert not book(zeros, real), "one table may be zero for a reason"
  assert not book([head, ["Z1", 0, 0, 0]], [head, ["Z1", 0, 0, 0]], real), "too few cells to tell"
