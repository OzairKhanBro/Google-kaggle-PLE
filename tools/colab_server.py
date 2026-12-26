"""Ollama on a Colab GPU behind a small authenticated gateway and a public HTTPS tunnel.

Source of the module cell in `colab_ollama_server.ipynb` (rebuild it with
`python tools/build_colab_notebook.py`). Standard library only.

    harness / judge --https--> tunnel --> Gateway :18434 --> Ollama :11434 (loopback only)

The gateway exists because each of these has silently burnt GPU hours:

- anyone who finds the URL could use the GPU: every route except `/health` needs the session key;
- a tunnel may drop a connection that is silent while a long prompt is processed: it sends a
  heartbeat every `HEARTBEAT_SEC` (an SSE comment, or leading JSON whitespace);
- a prompt longer than the context window may be cut without an error: it is refused with the
  "maximum context length" 400 the harness answers by compacting, and `max_tokens` is clamped;
- a client that went away kept the GPU generating: the upstream call is closed with it.

`monitor()` prints one line a minute, restarts whatever died, and releases the VM when idle.
Prompts and replies are never logged, only sizes and timings.
"""

from __future__ import annotations

import base64
import collections
import dataclasses
import hmac
import http.client
import json
import os
import queue
import re
import secrets
import select
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HEARTBEAT_SEC = 15.0
STALL_SEC = 900.0  # an active request without a byte from Ollama for this long, on an idle GPU: restart Ollama
IMAGE_TOKENS = 1100
MIN_OUTPUT = 1024
FULL_GPU = 0.999
NGROK_TGZ = "https://bin.ngrok.com/c/bNyj1mQVY4c/ngrok-v3-stable-linux-amd64.tgz"
CLOUDFLARED = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"


@dataclasses.dataclass
class Settings:
  model: str = "auto"  # "auto" picks by VRAM; else an Ollama tag that supports tools
  min_context: int = 49152  # below this the harness compacts all the time
  max_context: int = 131072
  idle_minutes: float = 25.0  # release the VM after this long without a request (0 = never)
  first_request_minutes: float = 45.0  # the same, before the first request (the Mac builds images first)
  tunnel: str = "auto"  # auto | ngrok | cloudflare | none (the Mac reaches the gateway over `colab ssh`)
  api_key: str = ""  # "" makes a new one for this session
  ngrok_token: str = ""
  drive_dir: str = ""  # copy the logs here on shutdown, e.g. /content/drive/MyDrive/stamp_logs
  log_dir: str = "/content/stamp_logs"
  ollama_port: int = 11434
  gateway_port: int = 18434  # Colab's own services hold 8080


def candidates(vram_mib: int) -> list[str]:
  """Models to try, best first. All support tools and images; sizes are weights only."""
  small = ["gemma4:12b-it-qat", "gemma4:e4b-it-qat"]  # 7.2 GB, 6.1 GB
  if vram_mib >= 38000:
    return ["gemma4:31b", "gemma4:26b", *small]
  if vram_mib >= 22000:
    return ["gemma4:26b", *small]
  return small


def contexts(s: Settings) -> list[int]:
  sizes = {131072, 98304, 65536, 49152, 32768, s.max_context, s.min_context}
  return sorted((c for c in sizes if s.min_context <= c <= s.max_context), reverse=True)


class Failure(RuntimeError):
  """A problem the user has to act on; the message says what to do."""


def http_json(url: str, body: dict | None = None, headers: dict | None = None, timeout: float = 10.0) -> tuple[int, dict]:
  """`(status, JSON)`; HTTP errors are returned, connection errors raise `OSError`."""
  data = None if body is None else json.dumps(body).encode()
  head = {"Content-Type": "application/json", "User-Agent": "stamp-colab", "ngrok-skip-browser-warning": "1", **(headers or {})}
  try:
    with urllib.request.urlopen(urllib.request.Request(url, data, head), timeout=timeout) as r:
      status, raw = r.status, r.read()
  except urllib.error.HTTPError as exc:
    status, raw = exc.code, exc.read()
  except (http.client.HTTPException, ValueError) as exc:
    raise OSError(f"{type(exc).__name__}: {exc}") from None
  try:
    out = json.loads(raw or b"{}")
  except ValueError:
    out = {"error": raw[:300].decode("utf-8", "replace")}
  return status, out if isinstance(out, dict) else {"value": out}


# --- gateway ---------------------------------------------------------------------------------------


