"""Acceptance gate, verdict parsing, finalize fixups, and Cancelled propagation through the agent."""

from __future__ import annotations

import io
import json
import time
import zipfile
from types import SimpleNamespace

import pytest

from stamp import taskbridge, verify
from stamp.agent import Agent
from stamp.config import Config
from stamp.context import History
from stamp.ledger import Ledger
from stamp.llm import LLM
from tests.fakes import ExecSession, FakeSession, write_script


def _stat_handler(table: dict[str, str]):
  """Answers the combined stat command with one line per listed path, keyed by index."""

  def fn(command: str) -> str:
    lines = []
    for n, (path, answer) in enumerate(table.items()):
      assert verify.sq(path) in command, f"{path} not probed literally"
      lines.append(f"{n} {answer}")
    return "\n".join(lines)

  return fn


# --- acceptance --------------------------------------------------------------------------------


async def test_acceptance_checks_every_listed_path(tmp_path):
  deliverables = [
      "/app/output/calc.xlsx",
      "/filesystem/filesystem/output/calc.xlsx",  # the mirrored-path quirk: checked literally
      "output/notes.md",  # relative to workdir
      "/app/output/data/",  # directory: ok when non-empty
      "/app/output/report.docx",
  ]
  session = ExecSession(workdir="/app")
  session.on("__STAMP_STAT__", _stat_handler({
      "/app/output/calc.xlsx": "file 2048",
      "/filesystem/filesystem/output/calc.xlsx": "missing",
      "/app/output/notes.md": "file 12",
      "/app/output/data/": "dir 3",
      "/app/output/report.docx": "file 0",
  }), anywhere=True)
  session.files["/app/output/notes.md"] = b"# notes\n" + b"The footing bears on clay at 2850 psf against a limit of 3000 psf.\n"
  # harness-side check of the xlsx: a real workbook is pulled through read_file
  import openpyxl

  wb = openpyxl.Workbook()
  wb.active["A1"] = "=1+1"
  buf = io.BytesIO()
  wb.save(buf)
  session.files["/app/output/calc.xlsx"] = buf.getvalue()

  report = await verify.acceptance(session, None, deliverables)

  assert [p for p, _, _ in report.items] == deliverables, "every path, in order, exactly as listed"
  status = {p: s for p, s, _ in report.items}
  assert status["/app/output/calc.xlsx"] == "ok"
  assert status["/filesystem/filesystem/output/calc.xlsx"] == "missing"
  assert status["output/notes.md"] == "ok", "reported under the path as listed"
  assert status["/app/output/data/"] == "ok"
  assert status["/app/output/report.docx"] == "empty"
  assert report.ok is False
  assert len([c for c in session.execs if "__STAMP_STAT__" in c]) == 1, "one stat exec for all paths"
  assert "stat -c %s" in session.execs[0]


async def test_zip_integrity_failure_reported():
  session = ExecSession(workdir="/app")
  session.on("__STAMP_STAT__", _stat_handler({
      "/app/output/good.zip": "file 300", "/app/output/bad.zip": "file 300"}), anywhere=True)

  def zipcheck(command: str):
    if "good.zip" in command:
      return "None\ncalc.xlsx\nmemo.md\n"
    return "memo.md\n"  # testzip() named a corrupt member

  session.on("python3 -c", zipcheck)
  report = await verify.acceptance(session, None, ["/app/output/good.zip", "/app/output/bad.zip"])
  items = {p: (s, d) for p, s, d in report.items}
  assert items["/app/output/good.zip"][0] == "ok"
  assert "2 members" in items["/app/output/good.zip"][1]
  assert report.members["/app/output/good.zip"] == ["calc.xlsx", "memo.md"]
  assert items["/app/output/bad.zip"][0] == "error"
  assert "corrupt member memo.md" in items["/app/output/bad.zip"][1]
  assert report.ok is False
  assert any("zipfile" in c and "testzip" in c for c in session.execs)


