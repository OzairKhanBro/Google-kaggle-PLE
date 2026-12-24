"""Fixes after the second Colab run: documents in the prompt, honest reads, a builder that starts writing."""

from __future__ import annotations

import os
import time
from types import SimpleNamespace

import pytest

from stamp import orchestrator, prompts, sources
from stamp.config import Config
from stamp.graph import State
from stamp.tools import Toolbox
from tests.fakes import ExecSession, FakeSession

INSTRUCTION = "Design the pump room to CRIT-01. Read task.md first."


def tree(root, files):
  for rel, text in files.items():
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_pack_takes_whole_documents_most_cited_first(tmp_path):
  tree(tmp_path, {
      "docs/CRIT-01_Criteria.md": "flow 20 L/s\n\n\nhead      30 m\n" + "c" * 300,
      "docs/RPT-02_Report.md": "see CRIT-01 " + "r" * 300,
      "docs/misc.txt": "x" * 100,
      "docs/archive/CRIT-00_Old.md": "flow 10 L/s",
      "docs/big.md": "b" * 5000,
      "docs/tests/answer.md": "secret",
      "model.ifc": "ISO-10303",
  })
  p = sources.pack(str(tmp_path), "/app", INSTRUCTION, 1000)
  assert p.included == ["/app/docs/CRIT-01_Criteria.md", "/app/docs/misc.txt", "/app/docs/RPT-02_Report.md"]
  assert "flow 20 L/s\nhead  30 m" in p.text and "r" * 300 in p.text
  assert "flow 10" not in p.text and "secret" not in p.text and "answer" not in p.text and "bbb" not in p.text
  assert "- /app/docs/archive/CRIT-00_Old.md (in a folder for superseded documents)" in p.text
  assert "- /app/docs/big.md (5000 characters)" in p.text
  assert sources.pack(str(tmp_path / "none"), "/app", INSTRUCTION, 1000).text == ""


def test_pack_leaves_out_a_copy_of_the_instruction(tmp_path):
  text = "Design the pump room. " * 40
  tree(tmp_path, {"task.md": text, "a.md": "facts"})
  p = sources.pack(str(tmp_path), "/app", "Intro. " + text, 5000)
  assert p.included == ["/app/a.md", "/app/task.md"] and "pump room" not in p.text and "word for word" in p.text


def test_pack_budget_leaves_room_to_work():
  cfg = Config.from_env({"MODEL_NAME": "gemma4:12b", "STAMP_CONTEXT_WINDOW": "131072"})
  tokens = sources.budget_chars(cfg) / sources.CHARS_PER_TOKEN
  assert 0.3 * cfg.compact_at_tokens < tokens < 0.65 * cfg.compact_at_tokens
  assert sources.budget_chars(Config(sources_share=0)) == 0


async def test_hpython_accepts_the_task_s_paths_and_publishes_what_it_writes(tmp_path):
  """The task folder does not exist on the harness side: scripts with the instruction's paths failed there."""
  class Mirror:
    mirrored, workdir, root = True, "/app", str(tmp_path / "ws")
    pushed, pulled = [], []

    def local(self, path):
      return self.root + path.removeprefix("/app")

    async def pull(self, path):
      self.pulled.append(path)
      return "error: not found"

    async def push(self, path):
      self.pushed.append(path)
      return f"pushed {path} (1 bytes)"

  (tmp_path / "ws/out").mkdir(parents=True)
  (tmp_path / "ws/in.txt").write_text("7")
  ws = Mirror()
  session = ExecSession(workdir="/app")
  tb = Toolbox(session, Config(out_dir=str(tmp_path / "o"), ws_root=ws.root), ws)
  code = ("import os\nn = int(open('/app/in.txt').read())\nopen('/app/out/x.txt', 'w').write(str(n * 2))\n"
          "print(os.path.abspath('/app/out/x.txt'), '/apple/y')")
  tb.publish = ["/app/out/x.txt"]
  text = (await tb.call("hpython", {"code": code}, time.monotonic() + 60)).text
  assert (tmp_path / "ws/out/x.txt").read_text() == "14"
  assert "/app/out/x.txt /apple/y" in text and "copied to the task container: /app/out/x.txt" in text
  assert ws.pushed == ["/app/out/x.txt"]
  await tb.call("hpython", {"code": "open('scratch.txt', 'w').write('1'); open('out/y.txt', 'w').write('2')"}, time.monotonic() + 60)
  assert ws.pushed[1:] == ["/app/out/y.txt"], "a relative scratch file stays on the harness side"
  tb.publish = None
  await tb.call("hpython", {"code": "open('/app/out/z.txt', 'w').write('3')"}, time.monotonic() + 60)
  assert len(ws.pushed) == 2, "read-only roles publish nothing"