class Stats:
  """Counters shared by the gateway threads, the status endpoint and the monitor."""

  def __init__(self) -> None:
    self.lock = threading.Lock()
    self.started = self.last_activity = time.time()
    self.active: dict[int, dict] = {}
    self.recent: collections.deque = collections.deque(maxlen=50)
    self.total = collections.Counter()
    self.chars_per_token = 2.6  # numeric engineering text measures 2.2; recalibrated from real replies
    self._ids = 0

  def begin(self, info: dict) -> int:
    with self.lock:
      self._ids += 1
      now = time.time()
      self.active[self._ids] = {**info, "start": now, "last_byte": now}
      self.last_activity = now
      return self._ids

  def touch(self, rid: int) -> None:
    with self.lock:
      if rid in self.active:
        self.active[rid]["last_byte"] = time.time()

  def end(self, rid: int, **result) -> dict:
    with self.lock:
      info = self.active.pop(rid, {"start": time.time()})
      self.last_activity = time.time()
      row = {"at": time.strftime("%H:%M:%S"), "id": rid, **{k: v for k, v in info.items() if k not in ("start", "last_byte")},
             **result, "secs": round(time.time() - info["start"], 1)}
      self.recent.append(row)
      self.total["requests"] += 1
      self.total["errors"] += row.get("status") != 200
      for key in ("prompt", "cached", "output"):
        self.total[key] += row.get(key) or 0
      if not info.get("images") and (row.get("prompt") or 0) >= 1500 and info.get("chars"):
        self.chars_per_token = min(4.5, max(1.2, 0.97 * info["chars"] / row["prompt"]))
      return row


def measure(body: dict) -> tuple[int, int]:
  """`(characters, images)` of a chat request, tool schemas included and image data excluded."""
  chars, images = len(json.dumps(body.get("tools") or [])), 0
  for m in body.get("messages") or []:
    content = m.get("content") if isinstance(m, dict) else None
    if isinstance(content, list):
      for part in content:
        if isinstance(part, dict) and part.get("type") == "image_url":
          images += 1
        else:
          chars += len(json.dumps(part))
      m = {k: v for k, v in m.items() if k != "content"}
    chars += len(json.dumps(m, ensure_ascii=False))
  return chars, images


def usage_of(tail: bytes) -> dict:
  """Token counts and finish reason from the end of a reply (SSE or JSON)."""
  text = tail.decode("utf-8", "replace")
  out = {}
  for key, name in (("prompt_tokens", "prompt"), ("cached_tokens", "cached"), ("completion_tokens", "output")):
    found = re.findall(rf'"{key}"\s*:\s*(\d+)', text)
    if found:
      out[name] = int(found[-1])
  finish = re.findall(r'"finish_reason"\s*:\s*"(\w+)"', text)
  if finish:
    out["finish"] = finish[-1]
  return out


class Gateway(ThreadingHTTPServer):
  daemon_threads = True
  allow_reuse_address = True

  def __init__(self, server: "Server"):
    self.app = server
    super().__init__(("127.0.0.1", server.s.gateway_port), Handler)

  def handle_error(self, request, client_address) -> None:
    pass  # a client that hangs up is normal; request errors are logged by the handler


