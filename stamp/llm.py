"""Model adapter: OpenAI Chat Completions, streamed, with usage and retries.

One code path for every `google-cloud/<id>` model (spec section 3.5):

- streaming with `stream_options.include_usage`, tool calls assembled from
  deltas, provider extra fields (Gemini thought signatures) kept on the
  assistant message that goes back into the history;
- `usage` reported to the evaluator per call and priced locally
  (`stamp.pricing`), accumulated in `LLM.cost_usd`;
- backoff `(5, 15, 30, 60, 120)` on 408/409/429/5xx, connection errors and
  dropped streams, then every `OUTAGE_WAIT` s until the caller's deadline
  (`CutOff`), so an outage costs one phase and not the task; a 400 is never retried unchanged: `_remedy` renames
  `max_completion_tokens` -> `max_tokens`, drops `reasoning_effort` or lowers
  the output limit when the error names one, and a context-full 400 raises
  `ContextFull` for the caller to compact the history;
- `cache_control` marks on the system prompt and newest message for Claude;
- never sends sampling parameters or a forced `tool_choice`;
- fake mode (`cfg.fake_llm`) replays `cfg.fake_script` for tests.

The streaming accumulator, the retry policy, the 400 remediation and the
cache marking are adapted from `sample_submissions/custom-openai/serve.py`
and `sample_submissions/minimal/serve.py` in google-research/ple
(Copyright 2026 Google LLC, Apache-2.0).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import time
from typing import Any

import openai

RETRY_WAITS = (5, 15, 30, 60, 120)
OUTAGE_WAIT = 60  # between attempts once RETRY_WAITS is spent and the caller has a deadline
MIN_OUTPUT = 1024  # the fewest output tokens to ask for
# How endpoints word a 400 saying the conversation no longer fits.
CONTEXT_FULL = re.compile(
    r"context.?(length|window|size|limit)|maximum context|too many"
    r" tokens|prompt is too long|maximum prompt length"
    r"|(input|prompt|request|messages?)\b[^.]{0,40}(too long|exceed)"
    r"|exceed[^.]{0,40}(token|context)",
    re.I,
)
WINDOW_RE = re.compile(
    r"maximum context length (?:is |of )?(\d+)"
    r"|context (?:window|length|size)(?: limit)?(?: is| of)? (\d+)"
    r"|tokens? > (\d+) maximum|maximum number of tokens allowed \((\d+)\)"
    r"|maximum prompt length is (\d+)",
    re.I,
)
PROMPT_RE = re.compile(
    r"(\d+) input tokens|(\d+) in the messages|prompt is too long: (\d+)"
    r"|input token count \((\d+)\)|request contains (\d+) tokens",
    re.I,
)
# An error refusing a parameter outright, unlike one naming a smaller maximum.
UNSUPPORTED = re.compile(
    r"unsupported|unrecogni[sz]ed|unknown|not supported|does not support|not"
    r" (allowed|permitted)|extra (inputs|fields)|unexpected",
    re.I,
)
BAD_REQUEST_TYPES = frozenset(
    {"invalid_request_error", "context_length_exceeded", "invalid_value", "invalid_prompt"}
)
# Standard fields of a streamed delta / tool call / function; anything else an
# endpoint sends is an extra that must go back with the message.
DELTA_FIELDS = {
    "role", "content", "tool_calls", "function_call", "refusal", "audio",
    "annotations", "reasoning_content", "reasoning",
}
CALL_FIELDS = {"index", "id", "type", "function"}
FUNCTION_FIELDS = {"name", "arguments"}
CACHE_MARK = {"type": "ephemeral"}


@dataclasses.dataclass(frozen=True)
class Usage:
  input_tokens: int = 0  # all prompt tokens, cached ones included
  cache_read_tokens: int = 0
  output_tokens: int = 0  # completion tokens, reasoning included


@dataclasses.dataclass
class ToolCall:
  id: str
  name: str
  arguments: dict[str, Any] | str  # the raw string when it is not a JSON object


@dataclasses.dataclass
class Reply:
  text: str
  tool_calls: list[ToolCall]
  usage: Usage
  finish_reason: str
  raw_message: dict[str, Any]  # the assistant message to append to the history
  thinking: str = ""  # never sent back as such; the agent quotes it when a reply was cut off


class ContextFull(Exception):
  """The endpoint refused the request because the conversation does not fit."""

  def __init__(self, message: str, window: int | None, prompt_tokens: int | None):
    super().__init__(message)
    self.window, self.prompt_tokens = window, prompt_tokens


class StreamCut(openai.OpenAIError):
  """The stream ended, or reported a transient error, before a finish reason."""


class StreamBadRequest(openai.OpenAIError):
  """An in-stream error that marks the request itself as invalid."""


class CutOff(asyncio.TimeoutError):
  """The stream was still running at the caller's deadline; `partial` is the thinking and text it had produced."""

  def __init__(self, partial: str = "", text: str = ""):
    super().__init__()
    self.partial, self.text = partial, text  # `text` is the visible part alone


