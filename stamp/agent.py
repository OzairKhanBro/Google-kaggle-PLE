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
WRAP_UP_MESSAGE = (
    "[time is nearly up: about {secs} s left. Stop using tools. Give your final answer now: "
    "what was delivered, where, and anything unfinished.]"
)


class Agent:
  """Drives one phase of conversation over a shared `History`."""

  def __init__(self, llm: Any, toolbox: Any, cfg: Any, session: Any, history: Any):
    self.llm, self.toolbox, self.cfg, self.session, self.history = llm, toolbox, cfg, session, history
    self.steps = 0

  async def run(
      self,
      system: str,
      user: str,
      *,
      role: str,
      effort: str,
      deadline: float,
      stop_when: Callable[[Reply], bool] | None = None,
      phase: str = "",
  ) -> str:
    """Runs the loop until the model answers without tools, `stop_when` fires
    or the deadline forces a wrap-up. Returns the final assistant text."""
    history = self.history
    history.set_system(system)
    if history.task is None:
      history.set_task(user)
    else:
      history.append({"role": "user", "content": user})
    tools = self.toolbox.schemas(role)
    phase = phase or role
    last_text = ""
    wrapped = False
    while True:
      left = deadline - time.monotonic()
      if left <= 0:
        return last_text
      wrap = left < WRAP_UP_SEC
      if wrap and not wrapped:
        history.append({"role": "user", "content": WRAP_UP_MESSAGE.format(secs=int(left))})
        wrapped = True
      await history.maybe_compact(self.llm)
      reply = await self._chat(tools, effort, "none" if wrap else "auto", phase, deadline)
      if reply is None:
        return last_text
      self.steps += 1
      history.append(reply.raw_message)
      last_text = reply.text or last_text
      if wrap or not reply.tool_calls:
        return reply.text or last_text
      if stop_when is not None and stop_when(reply):
        return reply.text
      await self._execute(reply, deadline)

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

  async def _execute(self, reply: Reply, deadline: float) -> None:
    images: list[bytes] = []
    for call in reply.tool_calls:
      try:
        result = await self.toolbox.call(call.name, call.arguments, deadline)
      except (taskbridge.Cancelled, asyncio.CancelledError):
        raise  # a cancelled task ends the loop; it is never a tool error
      except Exception as exc:  # pylint: disable=broad-except
        result = ToolResult(f"error: {call.name} failed: {type(exc).__name__}: {str(exc)[:1000]}")
      if not isinstance(result, ToolResult):
        result = ToolResult(str(result))
      text = f"{result.text}\n[time left: {_minutes(deadline)}m]"
      self.history.append({"role": "tool", "tool_call_id": call.id, "name": call.name, "content": text})
      images.extend(result.images or [])
    if images and getattr(self.cfg, "vision_ok", True):
      parts: list[dict[str, Any]] = [{"type": "text", "text": f"{len(images)} image(s) from the tool calls above:"}]
      for png in images:
        parts.append({"type": "image_url", "image_url": {
            "url": "data:image/png;base64," + base64.b64encode(png).decode()}})
      self.history.append({"role": "user", "content": parts})


def _minutes(deadline: float) -> int:
  return max(0, int(round((deadline - time.monotonic()) / 60)))