class Handler(BaseHTTPRequestHandler):
  protocol_version = "HTTP/1.1"
  timeout = 3600  # idle keep-alive connections; a reply is not limited by it

  def log_message(self, *args) -> None:
    pass

  @property
  def app(self) -> "Server":
    return self.server.app  # type: ignore[attr-defined]

  def _json(self, status: int, body: dict) -> None:
    raw = json.dumps(body).encode()
    self.send_response(status)
    self.send_header("Content-Type", "application/json")
    self.send_header("Content-Length", str(len(raw)))
    self.end_headers()
    self.wfile.write(raw)

  def _error(self, status: int, message: str, code: str = "invalid_request_error") -> None:
    self._json(status, {"error": {"message": message, "type": "invalid_request_error", "code": code}})

  def _authorised(self) -> bool:
    given = self.headers.get("Authorization", "").removeprefix("Bearer ").strip() or self.headers.get("x-api-key", "")
    if hmac.compare_digest(given.encode(), self.app.key.encode()):
      return True
    self.close_connection = True  # the body was not read
    self._error(401, "wrong or missing API key; use the key printed by the notebook", "invalid_api_key")
    return False

  def do_GET(self) -> None:  # noqa: N802
    path, _, query = self.path.partition("?")
    if path == "/health":
      return self._json(200, {"ok": True})
    if not self._authorised():
      return None
    if path == "/status":
      return self._json(200, self.app.status())
    if path == "/logs":
      args = dict(p.partition("=")[::2] for p in query.split("&"))
      return self._json(200, {"lines": self.app.tail(args.get("name", "events"), int(re.sub(r"\D", "", args.get("n", "")) or 60))})
    if path == "/v1/models":
      return self._json(200, {"object": "list", "data": [{"id": self.app.model, "object": "model", "owned_by": "ollama"}]})
    if path == "/selftest/stream":
      return self._selftest_stream()
    return self._error(404, "unknown path", "not_found")

  def do_POST(self) -> None:  # noqa: N802
    if not self._authorised():
      return None
    try:
      raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
      body = json.loads(raw)
      assert isinstance(body, dict)
    except (ValueError, AssertionError):
      self.close_connection = True
      return self._error(400, "the body is not a JSON object")
    if self.path.split("?")[0] != "/v1/chat/completions":
      return self._error(404, "this server only serves /v1/chat/completions", "not_found")
    return self._chat(body)

  def _chat(self, body: dict) -> None:
    app, stats = self.app, self.app.stats
    if body.get("model") != app.model:
      return self._error(404, f"this server serves {app.model!r}, not {body.get('model')!r}", "model_not_found")
    chars, images = measure(body)
    tokens = int(chars / stats.chars_per_token) + images * IMAGE_TOKENS
    if tokens + MIN_OUTPUT > app.context:
      app.request_log({"at": time.strftime("%H:%M:%S"), "status": 400, "why": "prompt too long", "estimate": tokens})
      return self._error(400, f"This model's maximum context length is {app.context} tokens; the prompt has about "
                              f"{tokens} input tokens. Shorten it.", "context_length_exceeded")
    room = app.context - tokens - 64
    limits = [k for k in ("max_completion_tokens", "max_tokens") if isinstance(body.get(k), int)]
    for key in limits or ["max_tokens"]:
      body[key] = min(body.get(key) or room, room)
    stream = bool(body.get("stream"))
    rid = stats.begin({"chars": chars, "images": images, "stream": stream, "effort": body.get("reasoning_effort")})
    result: dict = {"status": 0}
    try:
      result = self._forward(rid, json.dumps(body).encode(), stream)
    except OSError as exc:
      result = {"status": 499, "why": f"client left: {type(exc).__name__}"}
      self.close_connection = True
    finally:
      app.request_log(stats.end(rid, **result))

  def _forward(self, rid: int, raw: bytes, stream: bool) -> dict:
    """Relays the Ollama reply, with heartbeats while it is silent."""
    stats, inbox = self.app.stats, queue.Queue()
    conn = http.client.HTTPConnection("127.0.0.1", self.app.s.ollama_port, timeout=None)

    def upstream() -> None:
      try:
        conn.request("POST", "/v1/chat/completions", raw, {"Content-Type": "application/json"})
        reply = conn.getresponse()
        inbox.put(("head", (reply.status, reply.getheader("Content-Type") or "application/json")))
        while chunk := reply.read1(65536):
          inbox.put(("data", chunk))
        inbox.put(("end", None))
      except Exception as exc:  # pylint: disable=broad-except
        inbox.put(("fail", f"{type(exc).__name__}: {exc}"))

    threading.Thread(target=upstream, daemon=True).start()
    began, first, status, sent_head, tail, beats = time.time(), None, 0, False, b"", 0
    last_sent = began
    kind = "text/event-stream" if stream else "application/json"

    def head(code: int, content_type: str) -> None:
      self.send_response(code)
      self.send_header("Content-Type", content_type)
      self.send_header("Cache-Control", "no-cache, no-transform")
      self.send_header("X-Accel-Buffering", "no")
      self.send_header("Transfer-Encoding", "chunked")
      self.end_headers()

    try:
      while True:
        try:
          what, value = inbox.get(timeout=min(1.0, HEARTBEAT_SEC))
        except queue.Empty:
          if self._client_left():  # an SSH forward reports it only this way; writes keep succeeding for a minute or more
            raise ConnectionResetError("end of stream") from None
          if time.time() - last_sent < HEARTBEAT_SEC:
            continue
          last_sent = time.time()
          if not sent_head:  # from here on the status is 200; a later failure goes in the body
            head(200, kind)
            sent_head = True
          if not stream and not tail:
            self._chunk(b" ")
          elif stream and (not tail or tail.endswith(b"\n\n")):
            self._chunk(b": waiting\n\n")
          beats += 1
          continue
        stats.touch(rid)
        last_sent = time.time()
        if what == "head":
          status = value[0]
          if not sent_head:
            head(status, value[1])
            sent_head = True
          if status != 200:
            stream = False
        elif what == "data":
          first = first or time.time()
          tail = (tail + value)[-6000:]
          if status != 200 and kind == "text/event-stream" and beats:
            value = b"data: " + value.strip().replace(b"\n", b" ") + b"\n\n"
          self._chunk(value)
        else:
          if what == "fail":
            message = {"error": {"message": f"Ollama connection failed: {value}", "type": "server_error", "code": "upstream"}}
            if not sent_head:
              self._json(502, message)
              return {"status": 502, "why": value[:200]}
            raw_error = json.dumps(message).encode()
            self._chunk(b"data: " + raw_error + b"\n\n" if kind == "text/event-stream" else raw_error)
            status = 502
          self.wfile.write(b"0\r\n\r\n")
          self.wfile.flush()
          use = usage_of(tail)
          out = {"status": status, **use, "first_byte": round((first or time.time()) - began, 1), "beats": beats}
          if status != 200:
            out["why"] = out.get("why") or tail[-200:].decode("utf-8", "replace") or str(value)[:200]
          elif first and use.get("output") and time.time() - first >= 2:  # unstreamed text arrives all at once
            out["tok_s"] = round(use["output"] / (time.time() - first), 1)
          return out
    finally:
      if conn.sock is not None:  # unblocks the reader thread and makes Ollama stop generating
        try:
          conn.sock.shutdown(2)
        except OSError:
          pass
      conn.close()

  def _client_left(self) -> bool:
    try:
      return bool(select.select([self.connection], [], [], 0)[0]) and self.connection.recv(1, socket.MSG_PEEK) == b""
    except OSError:
      return True

  def _chunk(self, data: bytes) -> None:
    self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
    self.wfile.flush()

  def _selftest_stream(self) -> None:
    """Six events one second apart: shows whether the tunnel passes a stream on or holds it back."""
    self.send_response(200)
    self.send_header("Content-Type", "text/event-stream")
    self.send_header("Cache-Control", "no-cache, no-transform")
    self.send_header("Transfer-Encoding", "chunked")
    self.end_headers()
    for n in range(6):
      self._chunk(f"data: {n}\n\n".encode())
      time.sleep(1)
    self.wfile.write(b"0\r\n\r\n")


