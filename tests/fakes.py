"""Test doubles shared by the stamp unit tests: no network, no containers.

- `FakeSession`: stands in for `taskbridge.Session`; records `usage` and
  `log` calls and keeps an in-memory file system for `read_file`/`write_file`.
- `FakeOpenAI`: stands in for `openai.AsyncOpenAI`; each call to
  `chat.completions.create` pops the next *outcome*: a list of stream chunks
  (returned as an async iterator) or an exception (raised).
- `chunks(...)`: builds a realistic Chat Completions stream (content deltas,
  tool-call deltas split across chunks, a finish chunk and a usage-only chunk).
- `api_error(status, message)`: builds the matching `openai` exception.
"""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from typing import Any

import httpx2
import openai


class FakeSession:
  """Minimal `taskbridge.Session` double."""

  def __init__(
      self,
      instruction: str = "Do the task.",
      workdir: str = "/app",
      time_left: float | None = 3600.0,
  ):
    self.instruction = instruction
    self.workdir = workdir
    self._left = time_left
    self.final_message = ""
    self.usage_calls: list[tuple[str, int, int, int]] = []
    self.logs: list[str] = []
    self.files: dict[str, bytes] = {}
    self.execs: list[str] = []
    self.mcp_servers: list[dict[str, Any]] = []
    self.limits = {"agent_timeout_sec": time_left, "exec_timeout_sec": 600}

  def time_left(self) -> float | None:
    return self._left

  async def usage(self, model, input_tokens=0, output_tokens=0, cache_read_tokens=0):
    self.usage_calls.append(
        (model, int(input_tokens), int(output_tokens), int(cache_read_tokens))
    )

  async def log(self, text: str) -> None:
    self.logs.append(text)

  async def exec(self, command: str, timeout_sec: int = 120) -> dict[str, Any]:
    self.execs.append(command)
    return {"exit_code": 0, "output": "", "truncated": False, "timed_out": False}

  async def read_file(self, path: str) -> bytes:
    if path not in self.files:
      raise KeyError(path)
    return self.files[path]

  async def write_file(self, path: str, data, append: bool = False) -> int:
    if isinstance(data, str):
      data = data.encode()
    self.files[path] = (self.files.get(path, b"") if append else b"") + data
    return len(data)


def _usage(prompt: int, completion: int, cached: int) -> SimpleNamespace:
  return SimpleNamespace(
      prompt_tokens=prompt,
      completion_tokens=completion,
      prompt_tokens_details=SimpleNamespace(cached_tokens=cached),
  )


def _chunk(delta=None, finish_reason=None, usage=None) -> SimpleNamespace:
  choices = []
  if delta is not None or finish_reason is not None:
    delta = delta or SimpleNamespace(content=None, tool_calls=None, model_extra={})
    choices = [SimpleNamespace(delta=delta, finish_reason=finish_reason)]
  return SimpleNamespace(choices=choices, usage=usage)


def _delta(content=None, tool_calls=None, extra=None) -> SimpleNamespace:
  return SimpleNamespace(
      content=content, tool_calls=tool_calls, model_extra=extra or {}
  )


def _call_part(index, call_id=None, name=None, arguments=None, extra=None):
  return SimpleNamespace(
      index=index,
      id=call_id,
      type="function" if call_id else None,
      function=SimpleNamespace(name=name, arguments=arguments, model_extra={}),
      model_extra=extra or {},
  )


