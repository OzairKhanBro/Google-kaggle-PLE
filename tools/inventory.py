"""E0 inventory: recon-only run over all tasks, parsed into docs/research/06-task-inventory.md.

The harness (STAMP_RECON_ONLY=1, STAMP_BRIEFING_LOG=1) logs its briefing to session.log as one
block between `BRIEFING_BEGIN` and `BRIEFING_END` marker lines containing lines such as
`python: 3.11.4`, `pip_count: 42`, `packages: numpy, scipy`, `file_types: pdf=3, xlsx=1`,
`mcp_tools: apps=5`. Missing keys show as `?`.

Usage: python tools/inventory.py [--model M] [--tasks a,b] [--parse-only RUN_DIR]
"""

from __future__ import annotations

import argparse
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools import ablate  # noqa: E402

BLOCK = re.compile(r"BRIEFING_BEGIN(.*?)BRIEFING_END", re.S)
COLUMNS = ["python", "pip_count", "packages", "file_types", "mcp_tools"]


def parse_briefing(text: str) -> dict[str, str]:
  """Returns key/value pairs from the last briefing block in `text` (empty if none)."""
  blocks = BLOCK.findall(text)
  info: dict[str, str] = {}
  if blocks:
    for line in blocks[-1].splitlines():
      m = re.match(r"\s*(?:\[[^\]]*\]\s*)?([a-z_]+):\s*(.+?)\s*$", line)
      if m:
        info[m.group(1)] = m.group(2)
  return info


def collect(run_dir: pathlib.Path) -> dict[str, dict[str, str]]:
  """Maps task id to parsed briefing info from each trial's serve.log / trajectory.json."""
  out: dict[str, dict[str, str]] = {}
  for agent in sorted(run_dir.glob("attempt*/jobs/*/*__*/agent")):
    task = agent.parent.name.rsplit("__", 1)[0]
    for name in ("serve.log", "trajectory.json"):
      f = agent / name
      if f.is_file():
        info = parse_briefing(f.read_text(encoding="utf-8", errors="replace").replace("\\n", "\n"))
        if info:
          out[task] = info
          break
    else:
      out.setdefault(task, {})
  return out


def render(inv: dict[str, dict[str, str]]) -> str:
  """Returns the Markdown inventory table."""
  lines = ["# Task inventory (E0, recon-only run)", "",
           "| task | python | pip count | notable packages | file types | MCP tools |",
           "|---|---|---|---|---|---|"]
  for task, info in sorted(inv.items()):
    cells = [info.get(c, "?").replace("|", "/") for c in COLUMNS]
    lines.append(f"| {task} | " + " | ".join(cells) + " |")
  return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
  ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
  ap.add_argument("--model", default="google-cloud/gemini-4-hydrogen")
  ap.add_argument("--model-base-url", default="", help="endpoint for a local model")
  ap.add_argument("--tasks", default="")
  ap.add_argument("--parse-only", type=pathlib.Path, help="skip the run; parse this run dir")
  ap.add_argument("--dry-run", action="store_true")
  a = ap.parse_args(argv)
  if a.parse_only:
    run_dir = a.parse_only
  else:
    # recon-only knobs are added on top of configs/full.env via a temp config
    cfg = ROOT / "configs" / "_inventory.env"
    cfg.write_text((ROOT / "configs" / "full.env").read_text() + "STAMP_RECON_ONLY=1\nSTAMP_BRIEFING_LOG=1\n")
    try:
      args = ["--config", "_inventory", "--model", a.model, "--trials", "1"]
      if a.model_base_url:
        args += ["--model-base-url", a.model_base_url]
      if a.tasks:
        args += ["--tasks", a.tasks]
      if a.dry_run:
        return ablate.main(args + ["--dry-run"])
      before = set(ablate.RUNS_DIR.glob("stamp-_inventory-*"))
      ablate.main(args)
    finally:
      cfg.unlink(missing_ok=True)
    new = sorted(set(ablate.RUNS_DIR.glob("stamp-_inventory-*")) - before)
    if not new:
      print("no run directory produced", file=sys.stderr)
      return 1
    run_dir = new[-1]
  target = ROOT / "docs" / "research" / "06-task-inventory.md"
  target.write_text(render(collect(run_dir)), encoding="utf-8")
  print(f"wrote {target}")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
