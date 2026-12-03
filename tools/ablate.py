"""Run one ablation config through upstream eval/run.py, then roll up cost.

Usage: python tools/ablate.py --config full --tasks a,b --trials 1 \
    --model google-cloud/gemini-4-neon [--out runs/] [--dry-run]
Dev-side only. Model env (HF_TOKEN, MODEL_PROXY_*, JUDGE_*) comes from the user's .env.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools import cost  # noqa: E402

MODEL_KEYS = ("HF_TOKEN", "MODEL_PROXY_URL", "MODEL_PROXY_KEY", "MODEL_API_KEY", "OPENAI_API_KEY",
              "GEMINI_API_KEY", "ANTHROPIC_API_KEY")


def parse_env(path: pathlib.Path) -> dict[str, str]:
  """Parses NAME=value lines (comments and blanks skipped, optional `export`, quotes stripped)."""
  out: dict[str, str] = {}
  if not path.is_file():
    return out
  for line in path.read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
      continue
    k, v = line.split("=", 1)
    k = k.removeprefix("export ").strip()
    out[k] = v.strip().strip("'\"")
  return out


def patch_submission(text: str, model: str, stamp_env: dict[str, str]) -> str:
  """Returns submission.yaml `text` with `model_api: model` and env = original env + `stamp_env`.

  Line-based (no YAML dependency): the file is flat, with `env:` as a block of
  indented `KEY: "value"` lines. Values are written as quoted one-line strings.
  """
  kept: list[str] = []
  env: dict[str, str] = {}
  in_env = False
  for line in text.splitlines():
    if re.match(r"env:\s*$", line):
      in_env = True
      continue
    if in_env and (line.startswith((" ", "\t")) or not line.strip()):
      m = re.match(r"\s+([A-Za-z_][A-Za-z0-9_]*):\s*(.*?)\s*$", line)
      if m:
        env[m.group(1)] = m.group(2).strip("'\"")
      continue
    in_env = False
    if not re.match(r"model_api:", line):
      kept.append(line)
  for k, v in stamp_env.items():
    if not k.startswith("STAMP_") or "${" in v or "\n" in v:
      raise SystemExit(f"config variable not allowed in submission env: {k}")
    env[k] = v
  kept.append(f"model_api: {model}")
  kept.append("env:")
  kept += [f"  {k}: {json.dumps(v)}" for k, v in env.items()]
  return "\n".join(kept) + "\n"


@contextlib.contextmanager
def patched_submission(path: pathlib.Path, model: str, stamp_env: dict[str, str]):
  """Rewrites `path` for one run and always restores the original (also on SIGINT/SIGTERM)."""
  original = path.read_bytes()
  backup = path.with_name(path.name + ".ablate-bak")
  shutil.copyfile(path, backup)

  def restore() -> None:
    path.write_bytes(original)
    backup.unlink(missing_ok=True)

  def on_signal(signum, _frame):
    raise KeyboardInterrupt

  old = {sig: signal.signal(sig, on_signal) for sig in (signal.SIGINT, signal.SIGTERM)}
  try:
    path.write_text(patch_submission(original.decode(), model, stamp_env), encoding="utf-8")
    yield path
  finally:
    restore()
    for sig, h in old.items():
      signal.signal(sig, h)


def run_env(env_path: pathlib.Path) -> dict[str, str]:
  """Returns the keys of `env_path` that eval/run.py itself needs (for `--env-file`)."""
  return {k: v for k, v in parse_env(env_path).items() if k in MODEL_KEYS or k.startswith("JUDGE_")}


def config_env(config: str) -> dict[str, str]:
  """Returns the STAMP_* variables of `configs/<config>.env`."""
  cfg_path = ROOT / "configs" / f"{config}.env"
  if not cfg_path.is_file():
    raise SystemExit(f"no such config: {cfg_path}")
  return parse_env(cfg_path)


def run_name(config: str, model: str, stamp: str) -> str:
  """Returns `stamp-<config>-<model>-<timestamp>` (model without provider prefix)."""
  return f"stamp-{config}-{model.rsplit('/', 1)[-1]}-{stamp}"


def build_command(tasks: str, trials: int, env_file: str, out: pathlib.Path, base_url: str = "") -> list[str]:
  """Returns the eval/run.py command (run with cwd upstream/ple)."""
  cmd = ["uv", "run", "python", "eval/run.py", str(ROOT), "--trials", str(trials),
         "--env-file", env_file, "--out", str(out)]
  if tasks:
    cmd += ["--tasks", tasks]
  if base_url:
    cmd += ["--model-base-url", base_url]
  return cmd


def main(argv: list[str] | None = None) -> int:
  ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  ap.add_argument("--config", required=True)
  ap.add_argument("--tasks", default="", help="comma-separated task ids (default: all)")
  ap.add_argument("--trials", type=int, default=1)
  ap.add_argument("--model", required=True)
  ap.add_argument("--out", type=pathlib.Path, default=ROOT / "runs")
  ap.add_argument("--env", type=pathlib.Path, default=ROOT / ".env", help="user env with model keys")
  ap.add_argument("--model-base-url", default="", help="local models only")
  ap.add_argument("--dry-run", action="store_true")
  a = ap.parse_args(argv)

  env = run_env(a.env)
  stamp_env = config_env(a.config)
  stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
  out = (a.out if a.out.is_absolute() else pathlib.Path.cwd() / a.out).resolve() / run_name(a.config, a.model, stamp)
  upstream = ROOT / "upstream" / "ple"
  sub = ROOT / "submission.yaml"

  with tempfile.TemporaryDirectory() as tmp:
    env_file = pathlib.Path(tmp) / "run.env"
    env_file.write_text("".join(f"{k}={v}\n" for k, v in env.items()), encoding="utf-8")
    env_file.chmod(0o600)
    cmd = build_command(a.tasks, a.trials, str(env_file), out, a.model_base_url)
    if a.dry_run:
      # keys are never printed: show the file's names only
      print(f"cd {upstream}\n" + " ".join(cmd) + f"\n# --env-file names: {', '.join(sorted(env))}")
      print("# patched submission.yaml:\n" + patch_submission(sub.read_text(encoding="utf-8"), a.model, stamp_env))
      return 0
    with patched_submission(sub, a.model, stamp_env):
      rc = subprocess.run(cmd, cwd=upstream).returncode  # exit 1 = some task unmeasured; still roll up
  if (out / "results.json").is_file():
    return cost.main([str(out), "--config", a.config, "--model", a.model,
                      "--append", str(ROOT / "runs" / "ledger.csv")]) or rc
  print(f"no results.json in {out}", file=sys.stderr)
  return rc or 1


if __name__ == "__main__":
  raise SystemExit(main())