async def test_acceptance_never_raises():
  class Broken(FakeSession):
    async def exec(self, command, timeout_sec=120):
      raise RuntimeError("socket closed")

  report = await verify.acceptance(Broken(workdir="/app"), None, ["/app/output/a.md"])
  assert report.ok is False
  assert report.items[0][0] == "/app/output/a.md" and report.items[0][1] == "error"
  assert report.items[0][2].startswith("error:")


# --- verdict parsing -----------------------------------------------------------------------------


def test_parse_verdict_forms():
  assert verify.parse_verdict("PASS\n- H1: q = 2850 psf <= 3000 (calc.xlsx!B7)").passed is True
  assert verify.parse_verdict("  pass - all constraints hold").passed is True
  g = verify.parse_verdict("GAPS\n1. calc.xlsx!B7: q = 3100 psf > 3000; reduce B.\n2. memo.md missing section 3.\n")
  assert g.passed is False and len(g.items) == 2 and g.items[0].startswith("calc.xlsx!B7")
  g = verify.parse_verdict("I could not open the file so I cannot say.")
  assert g is None, "prose without a verdict is not a gap for the builder"
  assert verify.parse_verdict("I have not yet produced any deliverables.\n- PASS/FAIL criteria unread\nPassing on.") is None
  g = verify.parse_verdict("Here is what I found.\n\n**Verdict: GAPS**\n1. a.xlsx: wrong unit")
  assert g.passed is False and g.items == ["a.xlsx: wrong unit"]
  assert verify.parse_verdict("PASS/FAIL list follows\n- all unread") is None
  assert verify.parse_verdict("") is None


def _agent(tmp_path, replies, session=None):
  cfg = Config(fake_llm=True, fake_script=write_script(tmp_path / "script.json", replies))
  cfg.out_dir, cfg.ws_root = str(tmp_path / "out"), str(tmp_path / "ws")
  session = session or FakeSession(workdir="/app")
  llm = LLM(cfg, session)
  from stamp.tools import Toolbox

  return Agent(llm, Toolbox(session, cfg), cfg, session, History(cfg)), llm


async def test_verifier_parses_pass_and_gaps(tmp_path):
  briefing = SimpleNamespace(markdown=lambda: "## Briefing\nfooting design")
  ledger = Ledger(str(tmp_path / "ledger.json"))
  ledger.apply("add", id="H1", text="q <= 3000 psf", hard=True)
  deliverables = ["/app/output/calc.xlsx"]
  report = verify.Report(True, [("/app/output/calc.xlsx", "ok", "1 sheets")], {})
  deadline = time.monotonic() + 600

  agent, llm = _agent(tmp_path, [{"text": "PASS\n- H1 holds: 2850 psf"}])
  agent.session.instruction = "Deliver the footing calculation."
  gaps = await verify.verifier(agent, briefing, ledger, deliverables, deadline, acceptance_report=report)
  assert gaps.passed is True and gaps.items == []
  call = llm.calls[-1]
  assert call["phase"] == "verify"
  assert all(t["function"]["name"] not in ("bash", "write_file") for t in call["tools"]), "read-only role"
  msgs = agent.history.messages
  assert msgs[1]["role"] == "user" and msgs[1]["content"] == agent.history.task, "fresh history"
  prompt = msgs[1]["content"]
  assert "footing design" in prompt and "q <= 3000 psf" in prompt
  assert agent.session.instruction in prompt
  assert "/app/output/calc.xlsx" in prompt and "1 sheets" in prompt

  agent, _ = _agent(tmp_path, [{"text": "GAPS\n1. calc.xlsx!B7 wrong unit.\n   convert to kN.\n2. memo.md missing."}])
  gaps = await verify.verifier(agent, briefing, ledger, deliverables, deadline)
  assert gaps.passed is False
  assert gaps.items == ["calc.xlsx!B7 wrong unit. convert to kN.", "memo.md missing."]


