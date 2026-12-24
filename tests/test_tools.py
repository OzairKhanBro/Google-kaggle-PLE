"""Tool registry: paths deny-list, bash wrapping/truncation, file tools, roles, errors."""

from __future__ import annotations

import io
import json
import time

import pytest

from stamp import paths
from stamp.config import Config
from stamp.tools import RO_TOOLS, ToolResult, Toolbox
from tests.fakes import FakeSession


class BigOutputSession(FakeSession):
  """`exec` returns 50 KB of output."""

  async def exec(self, command, timeout_sec=120):
    self.execs.append(command)
    return {"exit_code": 3, "output": "x" * 50_000, "truncated": False, "timed_out": False}


def make(tmp_path, session=None):
  cfg = Config()
  cfg.out_dir = str(tmp_path / "out")
  cfg.ws_root = str(tmp_path / "ws")
  session = session or FakeSession(workdir="/app")
  return Toolbox(session, cfg), session, cfg


def deadline(secs=600.0):
  return time.monotonic() + secs


# --- paths --------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/app/tests/x.py", "tests/test_a.py", "/app/reference/answer.json",
        "/app/ground_truth.json", "/app/ground_truth_v2/a", "/data/grader.py",
        "/app/graders/g.py", "/app/.plebench/state", "/APP/Tests/x",
    ],
)
def test_deny_matches_segments(path):
  assert paths.deny(path)


@pytest.mark.parametrize(
    "path", ["/app/src/main.py", "/app/contests/a", "/app/my_tests_notes.md", "/app/preference.txt"]
)
def test_deny_passes_ordinary_paths(path):
  assert not paths.deny(path)


def test_resolve_relative_to_workdir():
  assert paths.resolve("sub/../a.txt", "/app") == "/app/a.txt"
  assert paths.resolve("/abs/b.txt", "/app") == "/abs/b.txt"


def test_allowed_write_scope():
  assert paths.allowed_write("out/a.txt", "/app", "/root")
  assert paths.allowed_write("/root/.cache/x", "/app", "/root")
  assert paths.allowed_write("/tmp/x", "/app", "/root")
  assert not paths.allowed_write("/etc/passwd", "/app", "/root")
  assert not paths.allowed_write("/app/tests/new.py", "/app", "/root")


# --- bash / python / hpython --------------------------------------------------


async def test_bash_cwd_and_truncation(tmp_path):
  tb, session, cfg = make(tmp_path, BigOutputSession(workdir="/app"))
  result = await tb.call("bash", {"command": "ls -la"}, deadline())
  assert session.execs[0].startswith("cd '/app' || exit 1; ls -la")
  assert len(result.text) < cfg.result_chars + 500
  assert "chars cut" in result.text
  assert str(tmp_path / "out") in result.text
  spilled = [p for p in (tmp_path / "out").iterdir()]
  assert len(spilled) == 1 and spilled[0].read_text().startswith("x" * 100)
  assert "[exit code 3]" in result.text


async def test_python_prepends_site_dir(tmp_path):
  tb, session, cfg = make(tmp_path)
  cfg.site_dir = "/tmp/stamp/site"
  await tb.call("python", {"code": "print(1)"}, deadline())
  assert "PYTHONPATH=/tmp/stamp/site" in session.execs[0]
  assert session.execs[0].startswith("cd '/app' || exit 1;")
  assert "PATH=/tmp/stamp/site/bin:" in session.execs[0] and "SCULTA_BIN=/tmp/stamp/site/bin/sculta" in session.execs[0]


async def test_bash_puts_site_bin_on_path(tmp_path):
  tb, session, cfg = make(tmp_path)
  await tb.call("bash", {"command": "sculta --version"}, deadline())
  assert "PATH=" not in session.execs[0]  # no site, no env prefix
  cfg.site_dir = "/tmp/stamp/site"
  await tb.call("bash", {"command": "sculta --version"}, deadline())
  assert "PATH=/tmp/stamp/site/bin:" in session.execs[1] and "SCULTA_BIN=/tmp/stamp/site/bin/sculta" in session.execs[1]
  assert session.execs[1].endswith("sculta --version")