def parse_arguments(raw: str) -> dict[str, Any] | str:
  """Returns the JSON object in `raw`, or `raw` itself when it is not one."""
  try:
    value = json.loads(raw or "{}")
  except ValueError:
    return raw
  return value if isinstance(value, dict) else raw


def visible(text: str) -> str:
  """Strips `<think>...</think>` blocks some open models leak into content."""
  return re.sub(r"<think>.*?(</think>|$)", "", text or "", flags=re.S).strip()


def extra_fields(part: Any, known: set[str]) -> dict[str, Any]:
  """Non-null provider fields of a streamed SDK object outside `known`."""
  fields = getattr(part, "model_extra", None) or {}
  return {k: v for k, v in fields.items() if k not in known and v is not None}


def merged(old: Any, new: Any) -> Any:
  """Merges one delta's extra value into the accumulated one."""
  if isinstance(old, dict) and isinstance(new, dict):
    return {**old, **{k: merged(old.get(k), v) for k, v in new.items()}}
  if isinstance(old, list) and isinstance(new, list):
    return old + new
  return new


def marked(messages: list[dict[str, Any]], claude: bool) -> list[dict[str, Any]]:
  """Returns the messages to send: for Claude, a copy whose system prompt and
  newest message carry `cache_control` (docs/models.md); otherwise the list
  itself. The stored conversation is never mutated."""
  if not claude or not messages:
    return messages
  out = list(messages)
  for i in {0, len(out) - 1}:
    m, content = out[i], out[i].get("content")
    if isinstance(content, str) and content:
      out[i] = {**m, "content": [{"type": "text", "text": content, "cache_control": CACHE_MARK}]}
    elif isinstance(content, list) and content and isinstance(content[-1], dict):
      out[i] = {**m, "content": content[:-1] + [{**content[-1], "cache_control": CACHE_MARK}]}
    else:
      out[i] = {**m, "cache_control": CACHE_MARK}
  return out


class Speed:
  """Tokens per second the endpoint reads (uncached) and writes, from replies that did nearly only one of the two."""

  def __init__(self):
    self.read = self.write = 0.0  # 0 = not seen yet

  def see(self, usage: Usage, secs: float) -> None:
    fresh, out = usage.input_tokens - usage.cache_read_tokens, usage.output_tokens
    if secs <= 0:
      return
    if fresh >= 5000 and out <= fresh / 100:
      self.read = fresh / secs
    elif out >= 50 and fresh <= 5 * out:
      self.write = out / secs


class _Accumulator:
  """Assembles one streamed reply (text, reasoning, tool calls, extras)."""

  def __init__(self):
    self.text, self.reasoning, self.finish, self.usage = "", "", None, None
    self.extra: dict[str, Any] = {}
    self.calls: list[dict[str, Any]] = []
    self._by_index: dict[int, int] = {}
    self._by_id: dict[str, int] = {}

  def add(self, chunk: Any) -> None:
    self.usage = getattr(chunk, "usage", None) or self.usage
    if not getattr(chunk, "choices", None):
      return
    choice = chunk.choices[0]
    self.finish = getattr(choice, "finish_reason", None) or self.finish
    delta = getattr(choice, "delta", None)
    if delta is None:
      return
    self.text += getattr(delta, "content", None) or ""
    self.reasoning += (
        getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None) or ""
    )
    self.extra = merged(self.extra, extra_fields(delta, DELTA_FIELDS))
    for part in getattr(delta, "tool_calls", None) or []:
      self._add_call(part)

  def _add_call(self, part: Any) -> None:
    index, call_id = getattr(part, "index", None), getattr(part, "id", None) or ""
    function = getattr(part, "function", None)
    name = (getattr(function, "name", None) or "") if function else ""
    key = self._by_index.get(index) if index is not None else None
    if key is None and call_id:
      key = self._by_id.get(call_id)
    if key is None and index is None and not call_id and self.calls and not name:
      key = len(self.calls) - 1
    if key is None:
      key = len(self.calls)
      self.calls.append({"id": "", "name": "", "arguments": "", "extra": {}, "function_extra": {}})
    if index is not None:
      self._by_index[index] = key
    if call_id:
      self._by_id[call_id] = key
    call = self.calls[key]
    call["id"] = call["id"] or call_id
    call["name"] = call["name"] or name
    if function:
      call["arguments"] += getattr(function, "arguments", None) or ""
      call["function_extra"] = merged(call["function_extra"], extra_fields(function, FUNCTION_FIELDS))
    call["extra"] = merged(call["extra"], extra_fields(part, CALL_FIELDS))

  def message(self) -> dict[str, Any]:
    message: dict[str, Any] = {**self.extra, "role": "assistant", "content": self.text or None}
    if self.calls:
      message["tool_calls"] = [
          {
              **c["extra"],
              "id": c["id"],
              "type": "function",
              "function": {**c["function_extra"], "name": c["name"], "arguments": c["arguments"]},
          }
          for c in self.calls
      ]
    if self.reasoning:
      message["reasoning_content"] = self.reasoning
    return message


