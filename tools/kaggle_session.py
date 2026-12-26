"""One evaluation session on a Kaggle GPU, over Kaggle's documented Jupyter connection (no SSH, no public tunnel).

Needs the Kaggle CLI (`kaggle auth login`, once) and your own, single Kaggle account; a GPU needs a phone-verified one.

    python tools/colab_session.py build --tasks T       # Mac only, before the session is started
    python tools/kaggle_session.py up                   # GPU session, model server, tests, connection
    python tools/kaggle_session.py eval --tasks T       # the evaluation; saves the logs and ends the session
    python tools/kaggle_session.py down                 # ends the session by hand

`up` starts an interactive session of the private notebook `stamp-eval` with the CLI's own library; its reply holds the
session's Jupyter address. The model, context and port are those of `colab_session.py`, so the images it builds fit.

By hand instead: in a private notebook with "GPU T4 x2" and internet on, start the session, copy Run > Kaggle Jupyter
Server > "VS Code Compatible URL" (it holds a token) into a file and pass `up --url-file FILE`. Such a session is not
ours to end: `down` stops the server, but only "Stop session" or Kaggle's idle limit ends the use of the quota.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import pathlib
import re
import secrets
import subprocess
import sys
import tempfile
import time
import zlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools import colab_client, colab_session, jupyter_link  # noqa: E402
from tools.colab_server import Settings, http_json  # noqa: E402

LOGS = ROOT / "runs" / "local" / "kaggle"
URL = LOGS / "url"  # git-ignored, readable only by you
SESSION = LOGS / "session.json"  # id of a session that `up` started, so that `down` can end it
NOTEBOOK, ACCELERATOR = "stamp-eval", "NvidiaTeslaT4"  # Kaggle's name for "GPU T4 x2"
SERVER = ROOT / "tools" / "colab_server.py"
HOME = "/tmp/stamp_server"  # on the VM
STATE2 = LOGS / "state2.json"  # the Mac side of the server on the second GPU (`up --gpus 2`)
START_MINUTES = 20
SESSION_MINUTES = 15  # Kaggle may queue a GPU session

BOOT = """
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stamp_server
srv = stamp_server.Server(stamp_server.Settings(
    model=os.environ["STAMP_MODEL"], min_context=int(os.environ["STAMP_CTX"]), max_context=int(os.environ["STAMP_CTX"]),
    tunnel="none", api_key=os.environ["STAMP_KEY"],
    gateway_port=int(os.environ.get("STAMP_GATEWAY", "18434")), ollama_port=int(os.environ.get("STAMP_OLLAMA", "11434")), first_request_minutes=20, idle_minutes=12,
    log_dir=os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")))
srv.preflight()
srv.install()
srv.start()
srv.tunnel_kind = "kaggle jupyter"
print("STAMP_SERVER_READY", flush=True)
srv.monitor()
"""

# argument: {file name: compressed text}, environment. The server is a process of its own, so no kernel is kept busy.
LAUNCH = """
import base64, os, subprocess, sys, zlib
os.makedirs({home!r}, exist_ok=True)
for name, text in {files!r}.items():
    with open(os.path.join({home!r}, name), "wb") as fh: fh.write(zlib.decompress(base64.b64decode(text)))
subprocess.run(["pkill", "-f", {home!r} + "/boot.py"])
with open({home!r} + "/boot.log", "wb") as out:
    p = subprocess.Popen([sys.executable, "-u", {home!r} + "/boot.py"], stdout=out, stderr=out, stdin=subprocess.DEVNULL,
                         start_new_session=True, env={{**os.environ, "CUDA_VISIBLE_DEVICES": "0", **{env!r}}})
print(p.pid)
"""

ONLINE = """
import subprocess
print("ONLINE" if subprocess.run(["curl", "-sSfL", "-m", "20", "--retry", "2", "-o", "/dev/null", "https://ollama.com/install.sh"],
                                 capture_output=True).returncode == 0 else "OFFLINE")
"""

STOP = """
import subprocess
for what in ({home!r}, "ollama"): subprocess.run(["pkill", "-f", what])
print("stopped")
"""


class Kaggle:
  """The calls of the Kaggle CLI's library that this needs, under the CLI's own login."""

  def __init__(self):
    try:
      from kaggle.api.kaggle_api_extended import KaggleApi  # here, because the import itself asks for the login
    except ImportError:
      raise SystemExit("The Kaggle CLI is missing: uv pip install 'kaggle>=2.2.6', then `kaggle auth login`") from None
    self.api = KaggleApi()
    self.api.authenticate()

  def _call(self, work):
    import requests
    try:
      with self.api.build_kaggle_client() as client:
        return work(client)
    except requests.HTTPError as exc:  # its own text may hold an address
      try:
        why = exc.response.json()["error"]["message"]
      except (ValueError, KeyError, TypeError, AttributeError):
        why = ""
      raise RuntimeError(f"Kaggle answered {getattr(exc.response, 'status_code', '?')}: {why}") from None
    except requests.RequestException as exc:
      raise RuntimeError(f"no answer from Kaggle ({type(exc).__name__})") from None

  def gpu_hours(self) -> float:
    q = self._call(lambda c: c.kernels.kernels_api_client.get_accelerator_quota_statistics()).gpu_quota
    return (q.total_time_allowed - q.time_used).total_seconds() / 3600

  def create(self, accelerator: str) -> tuple[int, str]:
    """Starts a session of the private notebook; returns its id and the operation to wait for."""
    from kagglesdk.kernels.types.kernels_api_service import ApiCreateKernelSessionRequest
    slug = f"{self.api.get_config_value('username')}/{NOTEBOOK}"
    with tempfile.TemporaryDirectory() as tmp:
      folder = pathlib.Path(tmp)
      (folder / "code.ipynb").write_text(json.dumps({"cells": [], "nbformat": 4, "nbformat_minor": 5, "metadata": {
          "kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"}}}), encoding="utf-8")
      (folder / "kernel-metadata.json").write_text(json.dumps({
          "id": slug, "title": NOTEBOOK, "code_file": "code.ipynb", "language": "python", "kernel_type": "notebook",
          "is_private": True, "enable_gpu": bool(accelerator), "enable_internet": True}), encoding="utf-8")
      r = subprocess.run([str(pathlib.Path(sys.executable).parent / "kaggle"), "kernels", "push", "-p", tmp, "--no-run"],
                         capture_output=True, text=True)
      if r.returncode:
        raise RuntimeError(f"could not save the notebook: {(r.stdout + r.stderr).strip()[-300:]}")
    q = ApiCreateKernelSessionRequest()
    q.slug, q.language, q.kernel_type, q.enable_internet = slug, "python", "notebook", True
    if accelerator:
      q.machine_shape = accelerator
    op = self._call(lambda c: c.kernels.kernels_api_client.create_kernel_session(q))
    return int(op.metadata["kernelSessionId"]), op.name

  def address(self, operation: str) -> str:
    """The session's Jupyter address, once the machine is ready."""
    until = time.monotonic() + SESSION_MINUTES * 60
    while time.monotonic() < until:
      op = self._call(lambda c: c.common.operations_client.get_operation(name=operation))
      if op.done:
        if op.error and op.error.message:
          raise RuntimeError(f"Kaggle did not start the session: {op.error.message[:300]}")
        return op.response["jupyterUrl"]
      time.sleep(5)
    raise RuntimeError(f"Kaggle did not start the session within {SESSION_MINUTES} minutes")

  def cancel(self, session: int) -> None:
    from kagglesdk.kernels.types.kernels_api_service import ApiCancelKernelSessionRequest
    q = ApiCancelKernelSessionRequest()
    q.kernel_session_id = session
    error = self._call(lambda c: c.kernels.kernels_api_client.cancel_kernel_session(q)).error_message
    if error:
      raise RuntimeError(f"Kaggle did not end the session: {error[:300]}")


def private(path: pathlib.Path, text: str) -> None:
  path.touch(0o600)
  path.chmod(0o600)
  path.write_text(text, encoding="utf-8")


def packed(text: str) -> str:
  return base64.b64encode(zlib.compress(text.encode())).decode()


async def with_kernel(url: str, work):
  """Runs `work(jupyter)` on a kernel of its own and removes that kernel afterwards."""
  j = jupyter_link.Jupyter(url)
  await j.start()
  listening = asyncio.create_task(j.listen())
  try:
    return await work(j)
  finally:
    await j.ws.close()
    await listening
    try:
      await asyncio.to_thread(j.rest, "DELETE", f"/api/kernels/{j.kernel}")
    except jupyter_link.LinkError:
      pass


async def boot(j: jupyter_link.Jupyter, key: str, gpu: int = 0, gpus: int = 1) -> None:
  """Starts the model server and shows its log until it is ready."""
  if "ONLINE" not in await j.run(ONLINE, 90):
    raise RuntimeError("the session has no internet, which the model server needs. Kaggle gives internet (and a GPU) only to "
                       "phone-verified accounts: kaggle.com > Settings > Phone verification")
  env = {"STAMP_KEY": key, "STAMP_MODEL": colab_session.MODEL, "STAMP_CTX": str(colab_session.CONTEXT)}
  home, log_name = HOME, "boot.log"
  if gpus > 1:
    env["STAMP_KEEP_OTHERS"] = "1"  # a restart must not kill the other server's model
  if gpu:
    home, log_name = f"{HOME}{gpu + 1}", f"boot{gpu + 1}.log"
    env.update(CUDA_VISIBLE_DEVICES=str(gpu), STAMP_GATEWAY=str(Settings().gateway_port + gpu), STAMP_OLLAMA=str(Settings().ollama_port + gpu))
  files = {"stamp_server.py": packed(SERVER.read_text(encoding="utf-8")), "boot.py": packed(BOOT)}
  pid = int((await j.run(LAUNCH.format(home=home, files=files, env=env))).split()[-1])
  shown, until = 0, time.monotonic() + START_MINUTES * 60
  with open(LOGS / log_name, "w", encoding="utf-8") as log:
    while time.monotonic() < until:
      # a finished child stays a zombie until it is waited for
      out = await j.run(f"import os\ntry: os.waitpid({pid}, os.WNOHANG); os.kill({pid}, 0); print('UP')\n"
                        f"except OSError: print('GONE')\nprint(open({home + '/boot.log'!r}, errors='replace').read()[-200000:])")
      state, _, text = out.partition("\n")
      lines = re.sub(r"\x1b\[[0-9;]*m", "", text).replace(key, "***").splitlines()
      for line in lines[shown:]:
        print(line, flush=True)
        log.write(line + "\n")
      shown = len(lines)
      if "STAMP_SERVER_READY" in text:
        return
      if state == "GONE":
        raise RuntimeError(f"the server did not start; see {LOGS / 'boot.log'}")
      await asyncio.sleep(5)
  raise RuntimeError(f"the server was not ready after {START_MINUTES} minutes")


def connect(key: str, gpu: int = 0) -> None:
  """Forwards the server of one GPU to its own local port and tests it."""
  port = colab_session.PORT + gpu
  colab_session.spawn(f"link{gpu + 1}" if gpu else "link",
                      [sys.executable, str(ROOT / "tools" / "jupyter_link.py"), str(URL), str(port),
                       str(Settings().gateway_port + gpu)])
  address = f"http://localhost:{port}"
  for _ in range(20):
    try:
      if http_json(f"{address}/health", timeout=5)[1].get("ok"):
        break
    except OSError:
      pass
    time.sleep(3)
  else:
    raise RuntimeError(f"no connection to the server; see {colab_session.LOGS / 'link.log'}")
  state = colab_client.STATE
  colab_client.STATE = STATE2 if gpu else state
  try:
    if colab_client.main(["connect", address, key]):
      raise RuntimeError("the connection test failed")
  finally:
    colab_client.STATE = state


def up(url_file: pathlib.Path | None, accelerator: str = ACCELERATOR, gpus: int = 1) -> int:
  LOGS.mkdir(parents=True, exist_ok=True)
  if SESSION.is_file():
    raise SystemExit("A session started earlier may still be running. Use it, or run `down` first.")
  kaggle = None
  if url_file is not None:
    private(URL, url_file.read_text(encoding="utf-8").strip())
  else:
    kaggle = Kaggle()
    hours = kaggle.gpu_hours()
    print(f"quota: {hours:.1f} GPU hours left this week", flush=True)
    if hours * 60 < colab_session.RUN_MINUTES:
      raise SystemExit(f"Only {hours:.1f} GPU hours are left, so Kaggle would cut the run off. Wait for the weekly refill.")
  colab_session.stop_helpers()  # the two session kinds share the local port
  key = secrets.token_hex(24)
  try:
    if kaggle is not None:
      print(f"starting a Kaggle session ({accelerator})", flush=True)
      session, operation = kaggle.create(accelerator)
      private(SESSION, str(session))  # before anything else can fail
      private(URL, kaggle.address(operation))
    for gpu in range(gpus):  # one after the other: the first also installs and downloads
      asyncio.run(with_kernel(URL.read_text(encoding="utf-8"), lambda j, gpu=gpu: boot(j, key, gpu, gpus)))
      connect(key, gpu)
  except (Exception, KeyboardInterrupt, SystemExit) as exc:
    print(f"\nFAILED: {exc}\nStopping the server.", flush=True)
    down()
    return 1
  print("READY. Next: python tools/kaggle_session.py eval --tasks <task>")
  return 0


def down() -> int:
  code = 0
  if URL.is_file():
    try:
      print(asyncio.run(with_kernel(URL.read_text(encoding="utf-8"), lambda j: j.run(STOP.format(home=HOME)))))
    except jupyter_link.LinkError as exc:
      print(f"could not reach the session ({exc}); it may have ended already")
      code = 1
  colab_session.stop_helpers()
  colab_client.STATE.unlink(missing_ok=True)
  STATE2.unlink(missing_ok=True)
  if SESSION.is_file():
    try:
      Kaggle().cancel(int(SESSION.read_text(encoding="utf-8")))
      SESSION.unlink()
      URL.unlink(missing_ok=True)
      print("the Kaggle session is ended", flush=True)
      return 0
    except RuntimeError as exc:
      print(exc, flush=True)
      code = 1
  print('Now press "Stop session" in Kaggle: until then, or until its idle limit, the session uses your GPU quota.', flush=True)
  return code


def save_logs(folder: pathlib.Path) -> None:
  folder.mkdir(parents=True, exist_ok=True)

  async def fetch(j: jupyter_link.Jupyter) -> None:
    for home, prefix in ((HOME, ""), (HOME + "2", "gpu2-")):
      for name in ("requests.jsonl", "events.log", "ollama.log"):
        try:
          text = await j.run(f"import base64, zlib\nprint(base64.b64encode(zlib.compress(open({home + '/logs/' + name!r}, 'rb').read())).decode())")
        except jupyter_link.LinkError:
          if not prefix:
            raise
          return  # there was no second server
        (folder / (prefix + name)).write_bytes(zlib.decompress(base64.b64decode(text)))

  try:
    asyncio.run(with_kernel(URL.read_text(encoding="utf-8"), fetch))
    print(f"server logs: {folder}", flush=True)
  except (jupyter_link.LinkError, OSError, ValueError, zlib.error) as exc:
    print(f"could not save the server logs: {type(exc).__name__}: {exc}", flush=True)


def main(argv: list[str] | None = None) -> int:
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest="what", required=True)
  p = sub.add_parser("up")
  p.add_argument("--gpus", type=int, choices=(1, 2), default=1, help="a model server per GPU of the session")
  p.add_argument("--url-file", type=pathlib.Path, help='use a session you started in the browser: file with its "VS Code Compatible URL"')
  p = sub.add_parser("eval", help="further options as for `colab_client.py run`")
  p.add_argument("--stop-after", type=float, metavar="MIN", help="end the run early (no score)")
  sub.add_parser("down")
  a, extra = ap.parse_known_args(argv)
  if extra and a.what != "eval":
    ap.error(f"unknown arguments: {' '.join(extra)}")
  if a.what == "eval":
    return colab_session.evaluate(extra, a.stop_after, save=lambda: save_logs(LOGS / time.strftime("server-%Y%m%d-%H%M%S")),
                                  release=down, tries=2)
  return up(a.url_file, gpus=a.gpus) if a.what == "up" else down()


if __name__ == "__main__":
  raise SystemExit(main())