async def test_hpython_runs_harness_side(tmp_path):
  tb, _, cfg = make(tmp_path)
  result = await tb.call(
      "hpython", {"code": "import os; print(os.getcwd()); print(6*7)"}, deadline()
  )
  assert str(tmp_path / "ws") in result.text
  assert "42" in result.text


async def test_hpython_timeout(tmp_path):
  tb, _, _ = make(tmp_path)
  result = await tb.call(
      "hpython", {"code": "import time; time.sleep(30)", "timeout_sec": 1}, deadline()
  )
  assert "timed out" in result.text


# --- file tools ---------------------------------------------------------------


async def test_read_file_line_ranges(tmp_path):
  tb, session, _ = make(tmp_path)
  session.files["/app/a.txt"] = b"one\ntwo\nthree\nfour\n"
  result = await tb.call("read_file", {"path": "a.txt", "start_line": 2, "end_line": 3}, deadline())
  assert "2: two" in result.text and "3: three" in result.text
  assert "one" not in result.text and "four" not in result.text


async def test_denied_path_refused(tmp_path):
  tb, session, _ = make(tmp_path)
  session.files["/app/tests/x"] = b"secret"
  for name, args in [
      ("read_file", {"path": "/app/tests/x"}),
      ("write_file", {"path": "/app/tests/x", "content": "a"}),
      ("edit_file", {"path": "/app/tests/x", "old": "a", "new": "b"}),
      ("view_image", {"path": "/app/reference/a.png"}),
  ]:
    result = await tb.call(name, args, deadline())
    assert result.text.startswith("error:"), name
    assert "denied" in result.text
  assert session.execs == []
  assert session.files["/app/tests/x"] == b"secret"


async def test_write_file_refuses_outside_scope(tmp_path):
  tb, session, _ = make(tmp_path)
  result = await tb.call("write_file", {"path": "/etc/x", "content": "a"}, deadline())
  assert result.text.startswith("error:")
  assert "/etc/x" not in session.files


async def test_write_and_edit_file(tmp_path):
  tb, session, _ = make(tmp_path)
  await tb.call("write_file", {"path": "out/a.txt", "content": "hello world\n"}, deadline())
  assert session.files["/app/out/a.txt"] == b"hello world\n"
  assert not session.execs
  await tb.call("write_file", {"path": "out/a.txt", "content": "more\n", "append": True}, deadline())
  assert session.files["/app/out/a.txt"] == b"hello world\nmore\n"
  result = await tb.call(
      "edit_file", {"path": "out/a.txt", "old": "world", "new": "there"}, deadline()
  )
  assert session.files["/app/out/a.txt"] == b"hello there\nmore\n"
  assert "1 replacement" in result.text
  result = await tb.call("edit_file", {"path": "out/a.txt", "old": "zzz", "new": "y"}, deadline())
  assert result.text.startswith("error:")


async def test_read_pdf_summarised_from_mirror(tmp_path):
  pymupdf = pytest.importorskip("pymupdf")
  ws_dir = tmp_path / "ws"
  ws_dir.mkdir()
  doc = pymupdf.open()
  page = doc.new_page()
  page.insert_text((72, 72), "Beam span 12 ft")
  doc.save(str(ws_dir / "spec.pdf"))

  class WS:
    def local(self, path):
      return str(ws_dir / "spec.pdf") if path.endswith("spec.pdf") else None

    async def push(self, path):
      return "pushed " + path

    async def pull(self, path):
      return "pulled " + path

  cfg = Config()
  cfg.out_dir = str(tmp_path / "out")
  tb = Toolbox(FakeSession(workdir="/app"), cfg, ws=WS())
  result = await tb.call("read_file", {"path": "spec.pdf"}, deadline())
  assert "Beam span 12 ft" in result.text
  assert "page 1" in result.text.lower()


async def test_view_image_returns_png(tmp_path):
  PIL = pytest.importorskip("PIL.Image")
  img = PIL.new("RGB", (4000, 2000), (200, 10, 10))
  buf = io.BytesIO()
  img.save(buf, format="PNG")
  tb, session, cfg = make(tmp_path)
  session.files["/app/plan.png"] = buf.getvalue()
  result = await tb.call("view_image", {"path": "plan.png"}, deadline())
  assert len(result.images) == 1
  out = PIL.open(io.BytesIO(result.images[0]))
  assert max(out.size) == 1568
  zoom = await tb.call("view_image", {"path": "plan.png", "zoom_box": [0, 0, 0.25, 0.25]}, deadline())
  z = PIL.open(io.BytesIO(zoom.images[0]))
  assert z.size == (1000, 500)
  cfg.vision_ok = False
  result = await tb.call("view_image", {"path": "plan.png"}, deadline())
  assert result.images == [] and "vision unavailable" in result.text