async def test_verifier_reads_verdict_tool_call(tmp_path):
  briefing = SimpleNamespace(markdown=lambda: "## Briefing")
  ledger = Ledger(str(tmp_path / "ledger.json"))
  deadline = time.monotonic() + 600
  agent, llm = _agent(tmp_path, [
      {"text": "checked", "tool_calls": [{"name": "report_verdict", "arguments": {
          "passed": False, "gaps": ["calc.xlsx!B7: 3100 psf > 3000", {"requirement_id": "H2", "file": "memo.md",
                                                                      "line": 12, "problem": "wrong clause"}]}}]},
      {"text": "should not be called"},
  ])
  gaps = await verify.verifier(agent, briefing, ledger, ["/app/output/calc.xlsx"], deadline)
  assert gaps.passed is False
  assert gaps.items[0] == "calc.xlsx!B7: 3100 psf > 3000"
  assert "H2" in gaps.items[1] and "memo.md" in gaps.items[1] and "wrong clause" in gaps.items[1]
  assert len(llm.calls) == 1, "the verdict call ends the verifier"
  names = [t["function"]["name"] for t in llm.calls[0]["tools"]]
  assert "report_verdict" in names and "write_file" not in names
  assert "report_verdict" in agent.history.messages[1]["content"]

  agent, _ = _agent(tmp_path, [{"text": "", "tool_calls": [{"name": "report_verdict", "arguments": {
      "passed": True, "gaps": []}}]}])
  gaps = await verify.verifier(agent, briefing, ledger, [], deadline)
  assert gaps.passed is True and gaps.items == []


async def test_verifier_sees_every_hard_row(tmp_path):
  ledger = Ledger(str(tmp_path / "ledger.json"))
  ledger.apply("add", id="H1", text="bearing q <= 3000 psf", hard=True)
  ledger.apply("add", id="H2", text="column size 24x24 in", hard=True, status="met", evidence="calc!B2")
  ledger.apply("add", id="H3", text="deflection L/360", hard=True, status="violated", evidence="L/300")
  ledger.apply("add", id="S1", text="use metric where convenient", hard=False)
  assert [r["id"] for r in ledger.open_hard()] == ["H1", "H3"]
  agent, _ = _agent(tmp_path, [{"text": "PASS"}])
  await verify.verifier(agent, SimpleNamespace(markdown=lambda: "## B"), ledger, [], time.monotonic() + 600)
  prompt = agent.history.messages[1]["content"]
  assert "bearing q <= 3000 psf" in prompt and "deflection L/360" in prompt
  assert "24x24" in prompt and "| H2 | met |" in prompt, "a row the builder marked met is still checked"
  assert "builder's own claims" in prompt and "metric where convenient" not in prompt


# --- world mode ------------------------------------------------------------------------------------


async def test_world_acceptance_uses_snapshot_diff():
  roots = ["/filesystem/", "/app/.apps_data"]
  listing = {"out": "100 1700000000.5 /filesystem/a.txt\n20 1700000001.0 /app/.apps_data/db.json\n"}
  session = ExecSession(workdir="/app")
  session.on("find ", lambda c: listing["out"])
  briefing = SimpleNamespace(deliverables=roots, kind="world", markdown=lambda: "")

  before = await verify.snapshot(session, roots)
  assert before == {"/filesystem/a.txt": (100, 1700000000.5), "/app/.apps_data/db.json": (20, 1700000001.0)}
  assert len(session.execs) == 1 and "-printf" in session.execs[0]
  assert all(verify.sq(r) in session.execs[0] for r in roots)

  session.final_message = "Updated /filesystem/ and /app/.apps_data as asked."
  report = await verify.world_acceptance(session, briefing, before)
  assert report.ok is False, "nothing changed and no MCP write"

  listing["out"] = "100 1700000000.5 /filesystem/a.txt\n33 1700000002.0 /app/.apps_data/db.json\n"
  report = await verify.world_acceptance(session, briefing, before)
  assert report.ok is True
  status = {p: (s, d) for p, s, d in report.items}
  assert status["/app/.apps_data"][0] == "ok" and "db.json" in status["/app/.apps_data"][1]
  assert status["/filesystem/"][0] != "ok"

  # an MCP write alone also passes; an empty final message never does
  listing["out"] = "100 1700000000.5 /filesystem/a.txt\n20 1700000001.0 /app/.apps_data/db.json\n"
  assert (await verify.world_acceptance(session, briefing, before, mcp_writes=1)).ok is True
  session.final_message = ""
  assert (await verify.world_acceptance(session, briefing, before, mcp_writes=1)).ok is False


