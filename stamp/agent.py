"""The tool-calling loop: chat -> execute tool calls -> append results -> repeat.

`Agent(llm, toolbox, cfg, session, history).run(system, user, *, role, effort,
deadline, stop_when=None)` returns the model's final text. Per step:

- tool calls run sequentially; each result goes back as a `role: "tool"`
  message with `[time left: Nm]` appended; images come after the tool
  messages as one user message of `image_url` data URIs (only while
  `cfg.vision_ok`);
- malformed arguments, unknown tools and tool exceptions become
  `error: ...` results, never crashes;
- with less than `WRAP_UP_SEC` to the deadline the model is asked once
  more with `tool_choice="none"` and a wrap-up message, and its text is
  returned;
- `ContextFull` triggers `history.maybe_compact(force=True)` and one retry.
"""

from __future__ import annotations

import asyncio
import base64
import time
from typing import Any, Callable

from stamp import llm as llm_mod
from stamp import taskbridge
from stamp.llm import Reply
from stamp.tools import ToolResult

WRAP_UP_SEC = 240
MAX_BATCH_IMAGES = 4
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
  ) -> str:
    """Runs the loop until the model answers without tools, `stop_when` fires
    or the deadline forces a wrap-up. Returns the final assistant text."""
    history = self.history
    history.set_system(system)
    self.paused = False
    self._err_key, self._err_count = None, 0  # each run (phase) starts a fresh error streak
    if user is not None and history.task is None:
      history.set_task(user)
    elif user is not None:
      history.append({"role": "user", "content": user})
    tools = self.toolbox.schemas(role)
    phase = phase or role
    last_text = ""
    wrapped = False
    wrap_window = min(WRAP_UP_SEC, max(1, (deadline - time.monotonic()) / 4))
    turn_deadline = min(deadline, pause_at) if pause_at is not None else deadline
    while True:
      if pause_at is not None and (time.monotonic() >= pause_at or (pause_when and pause_when())):
        self.paused = True
        return last_text
      left = deadline - time.monotonic()
      if left <= 0:
        return last_text
      wrap = left < wrap_window
      if wrap and not wrapped:
        history.append({"role": "user", "content": WRAP_UP_MESSAGE.format(secs=int(left))})
        wrapped = True
      await history.maybe_compact(self.llm)
      reply = await self._chat(tools, effort, "none" if wrap else "auto", phase, turn_deadline)
      if reply is None:
        self.paused = pause_at is not None
        return last_text
      self.steps += 1
      history.append(reply.raw_message)
      last_text = reply.text or last_text
      if wrap or not reply.tool_calls or (stop_when is not None and stop_when(reply)):
        for call in reply.tool_calls:
          history.append({"role": "tool", "tool_call_id": call.id, "name": call.name,
                          "content": "Phase completed without executing this call."})
        return reply.text or last_text
      if await self._execute(reply, deadline, min(turn_deadline, deadline - wrap_window)):
        self.paused = pause_at is not None  # error breaker ends the run like a cut-off
        return last_text

  async def _chat(self, tools, effort, tool_choice, phase, deadline) -> Reply | None:
    kwargs = dict(effort=effort, max_output_tokens=int(self.cfg.max_output_tokens),
                  tool_choice=tool_choice, phase=phase, deadline=deadline)
    for attempt in (1, 2):
      try:
        return await self.llm.chat(self.history.messages, tools, **kwargs)
      except llm_mod.ContextFull:
        if attempt == 2:
          raise
        await self.session.log("context full; compacting history and retrying")
        await self.history.maybe_compact(self.llm, force=True)
      except llm_mod.CutOff:
        await self.session.log("model call cut off at the deadline")
        return None
    return None

  async def _execute(self, reply: Reply, deadline: float, tool_deadline: float) -> bool:
    """Runs the batch; returns True when the repeated-error breaker says to end the run."""
    images: list[bytes] = []
    nudge = ""
    stop = False
    limit = int(getattr(self.cfg, "error_breaker", 0) or 0)
    for call in reply.tool_calls:
      try:
        seconds = tool_deadline - time.monotonic()
        if seconds <= 0:
          result = ToolResult("Tool paused because the phase is ending.")
        else:
          result = await asyncio.wait_for(self.toolbox.call(call.name, call.arguments, tool_deadline), seconds)
      except (taskbridge.Cancelled, asyncio.CancelledError):
        raise  # a cancelled task ends the loop; it is never a tool error
      except Exception as exc:  # pylint: disable=broad-except
        result = ToolResult(f"error: {call.name} failed: {type(exc).__name__}: {str(exc)[:1000]}")
      if not isinstance(result, ToolResult):
        result = ToolResult(str(result))
      text = f"{result.text}\n[time left: {_minutes(deadline)}m]"
      self.history.append({"role": "tool", "tool_call_id": call.id, "name": call.name, "content": text})
      images.extend((result.images or [])[:MAX_BATCH_IMAGES - len(images)])
      if limit > 0:
        if result.text.startswith("error:"):
          key = (call.name, result.text[:80])
          self._err_count = self._err_count + 1 if key == self._err_key else 1
          self._err_key = key
          if self._err_count == limit:
            nudge = (f"The same error has occurred {limit} times: {result.text[:200]}. Stop retrying this call; "
                     "change the approach (different tool, smaller step, or read the error source).")
          if self._err_count >= 2 * limit:
            stop = True
        else:
          self._err_key, self._err_count = None, 0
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


def _minutes(deadline: float) -> int:
  return max(0, int(round((deadline - time.monotonic()) / 60)))

