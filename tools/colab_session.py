"""One-command Colab GPU session with Google's `colab` CLI, without a public address.

    python tools/colab_session.py build --tasks T   # Mac only: harness and task images, so the GPU does not wait for them
    python tools/colab_session.py up                # allocate a GPU, load and test the model, connect to it
    python tools/colab_session.py eval --tasks T    # the evaluation; saves the server logs and releases the GPU
    python tools/colab_session.py down              # release the GPU by hand (after `colab_client.py run`)

The model server (`tools/colab_server.py`) stays on the VM's loopback. A supervised SSH forward over the CLI's own
bridge brings it to `http://localhost:18080`, which the evaluator accepts as a model server on this machine.
`up` releases the GPU again if anything fails before the server is ready. Logs are in `runs/local/colab/`.

Needs `uv tool install google-colab-cli` and a login (`colab sessions` starts it).
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools import ablate, colab_client  # noqa: E402
from tools.colab_server import Settings, http_json  # noqa: E402

NAME = "stamp"
PORT = 18080
MODEL, CONTEXT = "gemma4:12b-it-qat", 131072  # fits a T4 whole (64k -> 128k costs 0.5 GB); the image built by `build` is for exactly these
LOGS = ROOT / "runs" / "local" / "colab"
KEY = pathlib.Path.home() / ".config" / "colab-cli" / "stamp_ed25519"  # used for nothing else
PIDS = LOGS / "pids.json"
CLI_LOG = pathlib.Path.home() / ".config" / "colab-cli" / "colab.log"
T4_PER_HOUR = 1.32  # compute units; the free quota counts thousandths of a unit (checked against a 75 min session)
RUN_MINUTES = 90  # `up`, one hour, the 10 min extension, grading and the logs

BOOT = """
import os, sys
sys.path.insert(0, "/content")
import stamp_server
srv = stamp_server.Server(stamp_server.Settings(
    model=os.environ["STAMP_MODEL"], min_context=int(os.environ["STAMP_CTX"]), max_context=int(os.environ["STAMP_CTX"]),
    tunnel="none", api_key=os.environ["STAMP_KEY"], first_request_minutes=20, idle_minutes=12))
