"""LLM adapter: streaming assembly, usage, retries, 400 handling, fake mode."""

import json

import openai
import pytest

from stamp import config
from stamp.config import Config
from stamp.llm import LLM, ContextFull, Reply, Usage
from tests import fakes
from tests.fakes import FakeOpenAI, FakeSession, api_error, chunks

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["path", "content"],
            },
        },
    }
]
MESSAGES = [
    {"role": "system", "content": "You are an engineer."},
    {"role": "user", "content": "Write HELLO to /app/hello.txt"},
]


def make(model="gemini-4-neon", outcomes=None, **overrides):
  cfg = Config(model_name=model, base_url="http://fake/v1", api_key="x", **overrides)
  session = FakeSession()
  client = FakeOpenAI(outcomes or [])
  llm = LLM(cfg, session, client=client)
  llm.waits = (0, 0, 0, 0, 0)  # no backoff in tests
  return llm, session, client


async def chat(llm, **kw):
  kw.setdefault("effort", "medium")
  kw.setdefault("max_output_tokens", 32000)
  return await llm.chat(MESSAGES, TOOLS, **kw)


# --- config ---------------------------------------------------------------


def test_config_defaults_and_env(monkeypatch):
  for key in list(config.ENV_NAMES.values()):
    monkeypatch.delenv(key, raising=False)
  monkeypatch.setenv("MODEL_NAME", "gemini-4-neon")
  monkeypatch.setenv("OPENAI_BASE_URL", "http://gw/v1")
  monkeypatch.setenv("OPENAI_API_KEY", "k")
  cfg = Config.from_env()
  assert cfg.model_name == "gemini-4-neon"
  assert cfg.base_url == "http://gw/v1" and cfg.api_key == "k"
  assert cfg.effort_plan == "high" and cfg.effort_build == "medium"
  assert cfg.effort_verify == "high"
  assert cfg.max_output_tokens == 32000
  assert cfg.compact_at_tokens == 180000 and cfg.hard_compact_at == 400000
  assert cfg.result_chars == 20000
  assert (cfg.share_plan, cfg.share_skeleton_by, cfg.share_build_until) == (0.12, 0.30, 0.60)
  assert (cfg.share_verify, cfg.min_fix_share) == (0.10, 0.10)
  assert cfg.finish_margin_sec == 180
  assert cfg.vision == "auto" and cfg.mirror_max_mb == 400
  assert cfg.fake_llm is False

  monkeypatch.setenv("STAMP_EFFORT_BUILD", "low")
  monkeypatch.setenv("STAMP_FAKE_LLM", "1")
  monkeypatch.setenv("STAMP_FAKE_SCRIPT", "/tmp/s.json")
  monkeypatch.setenv("STAMP_SHARE_PLAN", "0.1")
  monkeypatch.setenv("STAMP_MAX_OUTPUT_TOKENS", "8000")
  cfg = Config.from_env()
  assert cfg.effort_build == "low"
  assert cfg.fake_llm is True and cfg.fake_script == "/tmp/s.json"
  assert cfg.share_plan == 0.1 and cfg.max_output_tokens == 8000


def test_config_falls_back_to_model_vars(monkeypatch):
  for key in ("OPENAI_BASE_URL", "OPENAI_API_KEY"):
    monkeypatch.delenv(key, raising=False)
  monkeypatch.setenv("MODEL_NAME", "m")
  monkeypatch.setenv("MODEL_BASE_URL", "http://m/v1")
  monkeypatch.setenv("MODEL_API_KEY", "mk")
  cfg = Config.from_env()
  assert cfg.base_url == "http://m/v1" and cfg.api_key == "mk"


# --- streaming and usage ----------------------------------------------------


async def test_usage_reported_per_call():
  llm, session, client = make(outcomes=[chunks(text="Hello there", usage=(1000, 50, 200))])
  reply = await chat(llm, phase="build")
  assert isinstance(reply, Reply)
  assert reply.text == "Hello there"
  assert reply.tool_calls == []
  assert reply.finish_reason == "stop"
  assert reply.usage == Usage(input_tokens=1000, cache_read_tokens=200, output_tokens=50)
  assert session.usage_calls == [("gemini-4-neon", 1000, 50, 200)]
  # (800 * 3 + 200 * 0.15 + 50 * 15) / 1e6
  assert llm.cost_usd == pytest.approx(0.00318)
  record = json.loads(session.logs[-1])
  assert record["phase"] == "build" and record["effort"] == "medium"
  assert (record["in"], record["cached"], record["out"]) == (1000, 200, 50)
  assert record["usd"] == pytest.approx(0.00318)
  assert "secs" in record