class LLM:
  """Streams chat completions for one task session."""

  def __init__(self, cfg: Any, session: Any, client: Any | None = None):
    self.cfg, self.session = cfg, session
    self.model: str = cfg.model_name
    self.claude = "claude" in self.model.lower()
    self.waits: tuple[int, ...] = RETRY_WAITS
    self.cost_usd = 0.0
    self.speed = Speed()
    self.total = Usage()
    self.calls: list[dict[str, Any]] = []  # one record per chat(), for tests and logs
    self.token_limit = "max_completion_tokens"  # `max_tokens` once refused
    self.none_refused = False  # True once an endpoint refuses reasoning_effort "none"; "low" is sent instead
    self.send_effort = True  # False once an endpoint refuses reasoning_effort
    self.output_ceiling: int | None = None  # learned from a 400 naming a maximum
    self.context_window: int | None = None  # learned from a context-full 400
    self.prompt_tokens = 0  # last known prompt size
    self._last_output = 0  # the output limit the last call asked for
    self._script: list[dict[str, Any]] | None = None
    self._fake_n = 0
    if cfg.fake_llm:
      with open(cfg.fake_script, encoding="utf-8") as fh:
        self._script = list(json.load(fh))
      self.client = None
    else:
      self.client = client or openai.AsyncOpenAI(
          base_url=cfg.base_url or None,
          api_key=cfg.api_key or "missing",
          max_retries=0,
          timeout=1800,
      )

  async def chat(
      self,
      messages: list[dict[str, Any]],
      tools: list[dict[str, Any]],
      *,
      effort: str,
      max_output_tokens: int,
      tool_choice: str = "auto",
      phase: str = "",
      deadline: float | None = None,
  ) -> Reply:
    """Runs one model call and reports its usage.

    Args:
      messages: Conversation in OpenAI chat format (never mutated).
      tools: Function-tool schemas; may be empty.
      effort: `reasoning_effort` value (`low`, `medium`, `high`).
      max_output_tokens: Output limit asked for (lowered if the endpoint said
        it accepts less).
      tool_choice: `auto` or `none`; a forced choice is never sent.
      phase: Label for the usage log line.
      deadline: `time.monotonic()` value at which to stop waiting or
        streaming (`CutOff`); `None` for no limit.

    Returns:
      The assembled `Reply`.

    Raises:
      ContextFull: a 400 said the conversation does not fit.
      CutOff: the deadline passed while streaming or waiting out an outage.
      openai.APIError: a non-retryable error, or retries exhausted without a deadline.
    """
    self.calls.append({
        "messages": messages, "tools": tools, "effort": effort,
        "max_output_tokens": max_output_tokens, "tool_choice": tool_choice, "phase": phase,
    })
    start = time.monotonic()
    if self._script is not None:
      reply = self._replay(tool_choice)
    else:
      reply = await self._complete(messages, tools, effort, max_output_tokens, tool_choice, deadline)
    self.speed.see(reply.usage, time.monotonic() - start)
    usd = _price(self.model, reply.usage)
    self.cost_usd += usd
    self.total = Usage(
        self.total.input_tokens + reply.usage.input_tokens,
        self.total.cache_read_tokens + reply.usage.cache_read_tokens,
        self.total.output_tokens + reply.usage.output_tokens,
    )
    await self.session.usage(
        self.model, reply.usage.input_tokens, reply.usage.output_tokens, reply.usage.cache_read_tokens
    )
    await self.session.log(json.dumps({
        "phase": phase, "effort": effort, "in": reply.usage.input_tokens,
        "cached": reply.usage.cache_read_tokens, "out": reply.usage.output_tokens,
        "usd": round(usd, 6), "secs": round(time.monotonic() - start, 1),
        "finish": reply.finish_reason, "calls": [c.name for c in reply.tool_calls],
    }))
    return reply

  # --- real route ---------------------------------------------------------------

  async def _complete(self, messages, tools, effort, max_output_tokens, tool_choice, deadline) -> Reply:
    waits = iter(self.waits)
    while True:
      try:
        acc = await self._stream(messages, tools, effort, max_output_tokens, tool_choice, deadline)
        if acc.finish is None:
          raise StreamCut("the stream ended without a finish reason")
        return self._reply(acc)
      except openai.APIStatusError as exc:
        if exc.status_code == 400:
          self._bad_request(exc)  # raises ContextFull or exc, or returns after a remedy
          continue
        if not (exc.status_code in (408, 409, 429) or exc.status_code >= 500):
          raise
        failure: Exception = exc
      except StreamBadRequest as exc:
        self._bad_request(exc)
        continue
      except (openai.APIError, StreamCut) as exc:  # connection, timeout, dropped stream
        failure = exc
      wait = next(waits, None if deadline is None else OUTAGE_WAIT)
      if wait is None:
        raise failure
      if deadline is not None and time.monotonic() + wait > deadline:
        await self.session.log(f"model call failed ({str(failure)[:300]}); no time left to wait {wait}s")
        raise CutOff() from failure
      await self.session.log(f"model call failed ({str(failure)[:300]}); again in {wait}s")
      await asyncio.sleep(wait)

  def _bad_request(self, exc: Exception) -> None:
    """Handles a 400: raises `ContextFull`, returns after a remedy, else raises `exc`.

    A 400 is never retried unchanged (docs/models.md): every path out of here
    either changes the next request or gives up.
    """
    error = str(exc)
    if CONTEXT_FULL.search(error):
      self._learn_context(error)
      raise ContextFull(error, self.context_window, self.prompt_tokens or None) from exc
    if self._remedy(error):
      return
    raise exc

  def _remedy(self, error: str) -> bool:
    """Adjusts the next request after a 400; `False` when nothing applies."""
    if (
        self.token_limit == "max_completion_tokens"
        and "max_completion_tokens" in error
        and UNSUPPORTED.search(error)
    ):
      self.token_limit = "max_tokens"
      return True
    if self.send_effort and (
        re.search(r"reasoning[._]effort", error)
        or ("thinking" in error.lower() and UNSUPPORTED.search(error))
    ):
      if getattr(self, "_last_effort", "") == "none":
        self.none_refused = True
      else:
        self.send_effort = False
      return True
    return self._shrink_output(error)

  def _shrink_output(self, error: str) -> bool:
    if UNSUPPORTED.search(error):
      return False
    exclusive = re.search(r"(\d+)\s*\(exclusive\)", error)
    stated = re.search(
        r"at most (\d+)|(\d+), which is the maximum|maximum (?:allowed )?(?:number of )?"
        r"(?:output|completion) tokens (?:is |of )?(\d+)",
        error, re.I,
    )
    current = self._last_output or 0
    if exclusive:
      new = int(exclusive.group(1)) - 1
    elif stated:
      new = int(next(g for g in stated.groups() if g))
    elif re.search(r"max_?(completion_)?tokens|maxOutputTokens|output tokens", error, re.I):
      new = current // 2
    else:
      return False
    if new < MIN_OUTPUT or (current and new >= current):
      return False
    self.output_ceiling = new
    return True

  def _learn_context(self, error: str) -> None:
    window, prompt = WINDOW_RE.search(error), PROMPT_RE.search(error)
    if window:
      self.context_window = int(next(g for g in window.groups() if g))
    if prompt:
      self.prompt_tokens = int(next(g for g in prompt.groups() if g))

  def _output_limit(self, asked: int) -> int:
    limit = asked if self.output_ceiling is None else min(asked, self.output_ceiling)
    return max(MIN_OUTPUT, limit)

  async def _stream(self, messages, tools, effort, max_output_tokens, tool_choice, deadline) -> _Accumulator:
    self._last_output = self._output_limit(max_output_tokens)
    kwargs: dict[str, Any] = {
        "model": self.model,
        "messages": marked(messages, self.claude),
        "stream": True,
        "stream_options": {"include_usage": True},
        self.token_limit: self._last_output,
    }
    if tools:
      kwargs["tools"] = tools
      kwargs["tool_choice"] = "none" if tool_choice == "none" else "auto"
    if self.send_effort and effort:
      kwargs["reasoning_effort"] = "low" if effort == "none" and self.none_refused else effort
    self._last_effort = kwargs.get("reasoning_effort", "")
    acc = _Accumulator()

    async def read():
      stream = await self.client.chat.completions.create(**kwargs)
      async for chunk in stream:
        acc.add(chunk)

    try:
      timeout = None if deadline is None else max(0.0, deadline - time.monotonic())
      await asyncio.wait_for(read(), timeout)
    except asyncio.TimeoutError:
      text = visible(acc.text).strip()
      raise CutOff("\n".join(t for t in (acc.reasoning.strip(), text) if t), text) from None
    except openai.APIStatusError:
      raise
    except openai.APIError as exc:
      # an error event inside the stream: the SDK raises it as a plain APIError
      kind = {getattr(exc, "type", None), getattr(exc, "code", None)} & BAD_REQUEST_TYPES
      text = getattr(exc, "message", None) or str(exc)
      if kind or CONTEXT_FULL.search(text):
        raise StreamBadRequest(text) from exc
      if isinstance(exc, openai.APIConnectionError):
        raise
      raise StreamCut(f"the stream reported an error: {text}") from exc
    return acc

  def _reply(self, acc: _Accumulator) -> Reply:
    for n, call in enumerate(acc.calls):
      call["id"] = call["id"] or f"call_{n}_{int(time.time())}"
      call["name"] = call["name"].split("<|")[0].strip()  # leaked template tokens
    usage = acc.usage
    details = getattr(usage, "prompt_tokens_details", None) if usage else None
    return Reply(
        text=visible(acc.text),
        tool_calls=[ToolCall(c["id"], c["name"], parse_arguments(c["arguments"])) for c in acc.calls],
        usage=Usage(
            int(getattr(usage, "prompt_tokens", 0) or 0),
            int(getattr(details, "cached_tokens", 0) or 0),
            int(getattr(usage, "completion_tokens", 0) or 0),
        ),
        finish_reason=acc.finish or "stop",
        raw_message=_replayable(acc.message()),
        thinking=acc.reasoning.strip(),
    )

  # --- fake route -----------------------------------------------------------------

  def _replay(self, tool_choice: str) -> Reply:
    """Returns the next scripted reply; text only once the script is spent."""
    assert self._script is not None
    if self._fake_n < len(self._script):
      entry = self._script[self._fake_n]
    else:
      entry = {"text": "(fake script exhausted) Done.", "tool_calls": []}
    self._fake_n += 1
    calls = [] if tool_choice == "none" else list(entry.get("tool_calls") or [])
    tool_calls = []
    for k, call in enumerate(calls):
      args = call.get("arguments", {})
      tool_calls.append(ToolCall(
          id=str(call.get("id") or f"call_{self._fake_n}_{k}"),
          name=str(call.get("name") or ""),
          arguments=args if isinstance(args, (dict, str)) else json.dumps(args),
      ))
    u = entry.get("usage") or {}
    usage = Usage(
        int(u.get("input_tokens", 0)), int(u.get("cache_read_tokens", 0)), int(u.get("output_tokens", 0))
    )
    text = str(entry.get("text") or "")
    raw: dict[str, Any] = {"role": "assistant", "content": text or None}
    if tool_calls:
      raw["tool_calls"] = [
          {
              "id": c.id,
              "type": "function",
              "function": {
                  "name": c.name,
                  "arguments": c.arguments if isinstance(c.arguments, str) else json.dumps(c.arguments),
              },
          }
          for c in tool_calls
      ]
    return Reply(text, tool_calls, usage, "tool_calls" if tool_calls else "stop", raw)


def _replayable(message: dict[str, Any]) -> dict[str, Any]:
  """`message` with unparseable tool arguments wrapped as JSON: endpoints refuse to be sent them back."""
  for call in message.get("tool_calls") or []:
    fn = call["function"]
    if not isinstance(parse_arguments(fn["arguments"]), dict):
      fn["arguments"] = json.dumps({"_unparsed": fn["arguments"][:500]})
  return message


def _price(model: str, usage: Usage) -> float:
  from stamp import pricing  # local import: pricing imports Usage from here

  return pricing.price(model, usage)
