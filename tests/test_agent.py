"""Agent loop: tool execution, time-left suffix, images, wrap-up, errors, ContextFull."""

from __future__ import annotations

import re
import time
from types import SimpleNamespace

from stamp import agent as agent_module
from stamp.agent import Agent
from stamp.config import Config
from stamp.context import History
from stamp.llm import LLM, ContextFull
from stamp.tools import ToolResult, Toolbox
from tests.fakes import FakeSession, write_script


def build(tmp_path, replies, toolbox=None, session=None):
  cfg = Config(fake_llm=True, fake_script=write_script(tmp_path / "script.json", replies))
  cfg.out_dir = str(tmp_path / "out")
  cfg.ws_root = str(tmp_path / "ws")
  session = session or FakeSession(workdir="/app")
  llm = LLM(cfg, session)
  toolbox = toolbox or Toolbox(session, cfg)
  history = History(cfg)
  return Agent(llm, toolbox, cfg, session, history), llm, history, session


def tool_messages(history):
  return [m for m in history.messages if m["role"] == "tool"]


async def test_agent_appends_time_left(tmp_path):
  session = FakeSession(workdir="/app")
  session.files["/app/a.txt"] = b"alpha\n"
  agent, llm, history, _ = build(
      tmp_path,
      [
          {"text": "", "tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]},
          {"text": "done reading"},
      ],
      session=session,
  )
  out = await agent.run(
      "sys", "task", role="rw", effort="medium", deadline=time.monotonic() + 600
  )
  assert out == "done reading"
  tool = tool_messages(history)
  assert len(tool) == 1
  assert "1: alpha" in tool[0]["content"]
  assert re.search(r"\[time left: 10m\]$", tool[0]["content"])
  assert tool[0]["tool_call_id"] == history.messages[2]["tool_calls"][0]["id"]
  assert [m["role"] for m in history.messages] == ["system", "user", "assistant", "tool", "assistant"]
  assert len(llm.calls) == 2


async def test_agent_wrap_up_when_near_deadline(tmp_path, monkeypatch):
  now = time.monotonic()
  clock = iter([now, now + 500, now + 500])
  monkeypatch.setattr(agent_module, "time", SimpleNamespace(monotonic=lambda: next(clock)))
  agent, llm, history, session = build(
      tmp_path,
      [{"text": "final words", "tool_calls": [{"name": "bash", "arguments": {"command": "ls"}}]}],
  )
  assert not session.execs
  out = await agent.run("sys", "task", role="rw", effort="low", deadline=now + 600)
  assert out == "final words"
  assert llm.calls[-1]["tool_choice"] == "none"
  assert not session.execs
  assert not tool_messages(history)  # the fake backend respects tool_choice=none
  assert any(
      m["role"] == "user" and "final" in str(m["content"]).lower() for m in history.messages[2:]
  )


async def test_bad_tool_args_returns_error_result(tmp_path):
  agent, _, history, session = build(
      tmp_path,
      [
          {"text": "", "tool_calls": [{"name": "read_file", "arguments": "{not json"}]},
          {"text": "", "tool_calls": [{"name": "no_such", "arguments": {}}]},
          {"text": "ok"},
      ],
  )
  out = await agent.run("sys", "task", role="rw", effort="low", deadline=time.monotonic() + 600)
  assert out == "ok"
  tool = tool_messages(history)
  assert len(tool) == 2 and all(m["content"].startswith("error:") for m in tool)
  assert session.execs == []


async def test_tool_exception_becomes_error_text(tmp_path):
  class Boom(Toolbox):
    async def call(self, name, args, deadline):
      raise RuntimeError("kaboom")

  session = FakeSession(workdir="/app")
  cfg = Config()
  agent, _, history, _ = build(
      tmp_path,
      [{"text": "", "tool_calls": [{"name": "bash", "arguments": {"command": "ls"}}]}, {"text": "ok"}],
      toolbox=Boom(session, cfg),
      session=session,
  )
  assert await agent.run("s", "t", role="rw", effort="low", deadline=time.monotonic() + 600) == "ok"
  assert "kaboom" in tool_messages(history)[0]["content"]


async def test_images_follow_tool_results_as_user_message(tmp_path):
  png = b"\x89PNG\r\n\x1a\n" + b"0" * 10

  class Imager(Toolbox):
    async def call(self, name, args, deadline):
      return ToolResult("rendered page 1", [png])

  session = FakeSession(workdir="/app")
  replies = [
      {"text": "", "tool_calls": [
          {"name": "view_image", "arguments": {"path": "a.pdf"}},
          {"name": "view_image", "arguments": {"path": "b.pdf"}},
      ]},
      {"text": "seen"},
  ]
  agent, _, history, _ = build(tmp_path, replies, toolbox=Imager(session, Config()), session=session)
  await agent.run("s", "t", role="ro", effort="low", deadline=time.monotonic() + 600)
  roles = [m["role"] for m in history.messages]
  assert roles == ["system", "user", "assistant", "tool", "tool", "user", "assistant"]
  parts = history.messages[5]["content"]
  images = [p for p in parts if p["type"] == "image_url"]
  assert len(images) == 2
  assert images[0]["image_url"]["url"].startswith("data:image/png;base64,")

  # vision off: no image message at all
  agent, _, history, _ = build(tmp_path, replies, toolbox=Imager(session, Config()), session=session)
  agent.cfg.vision_ok = False
  await agent.run("s", "t", role="ro", effort="low", deadline=time.monotonic() + 600)
  assert [m["role"] for m in history.messages] == ["system", "user", "assistant", "tool", "tool", "assistant"]


async def test_stop_when_ends_loop(tmp_path):
  agent, llm, _, _ = build(
      tmp_path,
      [
          {"text": "STOP NOW", "tool_calls": [{"name": "bash", "arguments": {"command": "ls"}}]},
          {"text": "never"},
      ],
  )
  out = await agent.run(
      "s", "t", role="rw", effort="low", deadline=time.monotonic() + 600,
      stop_when=lambda reply: "STOP" in reply.text,
  )
  assert out == "STOP NOW" and len(llm.calls) == 1


async def test_context_full_compacts_and_retries(tmp_path):
  agent, llm, history, _ = build(tmp_path, [{"text": "after compaction"}])
  real_chat, state = llm.chat, {"n": 0}

  async def chat(messages, tools, **kw):
    state["n"] += 1
    if state["n"] == 1:
      raise ContextFull("context length exceeded", None, None)
    return await real_chat(messages, tools, **kw)

  llm.chat = chat
  forced = []
  original = history.maybe_compact

  async def maybe_compact(llm_, force=False):
    forced.append(force)
    return await original(llm_, force=force)

  history.maybe_compact = maybe_compact
  out = await agent.run("s", "t", role="rw", effort="low", deadline=time.monotonic() + 600)
  assert out == "after compaction"
  assert True in forced and state["n"] == 2


async def test_ro_role_sends_only_ro_schemas(tmp_path):
  agent, llm, _, _ = build(tmp_path, [{"text": "hi"}])
  await agent.run("s", "t", role="ro", effort="low", deadline=time.monotonic() + 600)
  names = {t["function"]["name"] for t in llm.calls[0]["tools"]}
  assert "write_file" not in names and "read_file" in names


class Flaky(Toolbox):
  """Fails with the same error until `ok_at` calls have been made (1-based set)."""

  def __init__(self, session, cfg, ok_at=()):
    super().__init__(session, cfg)
    self.n, self.ok_at = 0, set(ok_at)

  async def call(self, name, args, deadline):
    self.n += 1
    return ToolResult("fine" if self.n in self.ok_at else "error: no such file x")


def _calls(n):
  return [{"text": "", "tool_calls": [{"name": "bash", "arguments": {"command": "ls"}}]} for _ in range(n)]


def _breaker_msgs(history):
  return [m for m in history.messages if m["role"] == "user" and "same error has occurred" in str(m["content"])]


async def test_error_breaker_injects_once_at_threshold_and_stops_at_double(tmp_path):
  session = FakeSession(workdir="/app")
  cfg = Config()
  agent, llm, history, _ = build(tmp_path, _calls(10) + [{"text": "never"}],
                                 toolbox=Flaky(session, cfg), session=session)
  await agent.run("s", "t", role="rw", effort="low", deadline=time.monotonic() + 600)
  assert len(tool_messages(history)) == 6 and len(llm.calls) == 6
  assert len(_breaker_msgs(history)) == 1
  idx = history.messages.index(_breaker_msgs(history)[0])
  assert history.messages[idx - 1]["role"] == "tool"
  assert any("repeated identical tool error" in m for m in session.logs)


async def test_error_breaker_reset_by_success(tmp_path):
  session = FakeSession(workdir="/app")
  cfg = Config()
  agent, _, history, _ = build(tmp_path, _calls(5) + [{"text": "done"}],
                               toolbox=Flaky(session, cfg, ok_at={3}), session=session)
  assert await agent.run("s", "t", role="rw", effort="low", deadline=time.monotonic() + 600) == "done"
  assert len(tool_messages(history)) == 5 and _breaker_msgs(history) == []


async def test_error_breaker_off(tmp_path):
  session = FakeSession(workdir="/app")
  cfg = Config()
  agent, _, history, _ = build(tmp_path, _calls(7) + [{"text": "done"}],
                               toolbox=Flaky(session, cfg), session=session)
  agent.cfg.error_breaker = 0
  assert await agent.run("s", "t", role="rw", effort="low", deadline=time.monotonic() + 600) == "done"
  assert len(tool_messages(history)) == 7 and _breaker_msgs(history) == []


async def test_error_breaker_streak_resets_between_runs(tmp_path):
  session = FakeSession(workdir="/app")
  cfg = Config()
  agent, llm, history, _ = build(tmp_path, _calls(6) + _calls(2) + [{"text": "done"}],
                                 toolbox=Flaky(session, cfg), session=session)
  await agent.run("s", "t", role="rw", effort="low", deadline=time.monotonic() + 600)
  assert len(llm.calls) == 6  # first run stopped by the breaker
  # a new phase must not stop on its first error because of the previous streak
  assert await agent.run("s", "next phase", role="rw", effort="low", deadline=time.monotonic() + 600) == "done"
  assert len(llm.calls) == 9