def chunks(
    text: str = "",
    tool_calls: list[tuple[str, str]] | None = None,
    usage: tuple[int, int, int] | None = (1000, 50, 200),
    finish: str | None = None,
    call_extra: dict | None = None,
) -> list[SimpleNamespace]:
  """Builds a streamed reply.

  Args:
    text: Assistant text, streamed in two content deltas.
    tool_calls: `(name, arguments_json)` pairs; each call's arguments are
      split over two deltas to exercise delta assembly.
    usage: `(prompt_tokens, completion_tokens, cached_tokens)` for the final
      usage-only chunk, or `None` for a stream without usage.
    finish: `finish_reason` of the last choice chunk; defaults to
      `"tool_calls"` when there are calls, else `"stop"`. Pass `""` to end
      the stream with no finish reason (a dropped stream).
    call_extra: Provider extra fields on each tool-call part (for example a
      Gemini thought signature), expected back in the assistant message.

  Returns:
    The list of chunk objects.
  """
  out = []
  if text:
    half = len(text) // 2
    out.append(_chunk(_delta(content=text[:half])))
    out.append(_chunk(_delta(content=text[half:])))
  for n, (name, args) in enumerate(tool_calls or []):
    half = len(args) // 2
    out.append(
        _chunk(
            _delta(
                tool_calls=[
                    _call_part(n, f"call_{n}", name, args[:half], call_extra)
                ]
            )
        )
    )
    out.append(_chunk(_delta(tool_calls=[_call_part(n, None, None, args[half:])])))
  if finish is None:
    finish = "tool_calls" if tool_calls else "stop"
  if finish:
    out.append(_chunk(_delta(), finish_reason=finish))
  if usage is not None:
    out.append(_chunk(usage=_usage(*usage)))
  return out


def api_error(status: int, message: str = "error") -> openai.APIStatusError:
  """Builds the `openai` exception the SDK raises for an HTTP `status`."""
  req = httpx2.Request("POST", "http://fake/v1/chat/completions")
  resp = httpx2.Response(status, request=req)
  cls = {
      400: openai.BadRequestError,
      429: openai.RateLimitError,
  }.get(status, openai.APIStatusError)
  return cls(message, response=resp, body={"error": {"message": message}})


def connection_error() -> openai.APIConnectionError:
  req = httpx2.Request("POST", "http://fake/v1/chat/completions")
  return openai.APIConnectionError(request=req)


class _Stream:
  def __init__(self, items):
    self._items = list(items)

  def __aiter__(self):
    return self

  async def __anext__(self):
    if not self._items:
      raise StopAsyncIteration
    item = self._items.pop(0)
    if isinstance(item, BaseException):
      raise item
    return item


class FakeOpenAI:
  """`openai.AsyncOpenAI` double with scripted outcomes per call."""

  def __init__(self, outcomes: list[Any]):
    self.outcomes = list(outcomes)
    self.calls: list[dict[str, Any]] = []
    self.chat = SimpleNamespace(
        completions=SimpleNamespace(create=self._create)
    )

  async def _create(self, **kwargs):
    self.calls.append(kwargs)
    if not self.outcomes:
      raise AssertionError("FakeOpenAI: no outcome scripted for this call")
    outcome = self.outcomes.pop(0)
    if isinstance(outcome, BaseException):
      raise outcome
    return _Stream(outcome)


def b64(data: bytes) -> str:
  return base64.b64encode(data).decode()


def write_script(path, replies: list[dict]) -> str:
  """Writes a fake-LLM script file and returns its path as a string."""
  path.write_text(json.dumps(replies))
  return str(path)


class ExecSession(FakeSession):
  """`FakeSession` whose `exec` dispatches on command prefixes.

  Register handlers with `on(prefix, fn)` where `fn(command) -> dict | str`;
  a string becomes `{"exit_code": 0, "output": str}`. The first handler whose
  prefix (or substring, when `anywhere=True`) matches wins; unmatched commands
  fall back to the base behaviour (exit 0, no output).
  """

  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self.handlers: list[tuple[str, bool, Any]] = []

  def on(self, prefix: str, fn: Any, anywhere: bool = False) -> "ExecSession":
    self.handlers.append((prefix, anywhere, fn))
    return self

  async def exec(self, command: str, timeout_sec: int = 120) -> dict[str, Any]:
    self.execs.append(command)
    for prefix, anywhere, fn in self.handlers:
      if (prefix in command) if anywhere else command.startswith(prefix):
        out = fn(command)
        if isinstance(out, str):
          out = {"exit_code": 0, "output": out}
        return {"truncated": False, "timed_out": False, **out}
    return {"exit_code": 0, "output": "", "truncated": False, "timed_out": False}
