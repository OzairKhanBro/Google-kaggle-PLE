"""The tool-calling loop: chat -> execute tool calls -> append results -> repeat.

`Agent(llm, toolbox, cfg, session, history).run(system, user, *, role, effort,
deadline, stop_when=None)` returns the model's final text. Per step:

- read-only tool calls of one reply run concurrently (`cfg.parallel_tools`),
  the others one at a time in order; each result goes back as a `role: "tool"`
  message with `[time left: Nm]` appended; images come after the tool
  messages as one user message of `image_url` data URIs (only while
  `cfg.vision_ok`);
- malformed arguments, unknown tools and tool exceptions become
  `error: ...` results, never crashes;
- with less than `WRAP_UP_SEC` to the deadline the model is asked once
  more with `tool_choice="none"`, low effort and a wrap-up message, and its
  text is returned; a normal reply still running inside that window is cut,
  so one long reply cannot leave a phase without a result;
- an empty reply, or one cut at the output limit, is not a "done": the model
  is asked to continue, at most `MAX_NUDGES` times in a row;
- `ContextFull` triggers `history.maybe_compact(force=True)` and one retry.
"""

from __future__ import annotations

import asyncio
import base64
import re
import time
from typing import Any, Callable

from stamp import llm as llm_mod
from stamp import taskbridge
from stamp.llm import Reply
from stamp.tools import ToolResult

WRAP_UP_SEC = 150
WRAP_UP_TOKENS = 6000
WRAP_UP_ANSWER = 1500  # tokens a useful last answer takes; a slow model gets the time to write them
WRAP_UP_SHARE = 0.6  # but the wrap-up never takes more of a phase than this
MAX_BATCH_IMAGES = 4
MAX_NUDGES = 3
PARALLEL_TOOLS = frozenset({"read_file", "view_image", "doc_find", "doc_neighbors", "clause_find", "playbook",
                            "mcp_find", "mcp_read", "read_docs", "ledger", "note"})
TEXT_CALL_RE = re.compile(r"^\s*\[?(?:call|tool_call|tool call)\s*:\s*\w+\s*[{(]", re.I)  # a tool call written as prose
FAILED_RE = re.compile(r"\[exit code -?\d+\]|\[timed out\]")
CUT_MESSAGE = ("[harness] Your last reply was {what}, so nothing was done with it. Continue from where you were: make the next "
               "tool call, in smaller steps if a file or script was too long, or give your final answer as text.")
PARTIAL_CHARS = 9000
LOST_SEC = 60  # a reply that ran this long and left nothing is worth telling the model about
LOST_MESSAGE = ("[harness] Your last reply was cut off after {secs} s and nothing of it was saved: the file or script in it was too "
                "long to write in one call. Write it in parts of at most 100 lines each, the most important part first.")
PARTIAL_MESSAGE = ("[harness] Your last reply was cut off {why}. This is what you had worked out in it; build on it and do not "
                   "start over:\n{partial}")
REPEAT_MESSAGE = ("\n[harness] This is read {n} of exactly this content. Older results are trimmed from the conversation, so reading "
                  "again does not keep them: save the values you need from it now with `note` (notes are kept), then move on "
                  "to the next step of the work.")
SPILL_RE = re.compile(r"full output: \S+")  # differs between two identical reads
WRAP_UP_MESSAGE = (
    "[time is nearly up: about {secs} s left. Stop using tools. Give your final answer now: "
    "what was delivered, where, and anything unfinished.]"
)


