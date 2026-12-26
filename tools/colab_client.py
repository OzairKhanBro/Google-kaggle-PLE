"""Mac side of a Colab evaluation: check everything before GPU time is used, run, and look in.

    python tools/colab_client.py prep --tasks roof-deck-design    # before opening Colab: needs no GPU
    python tools/colab_client.py connect URL KEY                  # printed by the notebook; tests the server
    python tools/colab_client.py run --tasks roof-deck-design     # checks again, then tools/ablate.py
    python tools/colab_client.py status [--watch]                 # safe during a run
    python tools/colab_client.py logs [events|requests|ollama|tunnel]

The address and key are kept in `.colab.json` (git-ignored, readable only by you).
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools import ablate  # noqa: E402
from tools.colab_server import http_json  # noqa: E402

STATE = pathlib.Path(os.environ.get("STAMP_STATE") or ROOT / ".colab.json")
ENTRY = pathlib.Path(os.environ.get("STAMP_ENTRY") or pathlib.Path.home() / ".cache" / "plebench" / "stamp-entry")  # frozen clone made by `colab_session.py build`
HARNESS = ("stamp", "toolkit", "serve.py", "harness.py", "install.sh", "requirements.txt", "submission.yaml")
TASKS_CACHE = pathlib.Path.home() / ".cache" / "plebench" / "tasks"
DEFAULT_TASKS = "roof-deck-design"  # graded by code, so the small model is not also the judge
MIN_CONTEXT = 32768


def entry() -> pathlib.Path:
  """The frozen clone when it holds the current harness code, else this repo."""
  if not (ENTRY / "submission.yaml").is_file():
    return ROOT
  commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ENTRY, capture_output=True, text=True).stdout.strip()
  if subprocess.run(["git", "diff", "--quiet", commit, "--", *HARNESS], cwd=ROOT, capture_output=True).returncode:
    raise SystemExit("The harness changed since the image was built. Run `tools/colab_session.py build` again (needs no GPU).")
  return ENTRY


def load() -> dict:
  if not STATE.is_file():
    raise SystemExit("Not connected. Run the notebook, then the `connect` command it prints.")
  return json.loads(STATE.read_text(encoding="utf-8"))


def get(state: dict, path: str, timeout: float = 30) -> dict:
  try:
    status, body = http_json(state["url"] + path, None, {"Authorization": f"Bearer {state['key']}"}, timeout)
  except OSError as exc:
    raise SystemExit(f"The Colab server does not answer ({exc}).\nIs the notebook's last cell still running? If Colab "
                     "restarted, run all cells again and use the new `connect` command.") from None
  if status == 401:
    raise SystemExit("The key is wrong: the notebook was restarted. Use the `connect` command it prints now.")
  if status != 200:
    raise SystemExit(f"Unexpected answer {status}: {str(body)[:300]}")
  return body


def prep_problems(tasks: list[str], env: pathlib.Path) -> list[str]:
  """What would fail on this machine after the GPU is already running."""
  bad = []
  for tool in ("docker", "uv", "harbor"):
    if not shutil.which(tool):
      bad.append(f"{tool} is not installed")
  if shutil.which("docker"):
    try:
      info = subprocess.run(["docker", "info", "--format", "{{.NCPU}} {{.MemTotal}}"], capture_output=True, text=True, timeout=30)
      parts = info.stdout.split()
      if info.returncode or len(parts) != 2:
        bad.append("Docker is not running (start OrbStack or Docker Desktop)")
      elif int(parts[1]) < 12e9:
        bad.append(f"Docker has {int(parts[1]) / 1e9:.0f} GB of memory; give it at least 16 GB")
    except subprocess.TimeoutExpired:
      bad.append("Docker does not answer")
  if not ablate.run_env(env).get("HF_TOKEN"):
    bad.append(f"HF_TOKEN is not set in {env.name}")
  if (ROOT / "submission.yaml.ablate-bak").exists():
    bad.append("submission.yaml.ablate-bak exists: a run is active, or one was killed (restore submission.yaml from it)")
  if not (ROOT / "upstream" / "ple" / "eval" / "run.py").is_file():
    bad.append("upstream/ple is missing (tools/setup_env.sh)")
  cached = {p.name for p in TASKS_CACHE.glob("*/tasks/*") if p.is_dir()}
  missing = [t for t in tasks if t not in cached]
  if missing:
    bad.append(f"not downloaded yet: {', '.join(missing)} (the first run downloads them; that can take longer than the task)")
  free = shutil.disk_usage(pathlib.Path.home()).free / 1e9
  if free < 30:
    bad.append(f"only {free:.0f} GB of disk is free; world tasks need about 20 GB of images")
  return bad


def prep(tasks: list[str], env: pathlib.Path) -> bool:
  bad = prep_problems(tasks, env)
  for line in bad:
    print(f"  PROBLEM  {line}")
  print("Fix these before starting Colab." if bad else f"This Mac is ready for: {', '.join(tasks)}. Start the notebook now.")
  return not bad


def check(state: dict) -> dict:
  """Status of a server that has just made a tool call through the public address."""
  st = get(state, "/status")
  if st["context"] < MIN_CONTEXT:
    raise SystemExit(f"The server has only {st['context']} tokens of context; the harness needs {MIN_CONTEXT}.")
  tool = {"type": "function", "function": {"name": "read_file", "description": "Read a file", "parameters": {
      "type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}
  status, reply = http_json(f"{state['url']}/v1/chat/completions", {
      "model": st["model"], "tools": [tool], "max_tokens": 2048, "reasoning_effort": "low",
      "messages": [{"role": "user", "content": "Call read_file with the path /app/task.md. Do nothing else."}]},
                            {"Authorization": f"Bearer {state['key']}"}, 300)
  if status != 200 or "tool_calls" not in str(reply):
    raise SystemExit(f"The model did not make a tool call through the tunnel: {status} {str(reply)[:300]}")
  return st


def show(st: dict) -> None:
  t, g = st["totals"], st.get("gpu") or {}
  release = st.get("release_in_min")
  print(f"{time.strftime('%H:%M:%S')}  {st['model']}  context {st['context']}  up {st['uptime_min']:.0f} min  via {st['tunnel']}")
  if st["active"]:
    for a in st["active"]:
      print(f"  working: {a['secs']} s on {a['chars'] / 1000:.0f}k characters (last output {a['silent']} s ago)")
  else:
    print(f"  idle {st['idle_min']:.0f} min" + ("" if release is None else f"; the GPU is released in {release:.0f} min"))
  print(f"  {t.get('requests', 0)} requests, {t.get('errors', 0)} errors; read {t.get('prompt', 0):,} tokens "
        f"({t.get('cached', 0):,} cached), wrote {t.get('output', 0):,}")
  print(f"  GPU {g.get('util', '?')}%, {g.get('used_mib', 0) / 1024:.1f} of {g.get('total_mib', 0) / 1024:.1f} GB, {g.get('temp', '?')} C"
        + (f"; RAM free {st['ram']['free_mib'] / 1024:.1f} GB" if st.get("ram") else "")
        + (f"; restarts {st['restarts']}" if st.get("restarts") else ""))
  for r in st["recent"][-5:]:
    print(f"    {r['at']}  {r.get('status')}  {r['secs']:>6} s  in {r.get('prompt', '?')}  out {r.get('output', '?')}"
          f"  {r.get('tok_s', '?')} tok/s  {r.get('finish', '')} {r.get('why', '')[:80]}")


def run(state: dict, a: argparse.Namespace, extra: list[str]) -> int:
  tasks = [t.strip() for t in a.tasks.split(",") if t.strip()]
  source = entry()
  if not prep(tasks, a.env):
    return 1
  st = check(state)
  print(f"Server ok: {st['model']}, {st['context']} tokens. The run builds the harness image first; the first request can take "
        "a few minutes.")
  base = state["url"] + "/v1"
  env = {"HF_TOKEN": ablate.run_env(a.env).get("HF_TOKEN", ""), "MODEL_API_KEY": state["key"],
         "JUDGE_BASE_URL": base, "JUDGE_API_KEY": state["key"], "JUDGE_MODEL": st["model"]}
  if a.keep_judge:
    env.update({k: v for k, v in ablate.run_env(a.env).items() if k.startswith("JUDGE_")})
  # only these variables: a cloud key in the shell or .env must not reach a Colab run
  shell = {k: v for k, v in os.environ.items() if k not in ablate.MODEL_KEYS and not k.startswith("JUDGE_")}
  shell.setdefault("DOCKER_DEFAULT_PLATFORM", "linux/amd64")
  with tempfile.TemporaryDirectory() as tmp:
    env_file = pathlib.Path(tmp) / "colab.env"
    env_file.touch(0o600)
    env_file.write_text("".join(f"{k}={v}\n" for k, v in env.items()), encoding="utf-8")
    command = [sys.executable, str(ROOT / "tools" / "ablate.py"), "--config", a.config, "--tasks", ",".join(tasks),
               "--model", f"openai-compatible/{st['model']}", "--model-base-url", base, "--env", str(env_file),
               "--context-window", str(st["context"]), "--entry", str(source), *extra]
    if sys.platform == "darwin":
      command = ["caffeinate", "-is", *command]  # a sleeping Mac would leave the GPU idle
    return subprocess.run(command, cwd=ROOT, env=shell).returncode


def main(argv: list[str] | None = None) -> int:
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  sub = ap.add_subparsers(dest="what", required=True)
  for name in ("prep", "run"):
    p = sub.add_parser(name)
    p.add_argument("--tasks", default=DEFAULT_TASKS, help="comma-separated task ids")
    p.add_argument("--env", type=pathlib.Path, default=ROOT / ".env")
    if name == "run":
      p.add_argument("--config", default="full")
      p.add_argument("--keep-judge", action="store_true", help="use the JUDGE_* settings of .env, not the Colab model")
  p = sub.add_parser("connect")
  p.add_argument("url")
  p.add_argument("key")
  p = sub.add_parser("status")
  p.add_argument("--watch", action="store_true")
  p = sub.add_parser("logs")
  p.add_argument("name", nargs="?", default="events", choices=("events", "requests", "ollama", "tunnel"))
  p.add_argument("-n", type=int, default=60)
  a, extra = ap.parse_known_args(argv)
  if extra and a.what != "run":
    ap.error(f"unknown arguments: {' '.join(extra)}")

  if a.what == "prep":
    return 0 if prep([t.strip() for t in a.tasks.split(",") if t.strip()], a.env) else 1
  if a.what == "connect":
    state = {"url": a.url.rstrip("/").removesuffix("/v1"), "key": a.key}
    if not state["url"].startswith(("https://", "http://localhost:")):
      ap.error("the address must start with https:// (or be the http://localhost forward of colab_session.py)")
    st = check(state)
    STATE.touch(0o600)
    STATE.write_text(json.dumps(state), encoding="utf-8")
    show(st)
    print("Connected.")
    return 0
  state = load()
  if a.what == "run":
    return run(state, a, extra)
  if a.what == "logs":
    print("\n".join(get(state, f"/logs?name={a.name}&n={a.n}")["lines"]))
    return 0
  while True:
    show(get(state, "/status"))
    if not a.watch:
      return 0
    time.sleep(30)


if __name__ == "__main__":
  try:
    raise SystemExit(main())
  except KeyboardInterrupt:
    raise SystemExit(130) from None
