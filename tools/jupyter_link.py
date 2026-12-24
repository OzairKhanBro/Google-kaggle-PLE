"""Reaches a port on a remote Jupyter server's machine through its kernel channel, like `ssh -L` without SSH.

    python tools/jupyter_link.py URL_FILE LOCAL_PORT REMOTE_PORT

Kaggle documents this interface for outside editors ("Kaggle Jupyter Server" > "VS Code Compatible URL"). The URL
holds the session's token, so it is read from a file and never printed.

Each local connection gets a number. Bytes go up as `execute_request`s and come down as lines on the kernel's
output, both numbered: after a dropped web socket what is missing is sent again, and nothing is delivered twice.
"""

from __future__ import annotations

import asyncio
import base64
import itertools
import json
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib

import websockets

MARK = "@@STAMP "
PIECE = 192 * 1024  # bytes of a request per message, before compression
MAX_MESSAGE = 32 * 2**20
RETRY_SEC = 3.0

# Runs in the remote kernel. Threads do the socket work, so the kernel is free again at once.
REMOTE = r'''
import base64, socket, sys, threading, zlib
class _StampLink:
    def __init__(self):
        self.lock, self.conns = threading.Lock(), {}
    def say(self, cid, n, kind, data=b""):
        line = "@@STAMP %s %d %s %s\n" % (cid, n, kind, base64.b64encode(zlib.compress(data)).decode())
        with self.lock:
            sys.stdout.write(line); sys.stdout.flush()
    def open(self, cid, port):
        if cid in self.conns: return
        c = self.conns[cid] = {"sent": [], "got": 0, "sock": None}
        try:
            c["sock"] = socket.create_connection(("127.0.0.1", port), 10); c["sock"].settimeout(None)
        except OSError:
            return self.put(cid, "end")
        threading.Thread(target=self.pump, args=(cid,), daemon=True).start()
    def put(self, cid, kind, data=b""):
        c = self.conns.get(cid)
        if c is None: return
        c["sent"].append((kind, data)); self.say(cid, len(c["sent"]) - 1, kind, data)
    def pump(self, cid):
        sock = self.conns[cid]["sock"]
        try:
            while True:
                data = sock.recv(65536)
                if not data: break
                self.put(cid, "data", data)
        except OSError:
            pass
        self.put(cid, "end")
    def send(self, cid, n, text):
        c = self.conns.get(cid)
        if c is None or n != c["got"] or c["sock"] is None: return
        c["got"] += 1
        try: c["sock"].sendall(zlib.decompress(base64.b64decode(text)))
        except OSError: pass
    def close(self, cid):
        c = self.conns.pop(cid, None)
        if c and c["sock"]:
            try: c["sock"].shutdown(2)
            except OSError: pass
            c["sock"].close()
    def replay(self, wanted):
        for cid in [c for c in self.conns if c not in wanted]: self.close(cid)
        for cid, n in wanted.items():
            c = self.conns.get(cid)
            if c is None: self.say(cid, n, "end")
            else:
                for i in range(n, len(c["sent"])): self.say(cid, i, *c["sent"][i])
if not isinstance(globals().get("_stamp_link"), _StampLink) and "_stamp_link" not in globals(): _stamp_link = _StampLink()
'''


class LinkError(RuntimeError):
  """The Jupyter server cannot be used; the message says why without the address."""


def split_url(url: str) -> tuple[str, str]:
  """`(base address, token)`; a token may be in the query or be part of the path."""
  parts = urllib.parse.urlsplit(url.strip())
  if parts.scheme not in ("https", "http") or not parts.netloc or (
      parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1")):
    raise LinkError("the address must start with https://")
  token = (urllib.parse.parse_qs(parts.query).get("token") or [""])[0]
  path = parts.path.rstrip("/")
  for tail in ("/tree", "/lab"):
    path = path.removesuffix(tail)
  return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, "", "")), token


