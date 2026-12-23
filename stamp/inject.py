"""Toolkit injection into the task container (spec 3.3, injection fallback).

`ship(session, briefing, cfg)` builds a gzip tar in memory from
`toolkit/__init__.py`, `toolkit/engcalc/`, `toolkit/data/` and `toolkit/schemas/` (always) plus
every wheel under `toolkit/wheels/<tag>/` when `<tag>` matches the task
interpreter (`briefing.python_tag`), unzipped into site-packages layout.
The tar goes to `/tmp/stamp/payload.tgz` via `write_file` and is extracted
into `/tmp/stamp/site`, which the `python` tool prepends to `PYTHONPATH`.
Returns the site path (and sets `cfg.site_dir`), or `None` when nothing could
be installed. Shipped bytes are capped at `MAX_SHIP_BYTES`: wheels that do not
fit are skipped, the pure tier always goes.

[rev2] Native tools: `toolkit/bin/<arch>/<tool>` (downloaded by `install.sh`,
gitignored; the GPL-3.0 Sculta kernel and the MIT Bob renderer, both called as
separate processes) goes to `<site>/bin/<tool>` with mode 0755 when `<arch>` matches the task
container (`briefing.arch` from `uname -m`; default x86_64). The `bash` and
`python` tools put `<site>/bin` on `PATH` and set `SCULTA_BIN`.
"""

from __future__ import annotations

import io
import tarfile
import time
import zipfile
from pathlib import Path
from typing import Any

from stamp import taskbridge

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLKIT = HARNESS_ROOT / "toolkit"
WHEEL_ROOT = TOOLKIT / "wheels"
BIN_ROOT = TOOLKIT / "bin"
BIN_TOOLS = ("sculta", "bob")
DEFAULT_ARCH = "x86_64"  # competition task images are linux/amd64
PURE_DIRS = ("engcalc", "data", "schemas")
SITE = "/tmp/stamp/site"
PAYLOAD = "/tmp/stamp/payload.tgz"
MAX_SHIP_BYTES = 120 * 2**20  # spec 3.3.1: <= 120 MB shipped per task (uncompressed)
SKIP_SUFFIXES = (".pyc", ".pyo")
SKIP_PARTS = ("__pycache__", ".git")


def _add_bytes(tar: tarfile.TarFile, name: str, data: bytes, mtime: int, mode: int = 0o644) -> None:
  info = tarfile.TarInfo(name)
  info.size, info.mtime, info.mode = len(data), mtime, mode
  tar.addfile(info, io.BytesIO(data))


def _add_tree(tar: tarfile.TarFile, src: Path, arc_prefix: str, mtime: int) -> int:
  total = 0
  for file in sorted(p for p in src.rglob("*") if p.is_file()):
    rel = file.relative_to(src)
    if file.suffix in SKIP_SUFFIXES or any(part in SKIP_PARTS for part in rel.parts):
      continue
    data = file.read_bytes()
    _add_bytes(tar, f"{arc_prefix}/{rel.as_posix()}", data, mtime)
    total += len(data)
  return total


def _add_wheels(tar: tarfile.TarFile, wheel_dir: Path, budget: int, mtime: int) -> tuple[list[str], list[str]]:
  shipped, skipped = [], []
  for whl in sorted(wheel_dir.glob("*.whl")):
    with zipfile.ZipFile(whl) as z:
      members = [m for m in z.infolist() if not m.is_dir() and not m.filename.endswith(SKIP_SUFFIXES)]
      size = sum(m.file_size for m in members)
      if size > budget:
        skipped.append(whl.name)
        continue
      for m in members:
        _add_bytes(tar, m.filename, z.read(m), mtime)
      budget -= size
      shipped.append(whl.name)
  return shipped, skipped


def build_payload(python_tag: str, arch: str = DEFAULT_ARCH) -> tuple[bytes, dict[str, Any]]:
  """Gzip tar bytes for `python_tag` / `arch` and a small manifest (what went in, what was skipped)."""
  mtime = int(time.time())
  buf = io.BytesIO()
  manifest: dict[str, Any] = {"pure": [], "wheels": [], "skipped": [], "wheel_dir": None, "bins": []}
  with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6) as tar:
    pure = 0
    init = TOOLKIT / "__init__.py"
    if init.is_file():
      _add_bytes(tar, "toolkit/__init__.py", init.read_bytes(), mtime)
    for name in PURE_DIRS:
      src = TOOLKIT / name
      if src.is_dir():
        pure += _add_tree(tar, src, f"toolkit/{name}", mtime)
        manifest["pure"].append(name)
    for tool in BIN_TOOLS:
      exe = BIN_ROOT / (arch or DEFAULT_ARCH) / tool
      if exe.is_file():
        data = exe.read_bytes()
        _add_bytes(tar, f"bin/{tool}", data, mtime, mode=0o755)
        pure += len(data)
        manifest["bins"].append(tool)
    wheel_dir = WHEEL_ROOT / python_tag if python_tag else None
    if wheel_dir is not None and wheel_dir.is_dir():
      manifest["wheel_dir"] = str(wheel_dir)
      manifest["wheels"], manifest["skipped"] = _add_wheels(tar, wheel_dir, MAX_SHIP_BYTES - pure, mtime)
  return buf.getvalue(), manifest


async def ship(session: Any, briefing: Any, cfg: Any = None) -> str | None:
  """Ships the toolkit payload to the task container and extracts it into `SITE`.

  Args:
    session: `taskbridge.Session` (or a fake).
    briefing: `recon.Briefing` (uses `python_tag`).
    cfg: `Config`; `site_dir` is set on success.

  Returns:
    The site directory, or `None` when the payload could not be installed.
  """
  tag = str(getattr(briefing, "python_tag", "") or "")
  arch = str(getattr(briefing, "arch", "") or DEFAULT_ARCH)
  payload, manifest = build_payload(tag, arch)
  try:
    await session.write_file(PAYLOAD, payload)
    result = await session.exec(
        f"mkdir -p {SITE} && tar xzf {PAYLOAD} -C {SITE} && rm -f {PAYLOAD}", timeout_sec=300
    )
  except taskbridge.Cancelled:
    raise
  except Exception as exc:  # pylint: disable=broad-except
    await session.log(f"inject: failed: {type(exc).__name__}: {exc}"[:500])
    return None
  if int(result.get("exit_code") or 0) != 0:
    await session.log(f"inject: extract failed: {str(result.get('output') or '')[:300]!r}")
    return None
  if cfg is not None:
    cfg.site_dir = SITE
  await session.log(
      f"inject: {len(payload)} bytes -> {SITE}; pure={manifest['pure']} wheels({tag or 'no tag'})="
      f"{[w.split('-')[0] for w in manifest['wheels']]} skipped={manifest['skipped']} bins({arch})={manifest['bins']}"
  )
  return SITE