class Agent:
  """Drives one phase of conversation over a shared `History`."""

  def __init__(self, llm: Any, toolbox: Any, cfg: Any, session: Any, history: Any):
    self.llm, self.toolbox, self.cfg, self.session, self.history = llm, toolbox, cfg, session, history
    self.steps = 0
    self._err_key: tuple[str, str] | None = None
    self._err_count = 0
    self._reads: dict[int, int] = {}  # read_file result -> times this agent has seen it

  async def run(
      self,
      system: str,
      user: str | None,
      *,
      role: str,
      effort: str,
      deadline: float,
      stop_when: Callable[[Reply], bool] | None = None,
      pause_when: Callable[[], bool] | None = None,
      pause_at: float | None = None,
      phase: str = "",
      wrap_up: str = WRAP_UP_MESSAGE,
  ) -> str:
    """Runs the loop until the model answers without tools, `stop_when` fires
    or the deadline forces a wrap-up (`wrap_up` says what this role's last answer is).
    Returns the final assistant text."""
    history = self.history
    history.set_system(system)
    self.paused = False
    self._err_key, self._err_count = None, 0  # each run (phase) starts a fresh error streak
    self._cut_text = ""
    if user is not None and history.task is None:
      history.set_task(user)
    elif user is not None:
      history.append({"role": "user", "content": user})
    tools = self.toolbox.schemas(role)
    phase = phase or role
    last_text = ""
    wrapped = False
    nudges = 0
    length = max(3, deadline - time.monotonic())
    wrap_effort = getattr(self.cfg, "effort_wrap_up", "") or "low"
    self._size = 0
    is_product = wrap_up != WRAP_UP_MESSAGE  # a plan or a verdict; the builder's product is its files, not its last words
    while True:
      reread, writing = self._wrap_cost(effort, wrap_effort) if is_product else (0.0, 0.0)
      # the last call runs from `cut_at`, 0.7 of the window before the deadline
      wrap_window = max(min(WRAP_UP_SEC, length / 3), min(WRAP_UP_SHARE * length, (reread + writing) / 0.7))
      if pause_at is not None and (time.monotonic() >= pause_at or (pause_when and pause_when())):
        self.paused = True
        return last_text
      left = deadline - time.monotonic()
      if left <= 0:
        return last_text
      wrap = left < wrap_window
      if wrap and not wrapped:
        history.append({"role": "user", "content": wrap_up.format(secs=int(left))})
        wrapped = True
      await history.maybe_compact(self.llm)
      # a pause waits for the running reply: cutting it there would throw a half-written file away
      cut_at = deadline if wrap else deadline - 0.7 * wrap_window
      self._answer_tokens = self._fitting(left - reread) if is_product else WRAP_UP_TOKENS
      reply = await self._chat(tools, wrap_effort if wrap else effort, "none" if wrap else "auto", phase, cut_at)
      if reply is None and not wrap and deadline - time.monotonic() > 1:
        continue  # cut inside the wrap-up window: the next turn is the wrap-up
      if reply is None:
        self.paused = pause_at is not None
        return self._cut_text or last_text
      self.steps += 1
      history.observe(reply.usage.input_tokens)
      self._size = reply.usage.input_tokens + reply.usage.output_tokens
      as_text = bool(TEXT_CALL_RE.match(reply.text or ""))
      cut = reply.finish_reason == "length" or not (reply.text or "").strip() or as_text
      if cut and not reply.tool_calls and not wrap and nudges < MAX_NUDGES:
        nudges += 1
        history.append({**reply.raw_message, "content": reply.raw_message.get("content") or "(no answer)"})
        message = CUT_MESSAGE.format(
            what="a tool call written as text instead of a real one" if as_text else
            "cut off at the output limit" if reply.finish_reason == "length" else "empty")
        if reply.finish_reason == "length" and len(reply.thinking) >= 200:  # minutes of work on a slow model
          message = (PARTIAL_MESSAGE.format(why="at the output limit", partial=reply.thinking[-PARTIAL_CHARS:])
                     + "\n[harness] You have thought enough about this: make the next tool call now, in a small step.")
        history.append({"role": "user", "content": message})
        continue
      nudges = 0
      history.append(reply.raw_message)
      last_text = reply.text or last_text
      if wrap or not reply.tool_calls or (stop_when is not None and stop_when(reply)):
        for call in reply.tool_calls:
          history.append({"role": "tool", "tool_call_id": call.id, "name": call.name,
                          "content": "Phase completed without executing this call."})
        return reply.text or last_text
      if await self._execute(reply, deadline, deadline - wrap_window, role):
        self.paused = pause_at is not None  # error breaker ends the run like a cut-off
        return last_text

  def _wrap_cost(self, effort: str, wrap_effort: str) -> tuple[float, float]:
    """Seconds the last answer needs, as measured on this endpoint: `(reading the prompt again, writing)`.

    Turning thinking off changes the start of the prompt, so nothing of it is cached. D1f: 80 of the 101 s of the plan's
    wrap-up went into that, and a server that sends a reply only when it is complete leaves nothing of a cut one.
    """
    speed = getattr(self.llm, "speed", None)
    if speed is None:
      return 0.0, 0.0
    again = (effort == "none") != (wrap_effort == "none")
    return (self._size / speed.read if again and speed.read else 0.0), (WRAP_UP_ANSWER / speed.write if speed.write else 0.0)

  def _fitting(self, seconds: float) -> int:
    """Output limit for a last answer that has `seconds` to write: one that ends at its limit is delivered, a cut one is not."""
    speed = getattr(self.llm, "speed", None)
    if speed is None or not speed.write:
      return WRAP_UP_TOKENS
    return min(WRAP_UP_TOKENS, max(300, int(0.9 * seconds * speed.write)))

  async def _chat(self, tools, effort, tool_choice, phase, deadline) -> Reply | None:
    limit = int(self.cfg.max_output_tokens)
    kwargs = dict(effort=effort, max_output_tokens=min(limit, self._answer_tokens) if tool_choice == "none" else limit,
                  tool_choice=tool_choice, phase=phase, deadline=deadline)
    began = time.monotonic()
    for attempt in (1, 2):
      try:
        return await self.llm.chat(self.history.messages, tools, **kwargs)
      except llm_mod.ContextFull:
        if attempt == 2:
          raise
        await self.session.log("context full; compacting history and retrying")
        await self.history.maybe_compact(self.llm, force=True)
      except llm_mod.CutOff as exc:
        partial = str(getattr(exc, "partial", "") or "")
        await self.session.log(f"model call cut off at the deadline ({len(partial)} characters of thinking kept)")
        if tool_choice == "none":  # the wrap-up itself: an unfinished last answer is better than none
          self._cut_text = str(getattr(exc, "text", "") or "")
        elif len(partial) >= 200:  # minutes of work on a slow model
          self.history.append({"role": "user", "content": PARTIAL_MESSAGE.format(why="by the clock", partial=partial[-PARTIAL_CHARS:])})
        elif time.monotonic() - began >= LOST_SEC:
          self.history.append({"role": "user", "content": LOST_MESSAGE.format(secs=int(time.monotonic() - began))})
        return None
    return None

  async def _execute(self, reply: Reply, deadline: float, tool_deadline: float, role: str = "") -> bool:
    """Runs the reply's calls; returns True when the repeated-error breaker says to end the run.

    Consecutive read-only calls run together (`cfg.parallel_tools` at a time); any other call waits for
    the ones before it and runs alone. Results go into the history in call order either way.
    """
    calls = list(reply.tool_calls)
    width = max(1, int(getattr(self.cfg, "parallel_tools", 1) or 1))
    results: list[ToolResult] = []
    i = 0
    while i < len(calls):
      n = 1
      if width > 1 and _parallel_safe(calls[i].name, role):
        while i + n < len(calls) and _parallel_safe(calls[i + n].name, role):
          n += 1
      results += await self._run_batch(calls[i:i + n], tool_deadline, width)
      i += n
    images: list[bytes] = []
    nudge = ""
    stop = False
    limit = int(getattr(self.cfg, "error_breaker", 0) or 0)
    for call, result in zip(calls, results):
      text = result.text
      if call.name == "read_file":
        same = hash(SPILL_RE.sub("", text))
        self._reads[same] = self._reads.get(same, 0) + 1
        if self._reads[same] > 1:
          text += REPEAT_MESSAGE.format(n=self._reads[same])
      text = f"{text}\n[time left: {_minutes(deadline)}m]"
      self.history.append({"role": "tool", "tool_call_id": call.id, "name": call.name, "content": text})
      images.extend((result.images or [])[:MAX_BATCH_IMAGES - len(images)])
      if limit > 0:
        key, patience = _failure(call, result.text)
        if key is None:
          self._err_key, self._err_count = None, 0
          continue
        self._err_count = self._err_count + 1 if key == self._err_key else 1
        self._err_key = key
        if self._err_count % limit == 0 and self._err_count < patience * limit:
          nudge = (f"The same error has occurred {self._err_count} times: {key[1][:200]}. Stop retrying this call; "
                   "change the approach (different tool, smaller step, or read the error source).")
        if self._err_count >= patience * limit:
          stop = True
    if images and getattr(self.cfg, "vision_ok", True):
      parts: list[dict[str, Any]] = [{"type": "text", "text": f"{len(images)} image(s) from the tool calls above:"}]
      for png in images:
        parts.append({"type": "image_url", "image_url": {
            "url": "data:image/png;base64," + base64.b64encode(png).decode()}})
      self.history.append({"role": "user", "content": parts})
    if nudge:
      self.history.append({"role": "user", "content": nudge})
    if stop:
      await self.session.log(f"repeated identical tool error x{self._err_count}; ending the run")
    return stop

  async def _run_batch(self, calls: list[Any], tool_deadline: float, width: int) -> list[ToolResult]:
    if len(calls) == 1:
      return [await self._call_tool(calls[0], tool_deadline)]
    sem = asyncio.Semaphore(width)

    async def bounded(call: Any) -> ToolResult:
      async with sem:
        return await self._call_tool(call, tool_deadline)

    tasks = [asyncio.create_task(bounded(c)) for c in calls]
    try:
      return list(await asyncio.gather(*tasks))
    except BaseException:  # a cancelled session: no sibling may keep running
      for task in tasks:
        task.cancel()
      await asyncio.gather(*tasks, return_exceptions=True)
      raise

  async def _call_tool(self, call: Any, tool_deadline: float) -> ToolResult:
    try:
      seconds = tool_deadline - time.monotonic()
      if seconds <= 0:
        return ToolResult("Tool paused because the phase is ending.")
      result = await asyncio.wait_for(self.toolbox.call(call.name, call.arguments, tool_deadline), seconds)
    except (taskbridge.Cancelled, asyncio.CancelledError):
      raise  # a cancelled task ends the loop; it is never a tool error
    except Exception as exc:  # pylint: disable=broad-except
      return ToolResult(f"error: {call.name} failed: {type(exc).__name__}: {str(exc)[:1000]}")
    return result if isinstance(result, ToolResult) else ToolResult(str(result))


def _parallel_safe(name: str, role: str) -> bool:
  return name in PARALLEL_TOOLS or (name == "hpython" and role not in ("", "rw"))


def _failure(call: Any, text: str) -> tuple[tuple[str, str] | None, int]:
  """`(key, patience)`: what identifies a repeat of this failure and how many nudges precede ending the run.

  `error:` results are harness refusals (ended at twice the limit). A command that exits non-zero is
  normal while debugging, so it gets longer; it is identified by its last output line, or by its
  arguments when it printed nothing (two different `grep`s without a match are not a repeat).
  """
  if text.startswith("error:"):
    return (call.name, text[:80]), 2
  lines = text.rstrip().splitlines()
  if call.name in ("bash", "python", "hpython") and lines and FAILED_RE.search(lines[-1]):
    body = [ln.strip() for ln in lines[:-1] if ln.strip() and ln.strip() != "(no output)"]
    return (call.name, body[-1][:200] if body else f"{lines[-1]} for {str(call.arguments)[:160]}"), 4
  return None, 0


def _minutes(deadline: float) -> int:
  return max(0, int(round((deadline - time.monotonic()) / 60)))