# --- server -----------------------------------------------------------------------------------------


class Server:
  """Everything the notebook cells call, in order: preflight, install, start, open_tunnel, monitor."""

  def __init__(self, settings: Settings):
    self.s = settings
    self.key = settings.api_key or secrets.token_hex(24)
    self.model, self.context, self.vram_mib = "", 0, 0
    self.url, self.tunnel_kind, self.url_changes = "", "", 0
    self.prompt_tok_s = 0.0
    self.stats = Stats()
    self.gateway: Gateway | None = None
    self.ollama: subprocess.Popen | None = None
    self.tunnel: subprocess.Popen | None = None
    self.restarts = collections.Counter()
    os.makedirs(settings.log_dir, exist_ok=True)

  # logs

  def log(self, text: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {text}"
    print(line, flush=True)
    with open(os.path.join(self.s.log_dir, "events.log"), "a", encoding="utf-8") as fh:
      fh.write(line + "\n")

  def request_log(self, row: dict) -> None:
    with open(os.path.join(self.s.log_dir, "requests.jsonl"), "a", encoding="utf-8") as fh:
      fh.write(json.dumps(row) + "\n")

  def tail(self, name: str, n: int) -> list[str]:
    files = {"events": "events.log", "requests": "requests.jsonl", "ollama": "ollama.log", "tunnel": "tunnel.log"}
    path = os.path.join(self.s.log_dir, files.get(name, "events.log"))
    if not os.path.exists(path):
      return []
    with open(path, "rb") as fh:
      fh.seek(max(0, os.path.getsize(path) - 200_000))
      lines = fh.read().decode("utf-8", "replace").splitlines()
    secret = [x for x in (self.key, self.s.ngrok_token) if x]
    return [re.sub("|".join(map(re.escape, secret)), "***", ln) for ln in lines[-min(n, 500):]]

  # step 1

  def preflight(self) -> None:
    """Stops within seconds when this runtime cannot do the job."""
    gpu = self.gpu()
    if not gpu:
      raise Failure("No GPU. Runtime > Change runtime type > T4 GPU (or better), then Run all again.")
    self.vram_mib = gpu["total_mib"]
    free_gb = shutil.disk_usage("/").free / 1e9
    self.log(f"GPU {gpu['name']}, {gpu['total_mib']} MiB; disk free {free_gb:.0f} GB")
    if gpu["used_mib"] > 1500 and self.ollama is None:
      self.log(f"note: {gpu['used_mib']} MiB of VRAM is already used; an earlier Ollama is stopped in the next step")
    if free_gb < 25:
      raise Failure(f"Only {free_gb:.0f} GB of disk is free; 25 GB is needed. Runtime > Disconnect and delete runtime, then retry.")
    if self.s.model != "auto" and self.s.model.startswith(("gemma3", "llama2", "codellama")):
      raise Failure(f"{self.s.model} has no tool calling in Ollama, so the harness cannot work with it. Use MODEL = 'auto'.")
    if self.s.tunnel in ("auto", "ngrok") and not self.s.ngrok_token:
      if self.s.tunnel == "ngrok":
        raise Failure("TUNNEL is 'ngrok' but there is no NGROK_AUTHTOKEN secret (key icon in the left sidebar).")
      self.log("note: no NGROK_AUTHTOKEN secret, so a Cloudflare quick tunnel is used; its address changes if it restarts")

  @staticmethod
  def gpu() -> dict:
    """The GPU this server runs on: two servers may share a machine, one per GPU."""
    try:
      own = os.environ.get("CUDA_VISIBLE_DEVICES", "0").split(",")[0] or "0"
      out = subprocess.run(["nvidia-smi", "-i", own, "--query-gpu=name,memory.total,memory.used,utilization.gpu,temperature.gpu",
                            "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=15).stdout
      name, total, used, util, temp = [x.strip() for x in out.splitlines()[0].split(",")]
      return {"name": name, "total_mib": int(total), "used_mib": int(used), "util": int(util), "temp": int(temp)}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
      return {}

  @staticmethod
  def ram() -> dict:
    """Total and available system memory in MiB."""
    try:
      with open("/proc/meminfo", encoding="ascii") as fh:
        rows = dict(line.split(":", 1) for line in fh)
      return {"total_mib": int(rows["MemTotal"].split()[0]) // 1024, "free_mib": int(rows["MemAvailable"].split()[0]) // 1024}
    except (OSError, KeyError, ValueError):
      return {}

  # step 2

  def install(self) -> None:
    """Installs what is missing; safe to run again."""
    if not shutil.which("ollama"):
      self._retry("install zstd", "command -v zstd >/dev/null || (apt-get update -qq && apt-get install -y -qq zstd) >/dev/null 2>&1")
      self._retry("install Ollama", "curl -fsSL --retry 3 https://ollama.com/install.sh | sh >/dev/null 2>&1; command -v ollama >/dev/null")
    if self.s.ngrok_token and self.s.tunnel in ("auto", "ngrok") and not shutil.which("ngrok"):
      self._retry("install ngrok", f"curl -fsSL --retry 3 {NGROK_TGZ} | tar -xz -C /usr/local/bin ngrok")
    if self.s.tunnel in ("auto", "cloudflare") and not shutil.which("cloudflared"):
      self._retry("install cloudflared", f"curl -fsSL --retry 3 -o /usr/local/bin/cloudflared {CLOUDFLARED} "
                                         "&& chmod +x /usr/local/bin/cloudflared")
    version = subprocess.run(["ollama", "--version"], capture_output=True, text=True).stdout.strip().splitlines()
    self.log(f"installed: {version[-1] if version else 'ollama'}")

  def _retry(self, what: str, command: str, tries: int = 3) -> None:
    for n in range(1, tries + 1):
      if subprocess.run(["bash", "-o", "pipefail", "-c", command]).returncode == 0:
        return
      self.log(f"{what} failed (attempt {n} of {tries})")
      time.sleep(5 * n)
    raise Failure(f"Could not {what}. Run this cell again; if it keeps failing, restart the runtime.")

  # step 3

  def start(self) -> None:
    """Finds the best model and the largest context that fit entirely on the GPU, then tests them."""
    if self.gateway is None:  # before the download: a port clash must not cost GPU minutes
      try:
        self.gateway = Gateway(self)
      except OSError as exc:
        raise Failure(f"Port {self.s.gateway_port} is taken ({exc}); set another gateway_port.") from None
      threading.Thread(target=self.gateway.serve_forever, daemon=True).start()
    names = [self.s.model] if self.s.model != "auto" else candidates(self.vram_mib)
    for name in names:
      self._run_ollama(4096)
      self._pull(name)
      if self._fit(name):
        break
      self.log(f"{name} does not fit this GPU with {self.s.min_context} tokens of context")
    else:
      raise Failure(f"None of {names} fits. Use MODEL = 'auto', a larger GPU, or a smaller MIN_CONTEXT (not below 32768).")
    self._test(f"http://127.0.0.1:{self.s.gateway_port}")
    self.log(f"READY locally: {self.model}, {self.context} tokens of context, reads ~{self.prompt_tok_s:.0f} tokens/s")

  def _run_ollama(self, context: int) -> None:
    if not os.environ.get("STAMP_KEEP_OTHERS"):  # set for a second server beside another one
      subprocess.run(["pkill", "-f", "ollama serve"], check=False)
    if self.ollama is not None:
      self.ollama.terminate()
      try:
        self.ollama.wait(20)
      except subprocess.TimeoutExpired:
        self.ollama.kill()
    time.sleep(2)
    env = {**os.environ, "OLLAMA_HOST": f"127.0.0.1:{self.s.ollama_port}", "OLLAMA_CONTEXT_LENGTH": str(context),
           "OLLAMA_KEEP_ALIVE": "-1", "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1",
           "OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0",
           # llama-server keeps old prompts (8 GiB by default) and up to 32 checkpoints of ~170 MB in system RAM;
           # a free Colab VM has 12.7 GB, and the kernel killed the model 55 minutes into the first run
           "LLAMA_ARG_CACHE_RAM": "2048", "LLAMA_ARG_CTX_CHECKPOINTS": "8"}
    with open(os.path.join(self.s.log_dir, "ollama.log"), "ab") as out:
      self.ollama = subprocess.Popen(["ollama", "serve"], env=env, stdout=out, stderr=out)
    for _ in range(60):
      if self._ollama_ok():
        return
      time.sleep(1)
    raise Failure("Ollama did not start:\n" + "\n".join(self.tail("ollama", 15)))

  def _ollama_ok(self) -> bool:
    try:
      return http_json(f"http://127.0.0.1:{self.s.ollama_port}/api/version", timeout=10)[0] == 200
    except OSError:
      return False

  def _pull(self, name: str) -> None:
    self.log(f"downloading {name} (a few minutes the first time)")
    for n in range(1, 5):  # a repeated pull resumes
      if subprocess.run(["ollama", "pull", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        env={**os.environ, "OLLAMA_HOST": f"127.0.0.1:{self.s.ollama_port}"}).returncode == 0:
        break
      self.log(f"download interrupted (attempt {n} of 4)")
      time.sleep(10 * n)
    else:
      raise Failure(f"Could not download {name}: check the tag at https://ollama.com/library and run this cell again.")
    _, info = http_json(f"http://127.0.0.1:{self.s.ollama_port}/api/show", {"model": name}, timeout=30)
    abilities = info.get("capabilities")
    if isinstance(abilities, list) and "tools" not in abilities:
      raise Failure(f"{name} has no tool calling (Ollama lists {abilities}); the harness cannot work with it.")

  def _fit(self, name: str) -> bool:
    for size in contexts(self.s):
      self._run_ollama(size)
      if self._load(name):
        row = self._loaded()
        share = row.get("size_vram", 0) / max(1, row.get("size", 1))
        self.log(f"{name} with {size} tokens: {share:.0%} on the GPU")
        if share >= FULL_GPU and row.get("context_length", size) >= size:
          self.model, self.context = name, size
          return True
      else:
        self.log(f"{name} with {size} tokens: out of memory")
    return False

  def _load(self, name: str) -> bool:
    try:
      status, _ = http_json(f"http://127.0.0.1:{self.s.ollama_port}/api/generate", {"model": name, "keep_alive": -1}, timeout=600)
      return status == 200
    except OSError:
      return False

  def _loaded(self) -> dict:
    try:
      rows = http_json(f"http://127.0.0.1:{self.s.ollama_port}/api/ps", timeout=10)[1].get("models") or []
    except OSError:
      rows = []
    return rows[0] if rows else {}

  # tests: what the harness will do, before it does it

  def _test(self, base: str) -> None:
    auth = {"Authorization": f"Bearer {self.key}"}
    chat = f"{base}/v1/chat/completions"
    if http_json(chat, {"model": self.model}, {"Authorization": "Bearer wrong"}, 30)[0] != 401:
      raise Failure("The gateway accepted a wrong key; do not share the address.")
    status, reply = http_json(chat, {"model": self.model, "messages": [{"role": "user", "content": "x " * 4 * self.context}]}, auth, 60)
    if status != 400 or "maximum context length" not in str(reply):
      raise Failure(f"An over-long prompt was not refused: {status} {str(reply)[:200]}")
    tool = {"type": "function", "function": {"name": "read_file", "description": "Read a file", "parameters": {
        "type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}
    ask = {"model": self.model, "tools": [tool], "max_tokens": 2048, "reasoning_effort": "low",
           "messages": [{"role": "user", "content": "Call read_file with the path /app/task.md. Do nothing else."}]}
    for attempt in (1, 2, 3):
      status, reply = http_json(chat, ask, auth, 600)
      calls = ((reply.get("choices") or [{}])[0].get("message") or {}).get("tool_calls") or []
      if status == 200 and calls and "task.md" in str(calls[0]):
        break
      self.log(f"tool-call test, attempt {attempt}: {status}, no usable call")
    else:
      raise Failure(f"{self.model} did not make a tool call: {str(reply)[:300]}")
    image = "data:image/png;base64," + base64.b64encode(png(64, (200, 30, 30))).decode()
    status, reply = http_json(chat, {"model": self.model, "max_tokens": 512, "reasoning_effort": "low", "messages": [{
        "role": "user", "content": [{"type": "text", "text": "Which colour is this?"},
                                    {"type": "image_url", "image_url": {"url": image}}]}]}, auth, 600)
    if status != 200:
      raise Failure(f"{self.model} refused an image: {status} {str(reply)[:300]}")
    filler = "\n".join(f"grid {n}: load {n * 1.37:.2f} kN, span {n % 9 + 3}.5 m" for n in range(500))
    begin = time.time()
    status, reply = http_json(chat, {"model": self.model, "max_tokens": 16, "reasoning_effort": "low",
                                     "messages": [{"role": "user", "content": filler + "\nReply OK."}]}, auth, 900)
    usage = reply.get("usage") or {}
    self.prompt_tok_s = usage.get("prompt_tokens", 0) / max(0.1, time.time() - begin)
    if status != 200 or self.prompt_tok_s < 60:
      raise Failure(f"Too slow or failing on a long prompt ({status}, {self.prompt_tok_s:.0f} tokens/s): a one-hour task would be wasted.")

  # step 4

  def open_tunnel(self) -> str:
    """Opens a tunnel that passes the public tests and prints the command for the Mac."""
    kinds = [self.s.tunnel] if self.s.tunnel != "auto" else (["ngrok"] if self.s.ngrok_token else []) + ["cloudflare"]
    for kind in kinds:
      for attempt in (1, 2):
        try:
          self._start_tunnel(kind)
          self._test_public()
          self.log(f"tunnel is up ({kind}): {self.url}")
          self.print_command()
          return self.url
        except (Failure, OSError) as exc:
          self.log(f"{kind} tunnel, attempt {attempt}: {exc}")
          time.sleep(5)
    raise Failure("No tunnel passed its tests. Add an NGROK_AUTHTOKEN secret (free at ngrok.com) and run this cell again.")

  def _start_tunnel(self, kind: str) -> None:
    if self.tunnel is not None and self.tunnel.poll() is None:
      self.tunnel.terminate()
      self.tunnel.wait(10)
    path = os.path.join(self.s.log_dir, "tunnel.log")
    env = dict(os.environ)
    if kind == "ngrok":
      if subprocess.run(["ngrok", "config", "add-authtoken", self.s.ngrok_token], capture_output=True).returncode:
        raise Failure("ngrok did not accept the token; check the NGROK_AUTHTOKEN secret")  # never echo the command
      command = ["ngrok", "http", str(self.s.gateway_port), "--log=stdout"]
    else:
      command = ["cloudflared", "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.s.gateway_port}"]
    with open(path, "wb") as out:
      self.tunnel = subprocess.Popen(command, stdout=out, stderr=out, env=env)
    for _ in range(45):
      time.sleep(1)
      url = self._tunnel_url(kind)
      if url:
        self.url_changes += bool(self.url and url != self.url)
        self.url, self.tunnel_kind = url, kind
        return
      if self.tunnel.poll() is not None:
        break
    raise Failure("no public address: " + " | ".join(self.tail("tunnel", 4))[-500:])

  def _tunnel_url(self, kind: str) -> str:
    if kind == "cloudflare":
      found = re.findall(r"https://[a-z0-9-]+\.trycloudflare\.com", "\n".join(self.tail("tunnel", 200)))
      return next((u for u in found if "//api." not in u), "")
    for path, rows, field in (("endpoints", "endpoints", "url"), ("tunnels", "tunnels", "public_url")):
      try:
        status, reply = http_json(f"http://127.0.0.1:4040/api/{path}", timeout=5)
      except OSError:
        return ""
      for row in reply.get(rows) or [] if status == 200 else []:
        if str(row.get(field, "")).startswith("https://"):
          return row[field].rstrip("/")
    return ""

  def _public_ok(self) -> bool:
    try:
      return http_json(f"{self.url}/health", timeout=20)[1].get("ok") is True
    except OSError:
      return False

  def _test_public(self) -> None:
    for _ in range(12):  # a new hostname needs a moment in DNS
      if self._public_ok():
        break
      time.sleep(5)
    else:
      raise Failure("the public address does not answer")
    if http_json(f"{self.url}/status", timeout=20)[0] != 401:
      raise Failure("the public address answers without the key")
    request = urllib.request.Request(f"{self.url}/selftest/stream", headers={
        "Authorization": f"Bearer {self.key}", "User-Agent": "stamp-colab", "ngrok-skip-browser-warning": "1"})
    begin, arrived = time.time(), []
    with urllib.request.urlopen(request, timeout=60) as r:
      while line := r.readline():
        if line.startswith(b"data:"):
          arrived.append(time.time() - begin)
    if len(arrived) != 6 or arrived[-1] - arrived[0] < 3:
      raise Failure("this tunnel holds streamed replies back, so heartbeats would not get through")

  def print_command(self) -> None:
    print("\n" + "=" * 78 + "\nOn the Mac, from the repo root:\n\n"
          f"  .venv/bin/python tools/colab_client.py connect {self.url} {self.key}\n"
          "  .venv/bin/python tools/colab_client.py run --tasks roof-deck-design\n\n"
          "Check on it at any time (Mac):\n  .venv/bin/python tools/colab_client.py status\n" + "=" * 78 + "\n", flush=True)

  # step 5

  def status(self) -> dict:
    now, st = time.time(), self.stats
    with st.lock:
      active = [{"secs": round(now - a["start"]), "silent": round(now - a["last_byte"]), "chars": a["chars"]} for a in st.active.values()]
      out = {"model": self.model, "context": self.context, "url": self.url, "tunnel": self.tunnel_kind,
             "url_changes": self.url_changes, "uptime_min": round((now - st.started) / 60, 1),
             "idle_min": 0.0 if active else round((now - st.last_activity) / 60, 1), "active": active,
             "totals": dict(st.total), "recent": list(st.recent)[-8:], "restarts": dict(self.restarts),
             "read_tok_s": round(self.prompt_tok_s)}
    out["release_in_min"] = self._release_in(out["idle_min"])
    out["gpu"], out["ram"] = self.gpu(), self.ram()
    return out

  def _release_in(self, idle: float) -> float | None:
    limit = self.s.idle_minutes if self.stats.total["requests"] > self._warmup else self.s.first_request_minutes
    return None if self.s.idle_minutes <= 0 else round(max(0.0, limit - idle), 1)

  _warmup = 0  # requests made by the self-tests, which do not count as use

  def monitor(self, every: float = 20.0, rounds: int | None = None) -> None:
    """Supervises until idle, printing a line a minute. Interrupt the cell to stop watching; the server stays up."""
    self._warmup = self.stats.total["requests"]
    self.stats.last_activity = time.time()
    last_line, bad_tunnel, bad_ollama, n = 0.0, 0, 0, 0
    self.log("watching; keep this tab open. Interrupting this cell only stops the watching")
    try:
      while rounds is None or n < rounds:
        n += 1
        bad_ollama = 0 if self._ollama_ok() else bad_ollama + 1
        with self.stats.lock:
          stalled = any(time.time() - a["last_byte"] > STALL_SEC for a in self.stats.active.values())
        stalled = stalled and self.gpu().get("util", 0) < 20  # a long tool call is generated silently
        if (self.ollama is not None and self.ollama.poll() is not None) or bad_ollama >= 3 or stalled:
          self._recover_ollama("stalled" if stalled else "not answering")
          bad_ollama = 0
        elif n % 6 == 0 and not self.stats.active and not self._loaded():
          self.log("the model was unloaded; loading it again")
          self._load(self.model)
        if n % 3 == 0 and self.s.tunnel != "none":
          bad_tunnel = 0 if self._public_ok() else bad_tunnel + 1
          if bad_tunnel >= 2 or (self.tunnel is not None and self.tunnel.poll() is not None):
            self._recover_tunnel()
            bad_tunnel = 0
        now = self.status()
        if time.time() - last_line >= 60:
          last_line = time.time()
          self.log(self._line(now))
        if now["release_in_min"] == 0 and not now["active"]:
          self.release(f"no request for {now['idle_min']:.0f} minutes")
          return
        time.sleep(every)
    except KeyboardInterrupt:
      self.log("stopped watching; the server is still up and still uses the GPU. Run the last cell to release it")

  def _line(self, now: dict) -> str:
    t, g = now["totals"], now["gpu"]
    busy = f"working {now['active'][0]['secs']}s" if now["active"] else f"idle {now['idle_min']:.0f}m"
    left = "" if now["release_in_min"] is None or now["active"] else f" (releases in {now['release_in_min']:.0f}m)"
    speed = [r["tok_s"] for r in now["recent"] if r.get("tok_s")]
    return (f"{busy}{left} | {max(0, t.get('requests', 0) - self._warmup)} requests, {t.get('errors', 0)} errors | "
            f"read {t.get('prompt', 0) / 1000:.0f}k (cached {t.get('cached', 0) / 1000:.0f}k), wrote {t.get('output', 0) / 1000:.0f}k"
            f"{f' at {speed[-1]:.0f} tok/s' if speed else ''} | GPU {g.get('util', '?')}% {g.get('used_mib', 0) / 1024:.1f}GB {g.get('temp', '?')}C"
            f" | RAM free {now['ram'].get('free_mib', 0) / 1024:.1f}GB | up {now['uptime_min']:.0f}m")

  def _recover_ollama(self, why: str) -> None:
    self.restarts["ollama"] += 1
    self.log(f"Ollama is {why}; restarting it (the harness retries by itself)")
    try:
      self._run_ollama(self.context)
      self.log("Ollama is back" if self._load(self.model) else "the model did not load; trying again in a moment")
    except Failure as exc:
      self.log(str(exc)[:500])

  def _recover_tunnel(self) -> None:
    self.restarts["tunnel"] += 1
    old = self.url
    self.log("the tunnel is down; reopening it")
    try:
      self._start_tunnel(self.tunnel_kind)
    except (Failure, OSError, subprocess.SubprocessError) as exc:
      self.log(f"tunnel: {str(exc)[:300]}")
      return
    if self.url == old:
      self.log("the tunnel is back at the same address; a running eval carries on")
    else:
      self.log("THE ADDRESS CHANGED: a running eval cannot continue. Stop it and connect again:")
      self.print_command()

  def release(self, why: str = "asked to") -> None:
    """Saves the logs and gives the VM back, so no more GPU time is used."""
    self.log(f"releasing the GPU: {why}")
    if self.s.drive_dir:
      try:
        shutil.copytree(self.s.log_dir, os.path.join(self.s.drive_dir, time.strftime("%Y%m%d-%H%M%S")))
      except OSError as exc:
        self.log(f"could not copy the logs to Drive: {exc}")
    for proc in (self.tunnel, self.ollama):
      if proc is not None and proc.poll() is None:
        proc.terminate()
    try:
      from google.colab import runtime  # type: ignore  # pylint: disable=import-outside-toplevel
    except ImportError:
      return
    runtime.unassign()


def png(side: int, rgb: tuple[int, int, int]) -> bytes:
  """A plain square, without needing an imaging library."""
  def part(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

  rows = (b"\0" + bytes(rgb) * side) * side
  return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0))
          + part(b"IDAT", zlib.compress(rows)) + part(b"IEND", b""))


def secret(name: str) -> str:
  """A Colab secret, or "" when it is absent or this notebook has no access to it."""
  try:
    from google.colab import userdata  # type: ignore  # pylint: disable=import-outside-toplevel

    return userdata.get(name) or ""
  except Exception:  # pylint: disable=broad-except
    return ""
