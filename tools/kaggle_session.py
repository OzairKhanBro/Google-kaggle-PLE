"""One evaluation session on a Kaggle GPU, over Kaggle's documented Jupyter connection (no SSH, no public tunnel).

In the browser, once per session (your own, single Kaggle account; a GPU needs a phone-verified one):
    a private notebook > Settings: accelerator "GPU T4 x2", internet on > start the session
    > Run > Kaggle Jupyter Server > copy the "VS Code Compatible URL" (it holds a token: keep it private)

    python tools/colab_session.py build --tasks T       # Mac only, before the session is started
    python tools/kaggle_session.py up --url-file FILE   # model server, tests, connection
    python tools/kaggle_session.py eval --tasks T       # the evaluation; saves the logs and stops the server
    python tools/kaggle_session.py down                 # stops the server by hand

The model, context and port are those of `colab_session.py`, so the images it builds fit. `down` frees the GPU's
memory, but only "Stop session" in the browser, or Kaggle's idle limit, ends the session and its use of the quota.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import pathlib
import re
import secrets
import sys
import time
import zlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools import colab_client, colab_session, jupyter_link  # noqa: E402
from tools.colab_server import Settings, http_json  # noqa: E402

LOGS = ROOT / "runs" / "local" / "kaggle"
URL = LOGS / "url"  # git-ignored, readable only by you
SERVER = ROOT / "tools" / "colab_server.py"
HOME = "/tmp/stamp_server"  # on the VM
START_MINUTES = 20

BOOT = """
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stamp_server
srv = stamp_server.Server(stamp_server.Settings(
    model=os.environ["STAMP_MODEL"], min_context=int(os.environ["STAMP_CTX"]), max_context=int(os.environ["STAMP_CTX"]),
    tunnel="none", api_key=os.environ["STAMP_KEY"], first_request_minutes=20, idle_minutes=12,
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

STOP = """
import subprocess
for what in ({home!r} + "/boot.py", "ollama"): subprocess.run(["pkill", "-f", what])
print("stopped")
"""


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


async def boot(j: jupyter_link.Jupyter, key: str) -> None:
  """Starts the model server and shows its log until it is ready."""
  env = {"STAMP_KEY": key, "STAMP_MODEL": colab_session.MODEL, "STAMP_CTX": str(colab_session.CONTEXT)}
  files = {"stamp_server.py": packed(SERVER.read_text(encoding="utf-8")), "boot.py": packed(BOOT)}
  pid = int((await j.run(LAUNCH.format(home=HOME, files=files, env=env))).split()[-1])
  shown, until = 0, time.monotonic() + START_MINUTES * 60
  with open(LOGS / "boot.log", "w", encoding="utf-8") as log:
    while time.monotonic() < until:
      # a finished child stays a zombie until it is waited for
      out = await j.run(f"import os\ntry: os.waitpid({pid}, os.WNOHANG); os.kill({pid}, 0); print('UP')\n"
                        f"except OSError: print('GONE')\nprint(open({HOME + '/boot.log'!r}, errors='replace').read()[-200000:])")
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


def up(url_file: pathlib.Path | None) -> int:
  LOGS.mkdir(parents=True, exist_ok=True)
  if url_file is not None:
    URL.touch(0o600)
    URL.chmod(0o600)
    URL.write_text(url_file.read_text(encoding="utf-8").strip(), encoding="utf-8")
  if not URL.is_file():
    raise SystemExit("No session address yet. See the top of this file for how to get it, then pass --url-file.")
  colab_session.stop_helpers()  # the two session kinds share the local port
  key = secrets.token_hex(24)
  try:
    asyncio.run(with_kernel(URL.read_text(encoding="utf-8"), lambda j: boot(j, key)))
    colab_session.spawn("link", [sys.executable, str(ROOT / "tools" / "jupyter_link.py"), str(URL), str(colab_session.PORT),
                                 str(Settings().gateway_port)])
    address = f"http://localhost:{colab_session.PORT}"
    for _ in range(20):
      try:
        if http_json(f"{address}/health", timeout=5)[1].get("ok"):
          break
      except OSError:
        pass
      time.sleep(3)
    else:
      raise RuntimeError(f"no connection to the server; see {colab_session.LOGS / 'link.log'}")
    if colab_client.main(["connect", address, key]):
      raise RuntimeError("the connection test failed")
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
  print('Now press "Stop session" in Kaggle: until then, or until its idle limit, the session uses your GPU quota.', flush=True)
  return code


def save_logs(folder: pathlib.Path) -> None:
  folder.mkdir(parents=True, exist_ok=True)

  async def fetch(j: jupyter_link.Jupyter) -> None:
    for name in ("requests.jsonl", "events.log", "ollama.log"):
      text = await j.run(f"import base64, zlib\nprint(base64.b64encode(zlib.compress(open({HOME + '/logs/' + name!r}, 'rb').read())).decode())")
      (folder / name).write_bytes(zlib.decompress(base64.b64decode(text)))

  try:
    asyncio.run(with_kernel(URL.read_text(encoding="utf-8"), fetch))
    print(f"server logs: {folder}", flush=True)
  except (jupyter_link.LinkError, OSError, ValueError, zlib.error) as exc:
    print(f"could not save the server logs: {type(exc).__name__}: {exc}", flush=True)


def main(argv: list[str] | None = None) -> int:
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest="what", required=True)
  p = sub.add_parser("up")
  p.add_argument("--url-file", type=pathlib.Path, help='file with the "VS Code Compatible URL"; kept for the later commands')
  p = sub.add_parser("eval", help="further options as for `colab_client.py run`")
  p.add_argument("--stop-after", type=float, metavar="MIN", help="end the run early (no score)")
  sub.add_parser("down")
  a, extra = ap.parse_known_args(argv)
  if extra and a.what != "eval":
    ap.error(f"unknown arguments: {' '.join(extra)}")
  if a.what == "eval":
    return colab_session.evaluate(extra, a.stop_after, save=lambda: save_logs(LOGS / time.strftime("server-%Y%m%d-%H%M%S")),
                                  release=down, tries=2)
  return up(a.url_file) if a.what == "up" else down()


if __name__ == "__main__":
  raise SystemExit(main())