async def test_toolbox_counts_mcp_writes(tmp_path):
  from stamp.tools import Toolbox

  class Client:
    async def call_tool(self, tool, args):
      return {"content": [{"type": "text", "text": "ok"}]}

  session = FakeSession(workdir="/app")
  session.mcp_servers = [{"name": "fs", "url": "http://x"}]
  cfg = Config(fake_llm=True)
  cfg.out_dir, cfg.ws_root = str(tmp_path / "out"), str(tmp_path / "ws")
  box = Toolbox(session, cfg)
  box._clients["fs"] = Client()
  assert box.mcp_writes == 0
  await box.call("mcp_call", {"server": "fs", "tool": "write", "arguments": {}}, time.monotonic() + 60)
  assert box.mcp_writes == 1


# --- finalize ------------------------------------------------------------------------------------


async def test_finalize_builds_missing_zip_from_output_dir(tmp_path):
  session = ExecSession(workdir="/app")
  built = {}

  def exists(command: str):
    return {"exit_code": 1, "output": ""}  # the zip is missing

  def build(command: str):
    built["cmd"] = command
    return "3\n"

  session.on("[ -s '/app/output/submission.zip' ]", exists, anywhere=True)
  session.on("python3 -c", build)
  out = await verify.finalize(session, None, ["/app/output/submission.zip", "/app/output/calc.xlsx"])
  assert len(out) == 1 and "submission.zip" in out[0] and "3 file" in out[0]
  assert "'/app/output'" in built["cmd"] and "zipfile" in built["cmd"]
  assert session.final_message == "", "finalize does not touch the final message"

  # an existing zip is not rebuilt
  session2 = ExecSession(workdir="/app")
  session2.on("[ -s '/app/output/submission.zip' ]", lambda c: "present\n", anywhere=True)
  out = await verify.finalize(session2, None, ["/app/output/submission.zip"])
  assert out == [] and not any("os.walk" in c for c in session2.execs)


# --- agent -----------------------------------------------------------------------------------------


async def test_agent_reraises_cancelled(tmp_path):
  class CancellingToolbox:
    def schemas(self, role):
      return []

    async def call(self, name, arguments, deadline):
      raise taskbridge.Cancelled()

  cfg = Config(fake_llm=True, fake_script=write_script(
      tmp_path / "script.json", [{"text": "", "tool_calls": [{"name": "bash", "arguments": {"command": "ls"}}]},
                                 {"text": "never reached"}]))
  cfg.out_dir, cfg.ws_root = str(tmp_path / "out"), str(tmp_path / "ws")
  session = FakeSession(workdir="/app")
  agent = Agent(LLM(cfg, session), CancellingToolbox(), cfg, session, History(cfg))
  with pytest.raises(taskbridge.Cancelled):
    await agent.run("sys", "task", role="rw", effort="low", deadline=time.monotonic() + 600)


# --- register-ID completeness (plan 07 Task 1) ------------------------------------------------------


def _xlsx(rows) -> bytes:
  import openpyxl

  wb = openpyxl.Workbook()
  for row in rows:
    wb.active.append(list(row))
  buf = io.BytesIO()
  wb.save(buf)
  return buf.getvalue()


def _register_session(path: str, data: bytes) -> ExecSession:
  session = ExecSession(workdir="/app")
  session.on("__STAMP_STAT__", _stat_handler({path: f"file {len(data)}"}), anywhere=True)
  session.files[path] = data
  return session


