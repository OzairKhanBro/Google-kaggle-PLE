"""Colab gateway, supervision and Mac client, against a fake Ollama: no GPU, no network."""

from __future__ import annotations

import json
import socket
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import openai
import pytest

from stamp import llm as llm_mod
from stamp.config import Config
from stamp.llm import LLM
from tests.fakes import FakeSession
from tools import build_colab_notebook, colab_client, colab_server
from tools.colab_server import Server, Settings, http_json


def free_port() -> int:
  with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    return s.getsockname()[1]


class FakeOllama(BaseHTTPRequestHandler):
  """Behaviour is picked by the last user message: `slow`, `fail`, `drop`, `hang`, else a plain reply."""

  protocol_version = "HTTP/1.1"

  def log_message(self, *a):
    pass

  def _json(self, status, body):
    raw = json.dumps(body).encode()
    self.send_response(status)
    self.send_header("Content-Type", "application/json")
    self.send_header("Content-Length", str(len(raw)))
    self.end_headers()
    self.wfile.write(raw)

  def do_GET(self):
    self._json(200, {"version": "x", "models": [{"size": 100, "size_vram": 100, "context_length": 65536}]})

  def do_POST(self):
    body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
    self.server.seen.append(body)
    what = body["messages"][-1]["content"] if body.get("messages") else ""
    if what in ("slow", "slowfail"):
      time.sleep(0.7)
    if what == "verysilent":
      time.sleep(5)
    if what in ("fail", "slowfail"):
      return self._json(500, {"error": {"message": "runner crashed", "type": "api_error"}})
    if what == "drop":
      self.close_connection = True
      return self.connection.shutdown(socket.SHUT_RDWR)
    usage = {"prompt_tokens": 1000, "prompt_tokens_details": {"cached_tokens": 900}, "completion_tokens": 7}
    if not body.get("stream"):
      return self._json(200, {"choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}], "usage": usage})
    self.send_response(200)
    self.send_header("Content-Type", "text/event-stream")
    self.send_header("Transfer-Encoding", "chunked")
    self.end_headers()
    chunk = lambda d: {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "m", "choices": d}
    events = [chunk([{"index": 0, "delta": {"content": "hel"}}]), chunk([{"index": 0, "delta": {"content": "lo"}}]),
              chunk([{"index": 0, "delta": {}, "finish_reason": "stop"}]), {**chunk([]), "usage": usage}]
    try:
      for e in events + (["again"] * 400 if what == "hang" else []):
        data = f"data: {json.dumps(events[0] if e == 'again' else e)}\n\n".encode()
        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
        self.wfile.flush()
        time.sleep(0.02)
      self.wfile.write(b"e\r\ndata: [DONE]\n\n\r\n0\r\n\r\n")
    except OSError:
      self.server.aborted.set()


@pytest.fixture
def server(tmp_path, monkeypatch):
  monkeypatch.setattr(colab_server, "HEARTBEAT_SEC", 0.2)
  ollama = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
  ollama.seen, ollama.aborted = [], threading.Event()
  ollama.handle_error = lambda *a: None
  threading.Thread(target=ollama.serve_forever, daemon=True).start()
  srv = Server(Settings(log_dir=str(tmp_path / "logs"), ollama_port=ollama.server_port, gateway_port=free_port()))
  srv.model, srv.context, srv.fake = "gemma4:test", 65536, ollama
  srv.gateway = colab_server.Gateway(srv)
  threading.Thread(target=srv.gateway.serve_forever, daemon=True).start()
  srv.base = f"http://127.0.0.1:{srv.s.gateway_port}"
  srv.url = srv.base
  yield srv
  srv.gateway.shutdown()
  srv.gateway.server_close()
  ollama.shutdown()
  ollama.server_close()


def post(srv, text, key=None, **body):
  return http_json(f"{srv.base}/v1/chat/completions", {"model": srv.model, "messages": [{"role": "user", "content": text}], **body},
                   {"Authorization": f"Bearer {key or srv.key}"}, 20)


def wait_rows(srv, n):
  for _ in range(150):
    if len(srv.stats.recent) >= n:
      return list(srv.stats.recent)
    time.sleep(0.02)
  raise AssertionError("request not recorded")


async def harness_call(srv, text):
  """The call exactly as the harness makes it."""
  llm = LLM(Config(model_name=srv.model, base_url=srv.base + "/v1", api_key=srv.key), FakeSession())
  llm.waits = ()
  return await llm.chat([{"role": "user", "content": text}], [], effort="low", max_output_tokens=16384)


async def test_harness_stream_survives_heartbeats_and_reports_usage(server):
  reply = await harness_call(server, "slow")
  assert reply.text == "hello" and reply.finish_reason == "stop"
  assert (reply.usage.input_tokens, reply.usage.cache_read_tokens, reply.usage.output_tokens) == (1000, 900, 7)
  row = wait_rows(server, 1)[0]
  assert row["beats"] >= 2 and row["status"] == 200 and row["prompt"] == 1000 and row["finish"] == "stop"
  logged = (open(f"{server.s.log_dir}/requests.jsonl").read())
  assert "slow" not in logged and "hello" not in logged, "contents are never logged"


def test_non_streamed_judge_call_gets_whitespace_heartbeats(server):
  status, body = post(server, "slow")
  assert status == 200 and body["choices"][0]["message"]["content"] == "hi"
  assert wait_rows(server, 1)[0]["beats"] >= 2


async def test_failures_reach_the_harness_as_retryable(server):
  with pytest.raises(openai.APIStatusError) as e:
    await harness_call(server, "fail")
  assert e.value.status_code == 500
  with pytest.raises(llm_mod.StreamCut, match="runner crashed"):  # after a heartbeat the status is already 200
    await harness_call(server, "slowfail")
  with pytest.raises(openai.APIStatusError) as e:
    await harness_call(server, "drop")
  assert e.value.status_code == 502
  assert [r["status"] for r in wait_rows(server, 3)] == [500, 500, 502]


async def test_over_long_prompt_is_refused_in_words_the_harness_understands(server):
  with pytest.raises(llm_mod.ContextFull) as e:
    await harness_call(server, "12.5 kN " * 60000)
  assert e.value.window == 65536 and e.value.prompt_tokens > 65536
  assert server.fake.seen == []


def test_output_is_clamped_to_the_room_left(server):
  text = "x" * 130000
  post(server, text, max_tokens=60000)
  post(server, text)
  room = [b["max_tokens"] for b in server.fake.seen]
  assert 14000 < room[0] < 16000 and room[1] == pytest.approx(room[0], rel=0.05)


def test_estimate_is_recalibrated_from_real_token_counts():
  st = colab_server.Stats()
  st.end(st.begin({"chars": 22000, "images": 0}), status=200, prompt=10000)
  assert st.chars_per_token == pytest.approx(2.2 * 0.97)
  st.end(st.begin({"chars": 90000, "images": 2}), status=200, prompt=10000)
  assert st.chars_per_token == pytest.approx(2.2 * 0.97), "image requests do not count"


def test_only_the_key_opens_the_api_and_only_chat_is_served(server):
  assert post(server, "x", key="wrong")[0] == 401
  auth = {"Authorization": f"Bearer {server.key}"}
  assert http_json(server.base + "/status")[0] == 401 and http_json(server.base + "/logs")[0] == 401
  assert http_json(server.base + "/health") == (200, {"ok": True})
  assert http_json(server.base + "/api/pull", {"model": "x"}, auth)[0] == 404
  assert http_json(server.base + "/v1/chat/completions", {"model": "other", "messages": []}, auth)[0] == 404
  assert server.fake.seen == []


def test_client_that_leaves_frees_the_gpu(server):
  body = json.dumps({"model": server.model, "stream": True, "messages": [{"role": "user", "content": "hang"}]}).encode()
  with socket.create_connection(("127.0.0.1", server.s.gateway_port)) as s:
    s.sendall(f"POST /v1/chat/completions HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {server.key}\r\n"
              f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
    s.recv(500)
  assert server.fake.aborted.wait(5), "the upstream generation was stopped"
  assert wait_rows(server, 1)[0]["status"] == 499 and not server.stats.active


def test_half_closed_client_is_noticed_while_ollama_is_silent(server, monkeypatch):
  """An SSH forward passes on only the end of the client's stream; writes would go on succeeding."""
  monkeypatch.setattr(colab_server, "HEARTBEAT_SEC", 30)
  body = json.dumps({"model": server.model, "messages": [{"role": "user", "content": "verysilent"}]}).encode()
  with socket.create_connection(("127.0.0.1", server.s.gateway_port)) as s:
    s.sendall(f"POST /v1/chat/completions HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {server.key}\r\n"
              f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
    time.sleep(0.2)
    s.shutdown(socket.SHUT_WR)
    began = time.time()
    assert wait_rows(server, 1)[0]["status"] == 499 and time.time() - began < 2


def test_logs_hide_secrets(server):
  server.s.ngrok_token = "tok_123"
  server.log(f"key {server.key} token tok_123")
  assert server.tail("events", 1)[0].endswith("key *** token ***")


# --- picking a model and a context -------------------------------------------------------------------


def test_candidates_fit_the_card():
  assert colab_server.candidates(15360)[0] == "gemma4:12b-it-qat"
  assert colab_server.candidates(23034)[0] == "gemma4:26b"
  assert colab_server.contexts(Settings()) == [131072, 98304, 65536, 49152]


@pytest.mark.parametrize("fits,model,context", [
    ({("gemma4:12b-it-qat", 65536), ("gemma4:12b-it-qat", 49152)}, "gemma4:12b-it-qat", 65536),
    ({("gemma4:e4b-it-qat", 131072)}, "gemma4:e4b-it-qat", 131072),
])
def test_start_takes_the_largest_context_fully_on_the_gpu(tmp_path, monkeypatch, fits, model, context):
  srv = Server(Settings(log_dir=str(tmp_path)))
  srv.vram_mib, srv.gateway, now = 15360, object(), {}
  monkeypatch.setattr(srv, "_run_ollama", lambda size: now.update(size=size))
  monkeypatch.setattr(srv, "_pull", lambda name: None)
  monkeypatch.setattr(srv, "_load", lambda name: now.update(name=name) or now["size"] < 131072 or (name, 131072) in fits)
  monkeypatch.setattr(srv, "_loaded", lambda: {"size": 100, "context_length": now["size"],
                                               "size_vram": 100 if (now["name"], now["size"]) in fits else 80})
  monkeypatch.setattr(srv, "_test", lambda base: None)
  srv.start()
  assert (srv.model, srv.context) == (model, context)
  fits.clear()
  with pytest.raises(colab_server.Failure, match="fits"):
    srv.start()


def test_preflight_stops_early(tmp_path, monkeypatch):
  srv = Server(Settings(log_dir=str(tmp_path), model="gemma3:12b"))
  monkeypatch.setattr(srv, "gpu", dict)
  with pytest.raises(colab_server.Failure, match="No GPU"):
    srv.preflight()
  monkeypatch.setattr(srv, "gpu", lambda: {"name": "T4", "total_mib": 15360, "used_mib": 0})
  monkeypatch.setattr(colab_server.shutil, "disk_usage", lambda p: type("D", (), {"free": 60e9}))
  with pytest.raises(colab_server.Failure, match="no tool calling"):
    srv.preflight()


# --- supervision ---------------------------------------------------------------------------------------


def test_monitor_releases_an_idle_gpu_but_never_a_busy_one(server, monkeypatch):
  released = []
  monkeypatch.setattr(server, "release", released.append)
  server.s.idle_minutes, server.s.first_request_minutes = 0.001, 0.002
  rid = server.stats.begin({"chars": 1})
  server.monitor(every=0.05, rounds=5)
  assert released == []
  server.stats.end(rid, status=200)
  server.monitor(every=0.05, rounds=20)
  assert len(released) == 1 and "no request" in released[0]


def test_monitor_restarts_ollama_and_the_tunnel(server, monkeypatch):
  done = []
  dead = subprocess.Popen(["true"])
  dead.wait()
  monkeypatch.setattr(server, "_run_ollama", lambda c: (done.append(("ollama", c)), setattr(server, "ollama", None)))
  monkeypatch.setattr(server, "_load", lambda m: True)
  monkeypatch.setattr(server, "_start_tunnel", lambda k: (done.append(("tunnel", k)), setattr(server, "tunnel", None)))
  server.ollama = server.tunnel = dead
  server.tunnel_kind = "ngrok"
  server.monitor(every=0.01, rounds=4)
  assert done == [("ollama", 65536), ("tunnel", "ngrok")]
  assert server.status()["restarts"] == {"ollama": 1, "tunnel": 1}


def test_public_test_rejects_a_tunnel_that_buffers(server, monkeypatch):
  server._test_public()  # the local gateway streams

  class Buffered:
    lines = [b"data: 0\n"] * 6

    def __enter__(self):
      return self

    def __exit__(self, *a):
      pass

    def readline(self):
      return self.lines.pop() if self.lines else b""

  real = urllib.request.urlopen
  monkeypatch.setattr(urllib.request, "urlopen", lambda r, timeout=0: Buffered() if "selftest" in r.full_url else real(r, timeout=timeout))
  with pytest.raises(colab_server.Failure, match="holds streamed replies back"):
    server._test_public()


# --- notebook and Mac client ------------------------------------------------------------------------------


def test_notebook_is_current_and_holds_no_secret():
  text = build_colab_notebook.NOTEBOOK.read_text(encoding="utf-8")
  assert text == build_colab_notebook.build(), "run python tools/build_colab_notebook.py"
  nb = json.loads(text)
  assert "set_auth_token" not in text and all(not c.get("outputs") for c in nb["cells"])
  for c in nb["cells"]:
    source = "".join(c["source"])
    if c["cell_type"] == "code":
      compile(source.split("\n", 1)[1] if source.startswith("%%") else source, "cell", "exec")


def test_client_run_passes_the_real_context_and_only_the_session_key(server, monkeypatch, tmp_path):
  seen = {}

  def fake_run(command, cwd=None, env=None, **kw):
    if "ablate.py" not in str(command):
      raise OSError("no nvidia-smi here")
    seen.update(command=command, env=env, file=open(command[command.index("--env") + 1]).read())
    return subprocess.CompletedProcess(command, 0)

  env = tmp_path / ".env"
  env.write_text("HF_TOKEN=hf\nGEMINI_API_KEY=cloudkey\nJUDGE_MODEL=other\n")
  monkeypatch.setenv("GEMINI_API_KEY", "cloudkey")
  monkeypatch.setattr(colab_client, "load", lambda: {"url": server.base, "key": server.key})
  monkeypatch.setattr(colab_client, "prep", lambda tasks, env: True)
  monkeypatch.setattr(colab_client, "ENTRY", tmp_path / "none")
  monkeypatch.setattr(colab_client, "check", lambda state: colab_client.get(state, "/status"))
  monkeypatch.setattr(colab_client.subprocess, "run", fake_run)
  assert colab_client.main(["run", "--tasks", "a,b", "--env", str(env), "--max-total-sec", "1800"]) == 0
  command = " ".join(seen["command"])
  assert "--context-window 65536" in command and "--tasks a,b" in command and command.endswith("--max-total-sec 1800")
  assert "openai-compatible/gemma4:test" in command
  assert "cloudkey" not in seen["file"] and "GEMINI_API_KEY" not in seen["env"]
  assert f"JUDGE_API_KEY={server.key}" in seen["file"] and "JUDGE_MODEL=gemma4:test" in seen["file"]


def test_client_explains_a_dead_or_restarted_server(server):
  with pytest.raises(SystemExit, match="key is wrong"):
    colab_client.get({"url": server.base, "key": "old"}, "/status")
  with pytest.raises(SystemExit, match="does not answer"):
    colab_client.get({"url": f"http://127.0.0.1:{free_port()}", "key": "x"}, "/status")
  colab_client.show(colab_client.get({"url": server.base, "key": server.key}, "/status"))


def test_shell_settings_win_over_the_env_file(tmp_path, monkeypatch):
  from tools import ablate

  (tmp_path / ".env").write_text("JUDGE_MODEL=file\nHF_TOKEN=file\n")
  monkeypatch.setenv("JUDGE_MODEL", "shell")
  monkeypatch.delenv("HF_TOKEN", raising=False)
  env = ablate.run_env(tmp_path / ".env")
  assert env["JUDGE_MODEL"] == "shell" and env["HF_TOKEN"] == "file"


def test_a_port_clash_fails_before_the_download(tmp_path, monkeypatch):
  with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    s.listen()
    srv = Server(Settings(log_dir=str(tmp_path), gateway_port=s.getsockname()[1]))
    monkeypatch.setattr(srv, "_run_ollama", lambda size: pytest.fail("started Ollama first"))
    with pytest.raises(colab_server.Failure, match="is taken"):
      srv.start()


def test_model_server_memory_is_bounded(tmp_path, monkeypatch):
  """First Colab run: prompt caches filled the VM's 12.7 GB of RAM and the kernel killed the model."""
  srv, seen = Server(Settings(log_dir=str(tmp_path))), {}
  monkeypatch.setattr(colab_server.time, "sleep", lambda s: None)
  monkeypatch.setattr(colab_server.subprocess, "run", lambda *a, **k: None)
  monkeypatch.setattr(colab_server.subprocess, "Popen", lambda cmd, env=None, **k: seen.update(env))
  monkeypatch.setattr(srv, "_ollama_ok", lambda: True)
  srv._run_ollama(65536)
  used = int(seen["LLAMA_ARG_CACHE_RAM"]) + 170 * int(seen["LLAMA_ARG_CTX_CHECKPOINTS"])
  assert used < 4096 and seen["OLLAMA_CONTEXT_LENGTH"] == "65536"


def test_the_forward_clears_a_dead_client_with_a_command(monkeypatch):
  """`colab ssh --proxy-mode --colab-internal-mode cmd` ignores --force; only the form with a command clears old sessions."""
  from tools import colab_session

  seen = []
  monkeypatch.setattr(colab_session, "key", lambda: "k")
  monkeypatch.setattr(colab_session.subprocess, "run", lambda c, **kw: seen.append((c, kw)))
  colab_session.clear_dead_client()
  command, kw = seen[0]
  assert command[1:4] == ["ssh", "-s", colab_session.NAME] and command[-3:] == ["--force", "--", "true"]
  assert kw["timeout"] and "--force" not in " ".join(colab_session.forward_command())
