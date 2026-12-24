"""The Kaggle route: a port carried over a Jupyter kernel, and the session command around it."""

from __future__ import annotations

import asyncio
import contextlib
import io
import os
import sys

import pytest

from tools import colab_session, jupyter_link, kaggle_session
from tools.jupyter_link import Link, LinkError, split_url


def test_addresses():
  assert split_url("https://h.net/k/1/ey.J/proxy?token=t\n") == ("https://h.net/k/1/ey.J/proxy", "t")
  assert split_url("https://h.net/k/1/ey.J/proxy/tree") == ("https://h.net/k/1/ey.J/proxy", "")
  for bad in ("http://h.net/x?token=secret", "h.net", ""):
    with pytest.raises(LinkError) as e:
      split_url(bad)
    assert "secret" not in str(e.value)


class LocalKernel:
  """Runs the remote half in this process; `lose` drops that many output lines, as a broken web socket would."""

  def __init__(self):
    self.space, self.on_line, self.up, self.lose, self.dropped = {}, None, asyncio.Event(), 0, 0
    self.loop, self.real = asyncio.get_running_loop(), sys.stdout
    self.up.set()

  def write(self, text):
    for line in text.splitlines():
      if line.startswith(jupyter_link.MARK) and self.lose:
        self.lose, self.dropped = self.lose - 1, self.dropped + 1
      elif line.startswith(jupyter_link.MARK):
        self.loop.call_soon_threadsafe(self.on_line, line)

  def flush(self):
    pass

  async def run(self, code, timeout=60):
    exec(code, self.space)  # pylint: disable=exec-used
    return ""


async def test_a_connection_survives_lost_and_repeated_messages(monkeypatch):
  async def echo(reader, writer):
    while data := await reader.read(65536):
      writer.write(data)
      await writer.drain()
    writer.close()

  server = await asyncio.start_server(echo, "127.0.0.1", 0)
  kernel = LocalKernel()
  link = Link(kernel, 0, server.sockets[0].getsockname()[1])
  monkeypatch.setattr(sys, "stdout", kernel)
  await kernel.run(jupyter_link.REMOTE)
  front = await asyncio.start_server(link._serve, "127.0.0.1", 0)
  reader, writer = await asyncio.open_connection(*front.sockets[0].getsockname())
  sent = os.urandom(500_000)
  writer.write(sent[:1000])
  assert await reader.readexactly(1000) == sent[:1000]
  kernel.lose = 3
  writer.write(sent[1000:])
  await writer.drain()
  got = asyncio.create_task(reader.readexactly(len(sent) - 1000))
  for _ in range(100):
    if kernel.dropped == 3 and len(kernel.space["_stamp_link"].conns) == 1:
      break
    await asyncio.sleep(0.05)
  await asyncio.sleep(0.3)
  assert not got.done(), "later pieces wait for the lost ones"
  for _ in range(2):  # what a reconnect does, and does no harm twice
    await kernel.run(f"_stamp_link.replay({({cid: c['next'] for cid, c in link.conns.items()})!r})")
  assert await asyncio.wait_for(got, 10) == sent[1000:]
  writer.close()
  for _ in range(100):
    if not link.conns and not kernel.space["_stamp_link"].conns:
      break
    await asyncio.sleep(0.05)
  assert not link.conns and not kernel.space["_stamp_link"].conns
  server.close()
  front.close()


def test_the_evaluation_stops_the_kaggle_server_whatever_happens(monkeypatch, tmp_path):
  done = []

  class Proc:
    pid = 1

    def wait(self, timeout=None):
      return 0

    def poll(self):
      return 0

  monkeypatch.setattr(kaggle_session, "LOGS", tmp_path)
  monkeypatch.setattr(colab_session.subprocess, "Popen", lambda *a, **k: Proc())
  monkeypatch.setattr(colab_session.signal, "signal", lambda *a: None)
  monkeypatch.setattr(kaggle_session, "save_logs", lambda folder: done.append(folder.parent))
  monkeypatch.setattr(kaggle_session, "down", lambda: done.append("down") or 0)
  monkeypatch.setattr(colab_session, "down", lambda: pytest.fail("the Colab session is not ours to stop here"))
  assert kaggle_session.main(["eval", "--tasks", "t"]) == 0
  assert done == [tmp_path, "down"]


def test_the_session_address_is_private_and_never_printed(monkeypatch, tmp_path):
  monkeypatch.setattr(kaggle_session, "LOGS", tmp_path / "k")
  monkeypatch.setattr(kaggle_session, "URL", tmp_path / "k" / "url")
  monkeypatch.setattr(colab_session, "stop_helpers", lambda: None)
  monkeypatch.setattr(kaggle_session.colab_client, "STATE", tmp_path / "state")
  given = tmp_path / "given"
  given.write_text("https://127.0.0.1:9/k/1/SECRET/proxy?token=SECRET\n")
  out = io.StringIO()
  with contextlib.redirect_stdout(out):
    assert kaggle_session.main(["up", "--url-file", str(given)]) == 1
  assert "FAILED" in out.getvalue() and "SECRET" not in out.getvalue()
  assert (tmp_path / "k" / "url").stat().st_mode & 0o077 == 0