REQUIRED = [f"C-{n:02d}" for n in range(1, 11)]


async def test_register_missing_ids_is_incomplete():
  path = "/app/output/comment_register.xlsx"
  rows = [("Comment ID", "Disposition")] + [(c, "accepted") for c in REQUIRED if c not in ("C-04", "C-09")]
  session = _register_session(path, _xlsx(rows))
  report = await verify.acceptance(session, None, [path], required_ids=REQUIRED)
  (p, status, detail), = report.items
  assert status == "incomplete" and report.ok is False
  assert detail == "missing IDs: C-04, C-09"


async def test_complete_register_is_ok_and_other_families_are_ignored():
  path = "/app/output/comment_register.csv"
  body = "id,disposition\n" + "".join(f"C{n},accepted\n" for n in range(1, 11))  # C1 == C-01
  session = _register_session(path, body.encode())
  required = REQUIRED + ["RFI-031", "S-201"]  # families the register does not list: not its rows
  report = await verify.acceptance(session, None, [path], required_ids=required)
  assert report.items[0][1] == "ok" and report.ok is True


async def test_register_check_knob_off_and_non_register_deliverable():
  path = "/app/output/comment_register.csv"
  session = _register_session(path, b"id,disposition\nC-01,accepted\n")
  report = await verify.acceptance(session, None, [path], cfg=Config(register_ids=False), required_ids=REQUIRED)
  assert report.items[0][1] == "ok"
  path = "/app/output/loads.csv"  # no register name, no id column: not checked
  session = _register_session(path, b"case,kips\nC-01,12\n")
  report = await verify.acceptance(session, None, [path], required_ids=REQUIRED)
  assert report.items[0][1] == "ok"


def test_sheet_number_only_instruction_requires_no_ids():
  from stamp import recon

  text = ("Revise drawing sheets S-201, S-202 and A-101 per the EOR markups and cite ACI 318 §25.4.\n"
          "Deliver the revised index to /app/output/sheet_register.xlsx.")
  assert recon.required_ids(text) == []


async def test_ledger_export_with_dropped_hard_row_is_incomplete(tmp_path):
  from toolkit.engcalc.register import Register

  ledger = Ledger(str(tmp_path / "ledger.json"))
  for row_id, hard in (("H1", True), ("H2", True), ("S1", False)):
    ledger.apply("add", id=row_id, text=f"requirement {row_id}", hard=hard)
  exported = Register.from_ledger([r.to_dict() for r in ledger.rows if r.id != "H2"])
  path = "/app/output/register.md"
  session = _register_session(path, exported.to_md().encode())
  report = await verify.acceptance(session, None, [path], ledger=ledger)
  assert report.items[0][1] == "incomplete" and "H2" in report.items[0][2] and "S1" not in report.items[0][2]
  full = Register.from_ledger([r.to_dict() for r in ledger.rows])
  session = _register_session(path, full.to_md().encode())
  assert (await verify.acceptance(session, None, [path], ledger=ledger)).items[0][1] == "ok"


async def test_register_inside_zip_is_checked_and_listing_capped():
  required = [f"R-{n}" for n in range(1, 41)]
  buf = io.BytesIO()
  with zipfile.ZipFile(buf, "w") as z:
    z.writestr("constraint_register.csv", "ID,Requirement\nR-1,a\nR-2,b\n")
    z.writestr("memo.md", "# memo\n")
  path = "/app/output/submission.zip"
  session = _register_session(path, buf.getvalue())
  session.on("python3 -c", lambda c: "None\nconstraint_register.csv\nmemo.md\n")
  report = await verify.acceptance(session, None, [path], required_ids=required)
  status, detail = report.items[0][1], report.items[0][2]
  assert status == "incomplete"
  assert detail.startswith("missing IDs: R-3, R-4") and "(+8 more)" in detail
  assert detail.count("R-") == 30
