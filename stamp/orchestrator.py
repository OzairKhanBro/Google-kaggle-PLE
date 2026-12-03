"""Phase orchestrator for a task (stub for Tasks A1/A2; Task A5 replaces it).

Module interface, kept stable across tasks:

    async def run(session) -> None

`run` drives the model-and-tools loop and leaves the summary in
`session.final_message`; `serve.solve` returns that to taskbridge, which sends
the `done` frame.

This stub is a single builder loop over three tools (`bash`, `read_file`,
`write_file`) through `stamp.llm.LLM`. With `STAMP_FAKE_LLM=1` the LLM
replays the scripted replies in `STAMP_FAKE_SCRIPT`, which is how the
protocol smoke test drives a `write_file` and a final reply.
"""

from __future__ import annotations

import json
import time
from typing import Any

from stamp import taskbridge
from stamp.config import Config
from stamp.llm import LLM, ToolCall

WRAP_UP_SEC = 240  # ask for the summary this long before the time limit
MAX_TURNS = 400  # safety bound for the stub loop

SYSTEM = (
    "You are an expert engineer working on a task in a Linux container with no"
    " internet access. Your tools act inside it, and bash starts in {workdir}."
    " Read the task and the files it points to before you start. Compute with"
    " code, not by hand. Write each deliverable exactly where and in the format"
    " the task asks, then open it again to check it. When you are done, reply"
    " without calling a tool: a short summary of each deliverable, where it is,"
    " and the key results."
)


def tool(name: str, description: str, **params: str) -> dict[str, Any]:
  """Builds an OpenAI function-tool schema with string parameters."""
  return {
      "type": "function",
      "function": {
          "name": name,
          "description": description,
          "parameters": {
              "type": "object",
              "properties": {k: {"type": v} for k, v in params.items()},
              "required": list(params),
          },
      },
  }


TOOLS = [
    tool("bash", "Run a bash command (120 s limit); returns exit code and output.", command="string"),
    tool("read_file", "Read a text file.", path="string"),
    tool("write_file", "Create or overwrite a file; parent folders are created.", path="string", content="string"),
]


def clip(text: str, limit: int) -> str:
  """Middle-cuts `text` to `limit` characters (adapted from the minimal sample)."""
  if len(text) <= limit:
    return text
  half = limit // 2
  return f"{text[:half]}\n[... {len(text) - limit} characters cut ...]\n{text[-half:]}"


async def run_tool(session: taskbridge.Session, call: ToolCall, result_chars: int = 20_000) -> str:
  """Executes one tool call in the task container and returns its text result.

  Args:
    session: Active task session.
    call: The tool call; `arguments` is a dict, or the raw string when the
      model's JSON was invalid.
    result_chars: Middle-cut limit for the result.

  Returns:
    The tool output, or a string starting with `error:`.
  """
  args = call.arguments
  if not isinstance(args, dict):
    return "error: the arguments are not a JSON object; send the call again"
  try:
    if call.name == "bash":
      result = await session.exec(str(args["command"]), int(args.get("timeout_sec") or 120))
      return clip(f"exit code {result['exit_code']}\n{result['output']}", result_chars)
    if call.name == "read_file":
      data = await session.read_file(str(args["path"]))
      return clip(data.decode("utf-8", "replace"), result_chars)
    if call.name == "write_file":
      size = await session.write_file(str(args["path"]), str(args["content"]), bool(args.get("append")))
      return f"wrote {size} bytes to {args['path']}"
    return f"error: there is no tool named {call.name}"
  except (taskbridge.TaskError, KeyError, ValueError, TypeError) as exc:
    return f"error: {type(exc).__name__}: {exc}"


async def run(session: taskbridge.Session) -> None:
  """Runs the task on `session` and leaves the summary in `final_message`.

  Args:
    session: Active `taskbridge.Session` for the task.
  """
  cfg = Config.from_env()
  llm = LLM(cfg, session)
  session.final_message = "No deliverable written yet."
  messages: list[dict[str, Any]] = [
      {"role": "system", "content": SYSTEM.format(workdir=session.workdir)},
      {"role": "user", "content": session.instruction},
  ]
  for _ in range(MAX_TURNS):
    left = session.time_left()
    wrap_up = left is not None and left < WRAP_UP_SEC
    if wrap_up:
      messages.append({"role": "user", "content": "Time is almost up. Stop and reply with your summary."})
    deadline = None if left is None else time.monotonic() + max(1.0, left - 60)
    reply = await llm.chat(
        messages, TOOLS,
        effort=cfg.effort_build,
        max_output_tokens=cfg.max_output_tokens,
        tool_choice="none" if wrap_up else "auto",
        phase="build",
        deadline=deadline,
    )
    if reply.text:
      session.final_message = reply.text
    if wrap_up or not reply.tool_calls:
      return
    messages.append(reply.raw_message)
    for call in reply.tool_calls:
      await session.log(f"{call.name} {json.dumps(call.arguments)[:200]}")
      result = await run_tool(session, call, cfg.result_chars)
      messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
    if left is not None:
      messages[-1]["content"] += f"\n[{int(max(0.0, session.time_left() or 0) // 60)} minutes left]"