async def test_a_document_in_the_prompt_is_not_read_again(tmp_path):
  class Mirror:
    def local(self, path):
      return str(tmp_path / "a.md")

  (tmp_path / "a.md").write_text("facts")
  session = ExecSession(workdir="/app")
  session.files["/app/a.md"] = b"facts"
  tb = Toolbox(session, Config(out_dir=str(tmp_path / "out"), ws_root=str(tmp_path)), Mirror())
  tb.in_prompt = {"/app/a.md"}
  until = time.monotonic() + 60
  assert "already complete in your first message" in (await tb.call("read_file", {"path": "a.md"}, until)).text
  assert "1: facts" in (await tb.call("read_file", {"path": "a.md", "start_line": 1}, until)).text


async def test_a_long_read_keeps_whole_lines_and_says_where_to_go_on(tmp_path):
  """A middle cut hid most of a 21,000-character criteria document, and the same call cut the same part again."""
  session = FakeSession(workdir="/app")
  session.files["/app/a.txt"] = "\n".join(f"clause {i} limit {i} kN" for i in range(1, 401)).encode()
  tb = Toolbox(session, Config(out_dir=str(tmp_path / "out"), ws_root=str(tmp_path), result_chars=2000))
  until, line, seen = time.monotonic() + 60, 1, []
  for _ in range(20):
    text = (await tb.call("read_file", {"path": "a.txt", "start_line": line}, until)).text
    seen += [ln for ln in text.splitlines() if "clause" in ln]
    assert len(text) <= 2000
    if "Read on with start_line=" not in text:
      break
    line = int(text.rsplit("start_line=", 1)[1].rstrip("]"))
  assert len(seen) == 400 and seen[-1] == "400: clause 400 limit 400 kN"


async def test_a_missing_package_points_to_hpython_and_mcp_tools_need_a_server(tmp_path):
  session = ExecSession(workdir="/app")
  tb = Toolbox(session, Config(out_dir=str(tmp_path / "out"), ws_root=str(tmp_path)))
  tb.session.exec = lambda *a, **k: _result("ModuleNotFoundError: No module named 'pandas'", 1)
  text = (await tb.call("python", {"code": "import pandas"}, time.monotonic() + 60)).text
  assert "no pandas" in text and "`hpython`" in text
  assert not [s for s in tb.schemas("rw") if s["function"]["name"].startswith("mcp_")]
  session.mcp_servers = [{"name": "a", "url": "http://x"}]
  assert [s for s in tb.schemas("rw") if s["function"]["name"].startswith("mcp_")]


async def _result(output, code):
  return {"output": output, "exit_code": code}


async def test_reading_a_folder_lists_it(tmp_path):
  class Session(ExecSession):
    async def read_file(self, path):
      raise OSError(f"could not read {path}: is a directory")

  session = Session(workdir="/app")
  session.on("ls -p", lambda c: "a.pdf\nsub/\n")
  tb = Toolbox(session, Config(out_dir=str(tmp_path / "out"), ws_root=str(tmp_path)))
  text = (await tb.call("read_file", {"path": "/app/docs"}, time.monotonic() + 60)).text
  assert "is a folder" in text and "a.pdf" in text


async def test_reading_stops_after_the_skeleton_directive_until_something_is_written(tmp_path):
  session = FakeSession(workdir="/app")
  session.files["/app/a.txt"] = b"facts"
  cfg = Config(out_dir=str(tmp_path / "out"), ws_root=str(tmp_path))
  state = SimpleNamespace(run=SimpleNamespace(deliverables=["/app/x.md"]), kind="blind", writes_since_recompute=0, reads_left=2)
  tb = orchestrator._Toolbox(session, cfg, None, state)
  until = time.monotonic() + 60

  async def read():
    return (await tb.call("read_file", {"path": "a.txt"}, until)).text

  assert "facts" in await read() and "facts" in await read()
  assert await read() == prompts.READS_OFF
  await tb.call("write_file", {"path": "/app/build.py", "content": "x"}, until)
  assert "facts" in await read() and "facts" in await read() and "facts" in await read()
  assert State.__dataclass_fields__["reads_left"].default is None
  trace = (tmp_path / "out" / "trace.log").read_text()
  assert trace.count(" read_file ") == 6 and "Reading is switched off" in trace


