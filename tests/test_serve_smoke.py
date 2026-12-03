"""End-to-end smoke: serve.py speaks protocol v1 and ends with `done`.

A fake evaluator drives the harness over a WebSocket: it sends a `task`
frame, answers every `exec` / `read_file` / `write_file` request with
`ok: true`, and waits for `done`. The model is stubbed with
`STAMP_FAKE_LLM=1` and a scripted reply list so no network is needed.
"""

import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
import websockets

ROOT = Path(__file__).resolve().parents[1]
SERVE = ROOT / "serve.py"

# One scripted reply per model call through the full pipeline: planner (plan
# text), builder (write_file, then its summary), verifier ("PASS").
SCRIPT = [
    {"text": "# Plan\n1. write HELLO to /app/hello.txt", "tool_calls": []},
    {
        "text": "",
        "tool_calls": [
            {
                "name": "write_file",
                "arguments": {"path": "/app/hello.txt", "content": "HELLO"},
            }
        ],
    },
    {"text": "Wrote /app/hello.txt containing HELLO.", "tool_calls": []},
    {"text": "PASS\n- /app/hello.txt contains HELLO", "tool_calls": []},
]


def _free_port() -> int:
  with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    return s.getsockname()[1]


async def _wait_listening(port: int, timeout: float = 20.0) -> None:
  start = time.monotonic()
  while time.monotonic() - start < timeout:
    try:
      _, w = await asyncio.open_connection("127.0.0.1", port)
      w.close()
      return
    except OSError:
      await asyncio.sleep(0.1)
  raise TimeoutError(f"serve.py did not listen on {port} within {timeout}s")


async def _fake_evaluator(port: int, instruction: str) -> dict:
  """Connects to the harness and plays evaluator until `done` arrives."""
  files: dict[str, bytes] = {}
  writes: list[dict] = []
  frames: list[dict] = []
  task = {
      "type": "task",
      "protocol": 1,
      "session": "smoke",
      "instruction": instruction,
      "workdir": "/app",
      "limits": {
          "agent_timeout_sec": 600,
          "exec_timeout_sec": 600,
          "max_output_bytes": 100000,
          "max_write_bytes": 10000000,
      },
      "mcp_servers": [],
  }
  async with websockets.connect(
      f"ws://127.0.0.1:{port}", max_size=16 * 2**20, ping_interval=None
  ) as ws:
    await ws.send(json.dumps(task))
    while True:
      msg = json.loads(await ws.recv())
      frames.append(msg)
      kind = msg.get("type")
      if kind == "done":
        return {"done": msg, "writes": writes, "files": files, "frames": frames}
      if kind == "error":
        raise AssertionError(f"harness sent error: {msg}")
      if kind in ("log", "usage"):
        continue
      rid = msg["id"]
      if kind == "exec":
        reply = {
            "type": "result",
            "id": rid,
            "ok": True,
            "exit_code": 0,
            "output": "",
            "truncated": False,
            "timed_out": False,
        }
      elif kind == "write_file":
        data = base64.b64decode(msg["content_b64"])
        if msg.get("append"):
          files[msg["path"]] = files.get(msg["path"], b"") + data
        else:
          files[msg["path"]] = data
        writes.append(msg)
        reply = {"type": "result", "id": rid, "ok": True, "size": len(data)}
      elif kind == "read_file":
        data = files.get(msg["path"])
        reply = (
            {
                "type": "result",
                "id": rid,
                "ok": True,
                "content_b64": base64.b64encode(data).decode(),
                "size": len(data),
                "truncated": False,
            }
            if data is not None
            else {"type": "result", "id": rid, "ok": False, "error": "no file"}
        )
      else:
        reply = {"type": "result", "id": rid, "ok": False, "error": "unknown"}
      await ws.send(json.dumps(reply))


@pytest.mark.asyncio
async def test_smoke_writes_hello_and_done(tmp_path):
  assert SERVE.exists(), "serve.py missing at repo root"
  script = tmp_path / "script.json"
  script.write_text(json.dumps(SCRIPT))
  port = _free_port()
  env = {
      **os.environ,
      "PORT": str(port),
      "MODEL_NAME": "fake",
      "OPENAI_BASE_URL": "http://127.0.0.1:9/v1",
      "OPENAI_API_KEY": "unused",
      "STAMP_FAKE_LLM": "1",
      "STAMP_FAKE_SCRIPT": str(script),
  }
  proc = subprocess.Popen(
      [sys.executable, str(SERVE)],
      env=env,
      cwd=str(ROOT),
      stdout=subprocess.PIPE,
      stderr=subprocess.STDOUT,
  )
  try:
    await _wait_listening(port)
    result = await asyncio.wait_for(
        _fake_evaluator(port, "Write HELLO to /app/hello.txt"), timeout=30
    )
  finally:
    proc.kill()
    out = proc.stdout.read().decode(errors="replace") if proc.stdout else ""
  assert result["files"].get("/app/hello.txt") == b"HELLO", out
  assert any(
      w["path"] == "/app/hello.txt"
      and base64.b64decode(w["content_b64"]) == b"HELLO"
      for w in result["writes"]
  ), out
  assert result["done"]["type"] == "done"
  assert result["done"]["final_message"].strip(), out