class Jupyter:
  """One kernel of a Jupyter server: `run(code)` returns what it printed; marked lines go to `on_line`."""

  def __init__(self, url: str):
    self.base, self.token = split_url(url)
    self.session, self.kernel = uuid.uuid4().hex, ""
    self.ws = None
    self.waiting: dict[str, dict] = {}
    self.partial: dict[str, str] = {}
    self.on_line = lambda line: None
    self.up = asyncio.Event()

  def rest(self, method: str, path: str, body: dict | None = None) -> object:
    head = {"Content-Type": "application/json", "User-Agent": "stamp-link"}
    if self.token:
      head["Authorization"] = f"token {self.token}"
    data = None if body is None else json.dumps(body).encode()
    try:
      with urllib.request.urlopen(urllib.request.Request(self.base + path, data, head, method=method), timeout=30) as r:
        return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as exc:
      raise LinkError(f"the Jupyter server answered {exc.code} to {method} {path.split('/')[2]}") from None
    except (OSError, ValueError) as exc:
      raise LinkError(f"no answer from the Jupyter server ({type(exc).__name__})") from None

  async def start(self, kernel: str = "") -> None:
    """Uses `kernel`, or a new one, or (where new ones are refused) the first that is running."""
    if not kernel:
      try:
        kernel = (await asyncio.to_thread(self.rest, "POST", "/api/kernels", {}))["id"]
      except LinkError:
        running = await asyncio.to_thread(self.rest, "GET", "/api/kernels")
        if not running:
          raise
        kernel = running[0]["id"]
    self.kernel = kernel
    await self.connect()

  async def connect(self) -> None:
    query = urllib.parse.urlencode({"session_id": self.session, **({"token": self.token} if self.token else {})})
    head = {"Authorization": f"token {self.token}"} if self.token else {}
    try:
      self.ws = await websockets.connect(f"ws{self.base[4:]}/api/kernels/{self.kernel}/channels?{query}",
                                         max_size=MAX_MESSAGE, additional_headers=head, ping_interval=20, ping_timeout=60)
    except (OSError, websockets.WebSocketException) as exc:
      raise LinkError(f"no connection to the kernel ({type(exc).__name__})") from None
    self.up.set()

  async def listen(self) -> None:
    """Handles messages until the web socket closes."""
    try:
      async for raw in self.ws:
        self._message(json.loads(raw) if isinstance(raw, str) else {})
    except websockets.WebSocketException:
      pass
    finally:
      self.up.clear()
      for call in self.waiting.values():
        if not call["done"].done():
          call["done"].set_exception(LinkError("the connection dropped"))
      self.waiting.clear()

  def _message(self, m: dict) -> None:
    kind, parent, content = m.get("msg_type") or (m.get("header") or {}).get("msg_type"), (m.get("parent_header") or {}).get("msg_id", ""), m.get("content") or {}
    call = self.waiting.get(parent)
    if kind == "stream":
      text = self.partial.pop(parent, "") + content.get("text", "")
      *lines, rest = text.split("\n")
      if rest:
        self.partial[parent] = rest
      for line in lines:
        if line.startswith(MARK):
          self.on_line(line)
        elif call:
          call["out"].append(line)
    elif call and kind == "error":
      call["error"] = f"{content.get('ename')}: {content.get('evalue')}"
    elif call and kind == "execute_reply":
      call["replied"] = True
    elif call and kind == "status" and content.get("execution_state") == "idle":
      call["idle"] = True
    if call and call.get("replied") and call.get("idle") and not call["done"].done():
      self.waiting.pop(parent, None)
      call["done"].set_result(None)

  async def run(self, code: str, timeout: float = 60) -> str:
    """Runs `code` in the kernel; raises `LinkError` when it fails, or when the reply does not come."""
    if self.ws is None:
      raise LinkError("not connected")
    mid = uuid.uuid4().hex
    call = self.waiting[mid] = {"out": [], "done": asyncio.get_running_loop().create_future()}
    header = {"msg_id": mid, "session": self.session, "username": "stamp", "msg_type": "execute_request", "version": "5.3",
              "date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
      await self.ws.send(json.dumps({"header": header, "parent_header": {}, "metadata": {}, "channel": "shell", "buffers": [], "content": {
          "code": code, "silent": False, "store_history": False, "user_expressions": {}, "allow_stdin": False, "stop_on_error": False}}))
      await asyncio.wait_for(asyncio.shield(call["done"]), timeout)
    except websockets.WebSocketException:
      raise LinkError("the connection dropped") from None
    except TimeoutError:
      raise LinkError(f"the kernel did not answer within {timeout:.0f} s") from None
    finally:
      self.waiting.pop(mid, None)
      if call["done"].done():
        call["done"].exception()  # marks it as seen
      else:
        call["done"].cancel()
    if call.get("error"):
      raise LinkError(call["error"][:500])
    return "\n".join(call["out"])


class Link:
  """Listens on a local port and carries each connection to `remote_port` on the kernel's machine."""

  def __init__(self, jupyter: Jupyter, local_port: int, remote_port: int):
    self.j, self.local_port, self.remote_port = jupyter, local_port, remote_port
    self.conns: dict[str, dict] = {}
    self.names = (f"{uuid.uuid4().hex[:6]}-{n}" for n in itertools.count())
    self.j.on_line = self._line

  def _line(self, line: str) -> None:
    try:
      cid, n, kind, text = line[len(MARK):].split(" ", 3)
      c = self.conns.get(cid)
      if c is not None and int(n) >= c["next"]:
        c["early"][int(n)] = (kind, zlib.decompress(base64.b64decode(text)))
        while c["next"] in c["early"]:  # in order, whatever a replay sent twice
          c["down"].put_nowait(c["early"].pop(c["next"]))
          c["next"] += 1
    except (ValueError, zlib.error):
      pass

  async def _call(self, code: str) -> None:
    """Runs a numbered (so repeatable) step, across reconnects."""
    while True:
      await self.j.up.wait()
      try:
        await self.j.run(code)
        return
      except LinkError as exc:
        print(time.strftime("%H:%M:%S"), f"retrying a step: {exc}", flush=True)
        await asyncio.sleep(RETRY_SEC)

  async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    cid = next(self.names)
    c = self.conns[cid] = {"next": 0, "early": {}, "down": asyncio.Queue()}

    async def upload() -> None:
      n = 0
      while data := await reader.read(PIECE):
        await self._call(f"_stamp_link.send({cid!r}, {n}, {base64.b64encode(zlib.compress(data)).decode()!r})")
        n += 1

    async def download() -> None:
      while True:
        kind, data = await c["down"].get()
        if kind == "end":
          return
        writer.write(data)
        await writer.drain()

    try:
      await self._call(f"_stamp_link.open({cid!r}, {self.remote_port})")
      tasks = [asyncio.create_task(upload()), asyncio.create_task(download())]
      _, left = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)  # either side hung up
      for task in left:
        task.cancel()
      await asyncio.gather(*tasks, return_exceptions=True)
    finally:
      self.conns.pop(cid, None)
      writer.close()
      await self._call(f"_stamp_link.close({cid!r})")

  async def run(self, ready=None) -> None:
    """Serves until the Jupyter session is gone."""
    server = await asyncio.start_server(self._serve, "127.0.0.1", self.local_port)
    failures = 0
    async with server:
      while True:
        listening = asyncio.create_task(self.j.listen())
        try:
          await self.j.run(REMOTE)
          await self.j.run(f"_stamp_link.replay({json.dumps({cid: c['next'] for cid, c in self.conns.items()})})")
          failures = 0
          print(time.strftime("%H:%M:%S"), "connected", flush=True)
          if ready is not None:
            ready.set()
          await listening
        except LinkError as exc:
          print(time.strftime("%H:%M:%S"), exc, flush=True)
          await self.j.ws.close()
          await listening
        print(time.strftime("%H:%M:%S"), "disconnected", flush=True)
        while True:
          try:
            await self.j.connect()
            break
          except LinkError as exc:
            failures += 1
            print(time.strftime("%H:%M:%S"), exc, flush=True)
            if failures >= 60:
              raise LinkError("the Jupyter session is gone") from None
            await asyncio.sleep(RETRY_SEC)


async def main(url: str, local_port: int, remote_port: int) -> None:
  j = Jupyter(url)
  await j.start()
  await Link(j, local_port, remote_port).run()


if __name__ == "__main__":
  try:
    asyncio.run(main(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"), int(sys.argv[2]), int(sys.argv[3])))
  except LinkError as exc:
    raise SystemExit(str(exc)) from None