srv.preflight()
srv.install()
srv.start()
srv.tunnel_kind = "colab ssh"
print("STAMP_SERVER_READY", flush=True)
"""


def colab(*args: str, **kw) -> subprocess.CompletedProcess:
  return subprocess.run(["colab", *args], text=True, **kw)


def alive() -> bool | None:
  """Whether our session exists; None when Colab cannot be asked."""
  r = colab("sessions", capture_output=True)
  return None if r.returncode else f"[{NAME}]" in r.stdout


def free_minutes() -> tuple[float, str] | None:
  """T4 minutes left in the free quota plus any paid units, and the time of the next refill; None when Colab does not say.

  `colab usage` does not print it, but the reply it logs has it.
  """
  colab("usage", capture_output=True)
  try:
    with open(CLI_LOG, "rb") as fh:
      fh.seek(max(0, CLI_LOG.stat().st_size - 200_000))
      text = fh.read().decode("utf-8", "replace")
  except OSError:
    return None
  found = re.findall(r'"remainingTokens":"(\d+)","nextRefillTimestampSec":(\d+)', text)
  if not found:
    return None
  paid = float((re.findall(r'"currentBalance":([\d.]+)', text) or ["0"])[-1])
  return (int(found[-1][0]) / 1000 + paid) / T4_PER_HOUR * 60, time.strftime("%Y-%m-%d %H:%M", time.localtime(int(found[-1][1])))


def key() -> pathlib.Path:
  if not KEY.is_file():
    KEY.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "stamp-colab", "-f", str(KEY)], check=True)
  return KEY


def forward_command() -> list[str]:
  # mode "cmd" only attaches to an existing session; plain proxy mode would create (and bill) a new one
  proxy = f"{shutil.which('colab')} ssh --proxy-mode --colab-internal-mode cmd -s {NAME} -i {key()}"
  return ["ssh", "-N", "-T", "-L", f"127.0.0.1:{PORT}:127.0.0.1:{Settings().gateway_port}", "-o", f"ProxyCommand={proxy}",
          "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4",
          "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
          "-o", "ControlMaster=no", "-o", "ControlPath=none", "-o", "IdentitiesOnly=yes", "-i", str(key()), "root@colab-runtime"]


def clear_dead_client() -> None:
  """After a network drop Colab still counts our dead SSH client and refuses a new one (HTTP 429) for about 2 minutes.

  `--force` does nothing in the proxy mode `forward_command` uses, but it works with a command.
  """
  try:
    subprocess.run([shutil.which("colab") or "colab", "ssh", "-s", NAME, "-i", str(key()), "--force", "--", "true"],
                   stdin=subprocess.DEVNULL, timeout=60)
  except subprocess.TimeoutExpired:
    print("clearing the dead connection timed out; retrying the forward anyway", flush=True)


def forward() -> int:
  """Keeps the SSH forward up for as long as the session exists."""
  gone = 0
  while True:
    print(time.strftime("%H:%M:%S"), "connecting", flush=True)
    code = subprocess.run(forward_command()).returncode
    print(time.strftime("%H:%M:%S"), f"disconnected ({code})", flush=True)
    gone = gone + 1 if alive() is False else 0
    if gone >= 2:
      print("the Colab session is gone; stopping", flush=True)
      return 0
    if not gone:
      clear_dead_client()
    time.sleep(3)


def spawn(name: str, command: list[str], env: dict | None = None) -> int:
  LOGS.mkdir(parents=True, exist_ok=True)
  with open(LOGS / f"{name}.log", "ab") as out:
    pid = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True, cwd=ROOT,
                           env={**os.environ, "PYTHONUNBUFFERED": "1", **(env or {})}).pid
  pids = json.loads(PIDS.read_text()) if PIDS.is_file() else {}
  PIDS.write_text(json.dumps({**pids, name: pid}))
  return pid


def stop_helpers() -> None:
  for pid in (json.loads(PIDS.read_text()) if PIDS.is_file() else {}).values():
    try:
      os.killpg(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
      pass
  PIDS.unlink(missing_ok=True)


def save_logs(folder: pathlib.Path) -> None:
  """Copies the full server logs off the VM; a failure is reported and never stops the release."""
  folder.mkdir(parents=True, exist_ok=True)
  for name in ("requests.jsonl", "events.log", "ollama.log"):
    try:
      if colab("download", "-s", NAME, f"/content/stamp_logs/{name}", str(folder / name), timeout=120).returncode:
        print(f"could not save {name}", flush=True)
    except (subprocess.TimeoutExpired, OSError) as exc:
      print(f"could not save {name}: {type(exc).__name__}", flush=True)
  print(f"server logs: {folder}", flush=True)


def end_group(proc: subprocess.Popen) -> None:
  """Interrupts the evaluation and everything it started; the evaluator removes its containers on an interrupt."""
  for sig, wait in ((signal.SIGINT, 90), (signal.SIGTERM, 20), (signal.SIGKILL, 10)):
    try:
      os.killpg(proc.pid, sig)
      proc.wait(wait)
      return
    except ProcessLookupError:
      return
    except subprocess.TimeoutExpired:
      continue


def evaluate(argv: list[str], stop_after: float | None = None, save=None, release=None, tries: int = 10) -> int:
  """`colab_client.py run`, then the logs, then the release, which happens however the first two end.

  `stop_after` minutes ends the run early, for a look at the first phases on a short quota (no score).
  """
  code = 1
  signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so that a killed run also reaches the release
  try:
    proc = subprocess.Popen([sys.executable, str(ROOT / "tools" / "colab_client.py"), "run", *argv], cwd=ROOT, start_new_session=True)
    try:
      code = proc.wait(stop_after * 60 if stop_after else None)
    except subprocess.TimeoutExpired:
      print(f"stopped after {stop_after:g} minutes as asked", flush=True)
    finally:
      if proc.poll() is None:
        end_group(proc)
    print(f"eval rc {code}", flush=True)
    (save or (lambda: save_logs(LOGS / time.strftime("server-%Y%m%d-%H%M%S"))))()
  finally:
    for n in range(1, tries + 1):  # a dropped network must not leave the GPU allocated
      if (release or down)() == 0:
        break
      print(f"release attempt {n} failed; trying again", flush=True)
      time.sleep(30)
  return code


def down() -> int:
  code = colab("stop", "-s", NAME).returncode if alive() is not False else 0
  if code and alive() is False:
    code = 0
  stop_helpers()
  colab_client.STATE.unlink(missing_ok=True)
  print("released" if code == 0 else "`colab stop` failed; check `colab sessions`")
  return code


def freeze(commit: str) -> None:
  """Clones this repo at `commit`, so that later edits here neither change nor rebuild what is evaluated."""
  entry = colab_client.ENTRY
  shutil.rmtree(entry, ignore_errors=True)
  subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(ROOT), str(entry)], check=True)
  subprocess.run(["git", "checkout", "-q", "--detach", commit], cwd=entry, check=True)


def build(tasks: list[str], config: str, commit: str) -> int:
  freeze(commit)
  colab_client.entry()  # refuses uncommitted harness changes
  code = ablate.main(["--entry", str(colab_client.ENTRY), "--config", config, "--tasks", ",".join(tasks), "--model", f"openai-compatible/{MODEL}",
                      "--model-base-url", f"http://localhost:{PORT}/v1", "--context-window", str(CONTEXT), "--build-only"])
  for task in tasks:
    for folder in colab_client.TASKS_CACHE.glob(f"*/tasks/{task}/environment"):
      if (folder / "Dockerfile").is_file():  # fills Docker's layer cache; the evaluator builds its own tag from it
        print(f"task image: {task}", flush=True)
        code = code or subprocess.run(["docker", "build", "-q", "--platform", "linux/amd64", str(folder)]).returncode
  return code


def up(gpu: str, minutes: float = RUN_MINUTES) -> int:
  if alive():
    raise SystemExit(f"A session named {NAME!r} is already running. Use it, or run `down` first.")
  quota = free_minutes()
  if quota:
    print(f"quota: about {quota[0]:.0f} minutes of T4, next free refill {quota[1]}", flush=True)
    if quota[0] < minutes:
      raise SystemExit(f"Not enough for {minutes:.0f} minutes, so Colab would cut the run off. Wait for the refill, or pass "
                       "--minutes for a shorter session.")
  stop_helpers()
  LOGS.mkdir(parents=True, exist_ok=True)
  session_key = secrets.token_hex(24)
  print(f"allocating a {gpu}", flush=True)
  if colab("new", "-s", NAME, "--gpu", gpu).returncode:
    raise SystemExit("Colab gave no GPU (see above). `colab sessions` shows what is already running.")
  try:
    if colab("upload", "-s", NAME, str(ROOT / "tools" / "colab_server.py"), "/content/stamp_server.py").returncode:
      raise RuntimeError("upload failed")
    boot = LOGS / "boot.py"
    boot.write_text(BOOT)
    ready = False
    command = ["colab", "exec", "-s", NAME, "--timeout", "0", "--env", f"STAMP_KEY={session_key}", "--env", f"STAMP_MODEL={MODEL}",
               "--env", f"STAMP_CTX={CONTEXT}", "-f", str(boot)]
    with open(LOGS / "boot.log", "w") as log, subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as p:
      for line in p.stdout:
        line = re.sub(r"\x1b\[[0-9;]*m", "", line).replace(session_key, "***")
        print(line, end="", flush=True)
        log.write(line)
        ready = ready or line.startswith("STAMP_SERVER_READY")
    if p.returncode or not ready:
      raise RuntimeError(f"the server did not start; see {LOGS / 'boot.log'}")
    spawn("forward", [sys.executable, str(pathlib.Path(__file__).resolve()), "forward"])
    url = f"http://localhost:{PORT}"
    for _ in range(40):
      try:
        if http_json(f"{url}/health", timeout=5)[1].get("ok"):
          break
      except OSError:
        pass
      time.sleep(3)
    else:
      raise RuntimeError(f"no connection to the VM; see {LOGS / 'forward.log'}")
    if colab_client.main(["connect", url, session_key]):
      raise RuntimeError("the connection test failed")
    monitor = LOGS / "monitor.py"
    monitor.write_text("srv.monitor()\n")
    spawn("monitor", ["colab", "exec", "-s", NAME, "--timeout", "0", "-f", str(monitor)])
  except (Exception, KeyboardInterrupt, SystemExit) as exc:
    print(f"\nFAILED: {exc}\nReleasing the GPU.", flush=True)
    down()
    return 1
  print("READY. Next: python tools/colab_client.py run --tasks <task>")
  return 0


def main(argv: list[str] | None = None) -> int:
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest="what", required=True)
  p = sub.add_parser("build")
  p.add_argument("--tasks", default=colab_client.DEFAULT_TASKS)
  p.add_argument("--config", default="full")
  p.add_argument("--commit", default="HEAD", help="harness commit to evaluate")
  p = sub.add_parser("up")
  p.add_argument("--gpu", default="T4")
  p.add_argument("--minutes", type=float, default=RUN_MINUTES, help="refuse when the free quota is shorter than this")
  sub.add_parser("forward")
  sub.add_parser("down")
  p = sub.add_parser("eval", help="further options as for `colab_client.py run`")
  p.add_argument("--stop-after", type=float, metavar="MIN", help="end the run early (no score)")
  a, extra = ap.parse_known_args(argv)
  if extra and a.what != "eval":
    ap.error(f"unknown arguments: {' '.join(extra)}")
  if not shutil.which("colab"):
    raise SystemExit("The Colab CLI is missing: uv tool install google-colab-cli")
  if a.what == "eval":
    return evaluate(extra, a.stop_after)
  if a.what == "build":
    return build([t.strip() for t in a.tasks.split(",") if t.strip()], a.config, a.commit)
  return {"up": lambda: up(a.gpu, a.minutes), "forward": forward, "down": down}[a.what]()


if __name__ == "__main__":
  raise SystemExit(main())