async def test_tool_calls_assembled_from_deltas():
  args = json.dumps({"path": "/app/hello.txt", "content": "HELLO"})
  llm, _, _ = make(
      outcomes=[chunks(tool_calls=[("write_file", args)], call_extra={"extra_content": {"sig": "abc"}})]
  )
  reply = await chat(llm)
  assert reply.finish_reason == "tool_calls"
  assert len(reply.tool_calls) == 1
  call = reply.tool_calls[0]
  assert call.id == "call_0" and call.name == "write_file"
  assert call.arguments == {"path": "/app/hello.txt", "content": "HELLO"}
  raw = reply.raw_message
  assert raw["role"] == "assistant"
  assert raw["tool_calls"][0]["function"]["name"] == "write_file"
  assert json.loads(raw["tool_calls"][0]["function"]["arguments"]) == call.arguments
  # provider extras (Gemini thought signatures) travel back with the message
  assert raw["tool_calls"][0]["extra_content"] == {"sig": "abc"}


async def test_malformed_arguments_kept_as_string():
  llm, _, _ = make(outcomes=[chunks(tool_calls=[("write_file", "{not json")])])
  reply = await chat(llm)
  assert reply.tool_calls[0].arguments == "{not json"


async def test_missing_usage_chunk_reports_zeros():
  llm, session, _ = make(outcomes=[chunks(text="ok", usage=None)])
  reply = await chat(llm)
  assert reply.usage == Usage(0, 0, 0)
  assert session.usage_calls == [("gemini-4-neon", 0, 0, 0)]


# --- request shape ------------------------------------------------------------


async def test_effort_passed_as_reasoning_effort():
  llm, _, client = make(outcomes=[chunks(text="ok")])
  await chat(llm, effort="high", max_output_tokens=12345, tool_choice="none")
  kw = client.calls[0]
  assert kw["model"] == "gemini-4-neon"
  assert kw["reasoning_effort"] == "high"
  assert kw["stream"] is True
  assert kw["stream_options"] == {"include_usage": True}
  assert kw["max_completion_tokens"] == 12345
  assert kw["tool_choice"] == "none"
  assert kw["tools"] == TOOLS
  for forbidden in ("temperature", "top_p", "top_k", "max_tokens"):
    assert forbidden not in kw


async def test_claude_route_adds_cache_control():
  llm, _, client = make(model="claude-opus-5-5", outcomes=[chunks(text="ok")])
  await chat(llm)
  sent = client.calls[0]["messages"]
  mark = {"type": "ephemeral"}
  assert sent[0]["content"] == [
      {"type": "text", "text": "You are an engineer.", "cache_control": mark}
  ]
  assert sent[-1]["content"][0]["cache_control"] == mark
  # the stored conversation is not mutated
  assert MESSAGES[0]["content"] == "You are an engineer."
  assert isinstance(MESSAGES[-1]["content"], str)


async def test_gemini_route_has_no_cache_control():
  llm, _, client = make(outcomes=[chunks(text="ok")])
  await chat(llm)
  assert client.calls[0]["messages"] is MESSAGES or client.calls[0]["messages"] == MESSAGES
  assert "cache_control" not in json.dumps(client.calls[0]["messages"])


# --- retries and 400 remediation ------------------------------------------------


async def test_retries_on_429_then_succeeds():
  llm, session, client = make(
      outcomes=[api_error(429, "slow down"), api_error(503, "busy"), chunks(text="ok")]
  )
  reply = await chat(llm)
  assert reply.text == "ok"
  assert len(client.calls) == 3
  assert sum("model call failed" in line for line in session.logs) == 2


async def test_connection_error_and_dropped_stream_retried():
  llm, _, client = make(
      outcomes=[fakes.connection_error(), chunks(text="partial", finish=""), chunks(text="ok")]
  )
  reply = await chat(llm)
  assert reply.text == "ok"
  assert len(client.calls) == 3


async def test_retries_exhausted_raises():
  llm, _, client = make(outcomes=[api_error(500, "x")] * 6)
  llm.waits = (0, 0)
  with pytest.raises(openai.APIStatusError):
    await chat(llm)
  assert len(client.calls) == 3  # first try + two waits


async def test_outage_is_waited_out_until_the_deadline(monkeypatch):
  """With a deadline the call outlives the fixed waits; when time runs out it is a cut-off, not a crash."""
  import time

  from stamp import llm as llm_mod

  monkeypatch.setattr(llm_mod, "OUTAGE_WAIT", 0)
  llm, _, client = make(outcomes=[api_error(429, "x")] * 9 + [chunks(text="back")])
  llm.waits = (0, 0)
  reply = await llm.chat([{"role": "user", "content": "x"}], [], effort="low", max_output_tokens=10,
                         deadline=time.monotonic() + 60)
  assert reply.text == "back" and len(client.calls) == 10
  monkeypatch.setattr(llm_mod, "OUTAGE_WAIT", 60)
  llm, _, client = make(outcomes=[api_error(503, "x")] * 5)
  llm.waits = ()
  with pytest.raises(llm_mod.CutOff):
    await llm.chat([{"role": "user", "content": "x"}], [], effort="low", max_output_tokens=10,
                   deadline=time.monotonic() + 30)