def test_row_labels_with_blank_values_are_a_placeholder(tmp_path):
  import openpyxl
  from toolkit.engcalc import selfcheck

  def book(name, **sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
      ws = wb.create_sheet(title)
      for row in rows:
        ws.append(row)
    wb.save(tmp_path / name)
    return selfcheck.placeholder(tmp_path / name)

  labels = [["key", "value"], ["FLOW", None], ["HEAD", None]]
  full = [["key", "value"], ["FLOW", 20], ["HEAD", 30]]
  assert "Basis" in book("a.xlsx", Basis=labels, Loads=[["id", "kN"]], Sizes=full)
  assert book("b.xlsx", Basis=full, Loads=full) == ""
  words = [["id", "text", "remark"], ["R1", "guard rail", None], ["R2", "steel", None]]
  assert book("c.xlsx", A=words, B=words) == "", "one blank remarks column is normal"


@pytest.mark.parametrize("run, logs", [(0, 0), (1, 0), (0, "timeout"), ("killed", 0), ("long", 0)])
def test_the_gpu_is_released_however_the_evaluation_ends(monkeypatch, tmp_path, run, logs):
  from tools import colab_session as cs

  released, ended, tries = [], [], iter([1, 0])

  class Proc:
    pid = 1

    def wait(self, timeout=None):
      if run == "killed":
        raise SystemExit(143)
      if run == "long":
        raise cs.subprocess.TimeoutExpired("eval", timeout)
      return run

    def poll(self):
      return None if isinstance(run, str) else run

  def fake_colab(*args, **kw):
    if logs == "timeout":
      raise cs.subprocess.TimeoutExpired("colab", 1)
    return SimpleNamespace(returncode=0)

  monkeypatch.setattr(cs, "LOGS", tmp_path)
  monkeypatch.setattr(cs.subprocess, "Popen", lambda *a, **k: Proc())
  monkeypatch.setattr(cs, "end_group", lambda p: ended.append(p))
  monkeypatch.setattr(cs, "colab", fake_colab)
  monkeypatch.setattr(cs, "down", lambda: released.append(1) or next(tries))
  monkeypatch.setattr(cs.time, "sleep", lambda s: None)
  monkeypatch.setattr(cs.signal, "signal", lambda *a: None)
  if run == "killed":
    with pytest.raises(SystemExit):
      cs.evaluate(["--tasks", "t"])
  else:
    assert cs.evaluate(["--tasks", "t"], stop_after=1 if run == "long" else None) == (1 if run == "long" else run)
  assert len(released) == 2, "a failed release is tried again"
  assert bool(ended) == isinstance(run, str), "what is still running is ended first"


async def test_recon_puts_the_documents_in_every_role_s_briefing(tmp_path):
  from stamp import recon

  tree(tmp_path, {"docs/CRIT-01_Criteria.md": "flow 20 L/s"})
  session = FakeSession(workdir="/app")
  briefing = recon.Briefing("3.12", {}, False, [], ["/app/x.md"], None, 0.0, True)
  briefing.workspace = SimpleNamespace(root=str(tmp_path), workdir="/app", session=session)
  await recon.probe_sources(briefing, INSTRUCTION, Config())
  assert briefing.sources == ["/app/docs/CRIT-01_Criteria.md"]
  assert briefing.markdown().endswith("### /app/docs/CRIT-01_Criteria.md\nflow 20 L/s")
  assert os.path.isfile(tmp_path / "docs/CRIT-01_Criteria.md")


@pytest.mark.parametrize("finished", [True, False])
async def test_the_build_share_ends_only_a_finished_build(tmp_path, finished):
  """Colab run 2026-12-24 09:21: at 60% of the time the build was cut in the middle of its first file."""
  from tests.test_orchestrator import make

  session, llm, clock, _, kw = make(tmp_path, [], accept=[finished, finished])
  o = orchestrator.Orchestrator(session, kw.pop("cfg"), snapshot=None, world_acceptance=None,
                                **{**kw, "clock": lambda: clock["t"]})
  o.state.deliverables = ["/app/x.zip"]
  turns = []

  async def turn(phase, user, deadline, *, resume=False, **pause):
    turns.append((user, deadline, resume))
    o.builder = SimpleNamespace(paused=bool(pause))
    clock["t"] = pause.get("pause_at", clock["t"])

  o._builder_turn = turn
  await o._build_turn("build it")
  soft = o.budget.phase_deadline(o.st.shares["build_until"])
  assert turns[0][0] == "build it" and turns[0][1] > soft and len(turns) == 2
  if finished:
    assert turns[1][0] == prompts.BUILD_TIME_UP and not turns[1][2]
  else:
    assert turns[1][0] is None and turns[1][2] and turns[1][1] > soft + 0.15 * o.budget.total


def test_up_refuses_a_run_that_the_free_quota_would_cut_off(monkeypatch, tmp_path):
  from tools import colab_session as cs

  log = tmp_path / "colab.log"
  log.write_text('{"remainingTokens":"5672","nextRefillTimestampSec":1}\n{"remainingTokens":"610","nextRefillTimestampSec":1798156498}')
  calls = []
  monkeypatch.setattr(cs, "CLI_LOG", log)
  monkeypatch.setattr(cs, "alive", lambda: False)
  monkeypatch.setattr(cs, "colab", lambda *a, **k: calls.append(a[0]))
  assert round(cs.free_minutes()[0]) == 28
  with pytest.raises(SystemExit, match="Wait for the refill"):
    cs.up("T4")
  assert "new" not in calls
  log.write_text('{"currentBalance":100,"x":{"remainingTokens":"610","nextRefillTimestampSec":1798156498}}')
  assert cs.free_minutes()[0] > 4500, "bought units count"
  monkeypatch.setattr(cs, "CLI_LOG", tmp_path / "none")
  assert cs.free_minutes() is None