# --- push / pull / mcp / playbook / hooks ------------------------------------


async def test_push_pull_without_workspace(tmp_path):
  tb, _, _ = make(tmp_path)
  assert "unavailable" in (await tb.call("push", {"path": "a"}, deadline())).text
  assert "unavailable" in (await tb.call("pull", {"path": "a"}, deadline())).text


async def test_mcp_find_ranks_by_overlap(tmp_path, monkeypatch):
  from stamp import tools as tools_mod

  catalog = [
      {"name": "get_weather", "description": "Current weather for a city",
       "inputSchema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}},
      {"name": "list_pumps", "description": "Pump catalog entries with flow and head",
       "inputSchema": {"type": "object", "properties": {"min_flow": {"type": "number"}}}},
      {"name": "pump_curve", "description": "Head vs flow curve for a pump model", "inputSchema": {}},
  ]

  class FakeMCP:
    def __init__(self, session, url, **kw):
      self.url = url

    async def initialize(self):
      return {}

    async def list_tools(self):
      return catalog

    async def call_tool(self, name, arguments):
      return {"content": [{"type": "text", "text": json.dumps({"tool": name, "args": arguments})}]}

  monkeypatch.setattr(tools_mod.taskbridge, "MCPClient", FakeMCP)
  tb, session, _ = make(tmp_path)
  session.mcp_servers = [{"name": "plant", "url": "http://mcp.local/"}]
  result = await tb.call("mcp_find", {"query": "pump flow head"}, deadline())
  lines = [l for l in result.text.splitlines() if l.startswith("plant/")]
  assert lines[0].startswith("plant/list_pumps") or lines[0].startswith("plant/pump_curve")
  assert "get_weather" not in lines[0]
  assert "min_flow" in result.text
  result = await tb.call(
      "mcp_call", {"server": "plant", "tool": "list_pumps", "arguments": {"min_flow": 2}}, deadline()
  )
  assert json.loads(result.text) == {"tool": "list_pumps", "args": {"min_flow": 2}}


async def test_playbook_reads_index_and_named(tmp_path):
  tb, _, _ = make(tmp_path)
  index = await tb.call("playbook", {"name": ""}, deadline())
  assert ".md" in index.text
  named = await tb.call("playbook", {"name": "lv-cable-sizing"}, deadline())
  assert "## Workflow" in named.text
  bad = await tb.call("playbook", {"name": "../secrets"}, deadline())
  assert bad.text.startswith("error:")
  missing = await tb.call("playbook", {"name": "no-such-playbook"}, deadline())
  assert missing.text.startswith("error:")


async def test_ledger_and_note_hooks(tmp_path):
  tb, _, _ = make(tmp_path)
  assert "unavailable" in (await tb.call("note", {"text": "x"}, deadline())).text
  seen = []
  tb.hooks = {"ledger": lambda d: f"ledger ok {d['action']}", "note": lambda t: seen.append(t) or "noted"}
  assert (await tb.call("note", {"text": "remember"}, deadline())).text == "noted"
  assert seen == ["remember"]
  result = await tb.call("ledger", {"action": "add", "text": "V < 100 kN", "status": "open"}, deadline())
  assert result.text == "ledger ok add"


# --- registry -----------------------------------------------------------------


async def test_bad_tool_args_returns_error_result(tmp_path):
  tb, session, _ = make(tmp_path)
  result = await tb.call("read_file", "{not json", deadline())
  assert isinstance(result, ToolResult) and result.text.startswith("error:")
  result = await tb.call("read_file", {"nope": 1}, deadline())
  assert result.text.startswith("error:")
  result = await tb.call("no_such_tool", {}, deadline())
  assert result.text.startswith("error:")
  assert session.execs == []


async def test_clause_find_formats_hits(tmp_path):
  tb, _, _ = make(tmp_path)
  res = await tb.call("clause_find", {"topic": "NEC 310.16"}, deadline())
  lines = res.text.splitlines()
  assert lines[0] == "clause | functions | playbooks"
  assert "NEC Table 310.16" in res.text and "electrical.ampacity_table" in res.text
  assert "lv-cable-sizing" in res.text
  assert (await tb.call("clause_find", {"topic": ""}, deadline())).text.startswith("error:")
  assert "no clauses match" in (await tb.call("clause_find", {"topic": "zzqq"}, deadline())).text


def test_ro_role_has_no_write_tools(tmp_path):
  tb, session, _ = make(tmp_path)
  session.mcp_servers = [{"name": "apps", "url": "http://x"}]
  ro = {s["function"]["name"] for s in tb.schemas("ro")}
  rw = {s["function"]["name"] for s in tb.schemas("rw")}
  assert ro == set(RO_TOOLS) == {
      "read_file", "view_image", "hpython", "pull", "mcp_find", "mcp_read", "doc_find", "doc_neighbors", "playbook",
      "clause_find", "ledger", "note"
  }
  assert not ro & {"bash", "python", "write_file", "edit_file", "push", "mcp_call"}
  assert ro < rw
  assert {"bash", "python", "write_file", "edit_file", "push", "pull", "mcp_call"} < rw
  for s in tb.schemas("rw"):
    assert s["type"] == "function" and s["function"]["parameters"]["type"] == "object"
  hp = next(s for s in tb.schemas("ro") if s["function"]["name"] == "hpython")
  assert "read-only" in hp["function"]["description"].lower()


# --- doc_find ------------------------------------------------------------------


def _graph_at(out_dir):
  import os
  from stamp import docgraph

  root = os.path.join(os.path.dirname(out_dir), "mirror")
  os.makedirs(os.path.join(root, "input"), exist_ok=True)
  with open(os.path.join(root, "input", "notes.md"), "w", encoding="utf-8") as fh:
    fh.write("# Notes\nFoundation plan: see S-201. AHU-1 serves level 2.\n")
  return docgraph.build(root, workdir="/app", out_dir=out_dir)


async def test_doc_find_formats_hits_for_view_image(tmp_path):
  tb, _, cfg = make(tmp_path)
  _graph_at(cfg.out_dir)  # written to <out_dir>/docgraph.json; the toolbox loads it lazily
  r = await tb.call("doc_find", {"query": "AHU-1"}, deadline())
  assert "/app/input/notes.md" in r.text and "AHU-1" in r.text
  assert "view_image(" not in r.text  # markdown hits have no page/bbox to zoom into
  r = await tb.call("doc_find", {"query": "nothing matches zzz"}, deadline())
  assert "no hits" in r.text
  names = {s["function"]["name"] for s in tb.schemas("ro")} & {s["function"]["name"] for s in tb.schemas("rw")}
  assert "doc_find" in names


async def test_doc_find_without_graph_says_so(tmp_path):
  tb, _, _ = make(tmp_path)
  r = await tb.call("doc_find", {"query": "S-201"}, deadline())
  assert "no document graph" in r.text


async def test_doc_neighbors_follows_refs_and_prints_ledger_source(tmp_path):
  tb, _, cfg = make(tmp_path)
  _graph_at(cfg.out_dir)
  r = await tb.call("doc_neighbors", {"node": "S-201", "direction": "in"}, deadline())
  assert "'sheet:S-201'" in r.text and "<-sheet-" in r.text and "/app/input/notes.md" in r.text
  assert 'ledger source: {"file": ""' in r.text  # S-201 is cited but not in the input set
  r = await tb.call("doc_neighbors", {"node": "AHU-1", "kind": "callout,page"}, deadline())
  assert "[page]" in r.text or "[callout]" in r.text
  assert "error:" in (await tb.call("doc_neighbors", {"node": "S-201", "direction": "up"}, deadline())).text
  assert "no node matches" in (await tb.call("doc_neighbors", {"node": "zzqq"}, deadline())).text


async def test_doc_neighbors_without_graph_says_so(tmp_path):
  tb, _, _ = make(tmp_path)
  assert "no document graph" in (await tb.call("doc_neighbors", {"node": "S-201"}, deadline())).text