async def test_a_cut_off_keeps_what_was_streamed():
  import asyncio
  import time
  from types import SimpleNamespace as NS

  from stamp import llm as llm_mod

  async def stream():
    yield NS(usage=None, choices=[NS(finish_reason=None, delta=NS(content=None, reasoning_content="governs: snow", tool_calls=None))])
    yield NS(usage=None, choices=[NS(finish_reason=None, delta=NS(content="48 psf", reasoning_content=None, tool_calls=None))])
    await asyncio.sleep(30)

  async def create(**kw):
    return stream()

  llm, _, _ = make(outcomes=[])
  llm.client = NS(chat=NS(completions=NS(create=create)))
  with pytest.raises(llm_mod.CutOff) as e:
    await llm.chat([{"role": "user", "content": "x"}], [], effort="low", max_output_tokens=10, deadline=time.monotonic() + 0.3)
  assert e.value.partial == "governs: snow\n48 psf" and e.value.text == "48 psf"


async def test_400_not_retried():
  llm, _, client = make(outcomes=[api_error(400, "Invalid value for 'foo'.")])
  with pytest.raises(openai.BadRequestError):
    await chat(llm)
  assert len(client.calls) == 1


async def test_400_max_completion_tokens_switches_to_max_tokens():
  llm, _, client = make(
      outcomes=[
          api_error(400, "Unsupported parameter: 'max_completion_tokens' is not supported with this model."),
          chunks(text="ok"),
      ]
  )
  await chat(llm, max_output_tokens=4000)
  assert "max_completion_tokens" in client.calls[0]
  assert "max_completion_tokens" not in client.calls[1]
  assert client.calls[1]["max_tokens"] == 4000


async def test_effort_none_falls_back_to_low_where_it_is_refused():
  """Gemma's thinking is only on or off: at "low" a 100 s wrap-up was all thinking and no answer."""
  assert Config(model_name="gemma4:12b").effort_wrap_up == "none" and Config(model_name="gemini-4").effort_wrap_up == "low"
  llm, _, client = make(
      outcomes=[api_error(400, "Unsupported value: reasoning_effort 'none'."), chunks(text="ok"), chunks(text="ok")])
  await chat(llm, effort="none")
  await chat(llm, effort="high")
  assert [c["reasoning_effort"] for c in client.calls] == ["none", "low", "high"]


async def test_400_reasoning_effort_dropped():
  llm, _, client = make(
      outcomes=[api_error(400, "Unknown parameter: 'reasoning_effort'."), chunks(text="ok")]
  )
  await chat(llm)
  assert "reasoning_effort" in client.calls[0]
  assert "reasoning_effort" not in client.calls[1]


async def test_400_output_limit_shrinks():
  llm, _, client = make(
      outcomes=[
          api_error(400, "max_completion_tokens must be at most 8192 for this model"),
          chunks(text="ok"),
      ]
  )
  await chat(llm, max_output_tokens=32000)
  assert client.calls[1]["max_completion_tokens"] == 8192


async def test_400_context_full_raises_context_full():
  llm, _, client = make(
      outcomes=[
          api_error(400, "This model's maximum context length is 131072 tokens. However, you requested 140000 tokens (135000 in the messages, 5000 in the completion)."),
      ]
  )
  with pytest.raises(ContextFull) as info:
    await chat(llm)
  assert len(client.calls) == 1
  assert llm.context_window == 131072
  assert info.value.prompt_tokens == 135000


# --- fake mode -------------------------------------------------------------------


async def test_fake_llm_replays_script(tmp_path):
  script = fakes.write_script(
      tmp_path / "s.json",
      [
          {
              "text": "",
              "tool_calls": [
                  {"name": "write_file", "arguments": {"path": "/app/hello.txt", "content": "HELLO"}}
              ],
          },
          {"text": "Done.", "tool_calls": [], "usage": {"input_tokens": 10, "output_tokens": 2}},
      ],
  )
  cfg = Config(model_name="fake", base_url="", api_key="", fake_llm=True, fake_script=script)
  session = FakeSession()
  llm = LLM(cfg, session)
  first = await llm.chat(MESSAGES, TOOLS, effort="low", max_output_tokens=100)
  assert first.tool_calls[0].name == "write_file"
  assert first.tool_calls[0].arguments == {"path": "/app/hello.txt", "content": "HELLO"}
  assert first.tool_calls[0].id
  assert first.raw_message["tool_calls"][0]["function"]["name"] == "write_file"
  second = await llm.chat(MESSAGES, TOOLS, effort="low", max_output_tokens=100)
  assert second.text == "Done." and second.tool_calls == []
  assert second.usage == Usage(10, 0, 2)
  assert session.usage_calls[-1] == ("fake", 10, 2, 0)
  # after the script ends the fake answers with text so loops terminate
  third = await llm.chat(MESSAGES, TOOLS, effort="low", max_output_tokens=100)
  assert third.tool_calls == [] and third.text
  assert [c["effort"] for c in llm.calls] == ["low", "low", "low"]


def test_remedy_drops_effort_when_thinking_unsupported():
  llm = LLM(Config(model_name="gemma3:12b"), FakeSession())
  assert llm.send_effort is True
  assert llm._remedy('"gemma3:12b" does not support thinking') is True
  assert llm.send_effort is False

