"""Workspace mirror: the task's input tree copied harness-side, and file transfer both ways (spec 3.3).

`Workspace(session, workdir, root="/tmp/ws")`:
- `mirror(max_mb)`: when `du` says the tree (minus excluded dirs) fits, tars it in
  the task container, base64-encodes and splits the stream into <= 8 MB parts
  under `/tmp/stamp/x/`, pulls each part with `read_file`, checks every part's
  sha256 against the container's `sha256sum`, then extracts under `root`.
- `local(path)`: mirror path for a task-container path under `workdir`, or
  `None` (not mirrored, outside `workdir`, or on the deny-list).
- `push(path)`: mirror -> task container (`write_file` in 8 MB appends, then
  `sha256sum` compared with the local digest).
- `pull(path)`: task container -> mirror (`read_file`, or `split` parts for
  files over the 10 MB single-read limit), sha256-verified.

Excluded from the mirror: `tools/`, `.apps_data/`, `node_modules/`,
`__pycache__/`, `.git/` and every fair-play denied name.
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import posixpath
import re
import tarfile
from typing import Any

from stamp import paths, recon, taskbridge

CHUNK = 8_000_000  # bytes per transfer part (under the 10 MB read/write limits)
READ_LIMIT = 10_000_000  # one `read_file` returns at most this many bytes
PART_DIR = "/tmp/stamp/x"
_SHA_LINE = re.compile(r"^([0-9a-f]{64})\s+\*?(\S.*)$", re.M)


def sq(text: str) -> str:
  return "'" + str(text).replace("'", "'\\''") + "'"


class Workspace:
  """Harness-side mirror of the task tree; implements `stamp.tools.Workspace`."""

  def __init__(self, session: Any, workdir: str, root: str = "/tmp/ws"):
    self.session = session
    self.workdir = posixpath.normpath(workdir or "/")
    self.root = os.path.abspath(root)
    self.mirrored = False

  # --- mapping ----------------------------------------------------------------

  def _rel(self, path: str) -> str | None:
    """`path` relative to `workdir`, or None when outside it or denied."""
    full = paths.resolve(path, self.workdir)
    if paths.deny(full):
      return None
    if full == self.workdir:
      return ""
    prefix = self.workdir.rstrip("/") + "/"
    return full[len(prefix):] if full.startswith(prefix) else None

  def _local(self, rel: str) -> str:
    return os.path.normpath(os.path.join(self.root, rel)) if rel else self.root

  def local(self, path: str) -> str | None:
    """Local mirror path for a task-container `path`, or None when absent."""
    rel = self._rel(path)
    if rel is None:
      return None
    candidate = self._local(rel)
    if self.mirrored or os.path.exists(candidate):
      return candidate
    return None

  # --- mirror -----------------------------------------------------------------

  async def mirror(self, max_mb: int) -> bool:
    """Pulls the tree under `workdir` into `root`; False when too large or any part fails."""
    excludes = " ".join(
        [f"--exclude={n}" for n in (*recon.EXCLUDE_DIRS, *recon.DENY_NAMES)]
        + [f"--exclude={sq(g)}" for g in recon.DENY_GLOBS]
    )
    code, out = await self._run(f"du -sm {excludes} {sq(self.workdir)} 2>/dev/null || du -sm {sq(self.workdir)}", 300)
    m = re.match(r"\s*(\d+)", out)
    if code != 0 or not m:
      await self.session.log(f"mirror: cannot size {self.workdir} ({out[:200]!r}); not mirroring")
      return False
    size_mb = int(m.group(1))
    if size_mb > max_mb:
      await self.session.log(f"mirror: {self.workdir} is {size_mb} MB > {max_mb} MB; not mirroring")
      return False
    code, out = await self._run(
        f"rm -rf {PART_DIR} && mkdir -p {PART_DIR} && "
        f"tar czf - -C {sq(self.workdir)} {excludes} . | base64 | tr -d '\\n' | "
        f"split -b {CHUNK} - {PART_DIR}/part. && sha256sum {PART_DIR}/part.*",
        600,
    )
    parts = _SHA_LINE.findall(out)
    if code != 0 or not parts:
      await self.session.log(f"mirror: tar/split failed (exit {code}): {out[:300]!r}")
      return False
    buf = io.BytesIO()
    try:
      for digest, name in sorted(parts, key=lambda p: p[1]):
        data = await self.session.read_file(name)
        if hashlib.sha256(data).hexdigest() != digest:
          await self.session.log(f"mirror: sha256 mismatch on {name}; not mirroring")
          return False
        buf.write(data)
    except taskbridge.Cancelled:
      raise
    except Exception as exc:  # pylint: disable=broad-except
      await self.session.log(f"mirror: reading parts failed: {type(exc).__name__}: {exc}")
      return False
    finally:
      await self._run(f"rm -rf {PART_DIR}", 60)
    try:
      raw = base64.b64decode(buf.getvalue(), validate=False)
      os.makedirs(self.root, exist_ok=True)
      with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as tar:
        tar.extractall(self.root, filter="data")
    except (tarfile.TarError, ValueError, OSError) as exc:
      await self.session.log(f"mirror: extract failed: {type(exc).__name__}: {exc}")
      return False
    self.mirrored = True
    await self.session.log(f"mirror: {size_mb} MB from {self.workdir} -> {self.root} ({len(parts)} parts)")
    return True

  # --- push / pull ------------------------------------------------------------

  async def push(self, path: str) -> str:
    """Copies mirror -> task container; returns a status line."""
    rel = self._rel(path)
    if rel is None:
      return f"error: {path} is denied or outside {self.workdir}"
    local = self._local(rel)
    if not os.path.isfile(local):
      return f"error: {path} is not in the mirror ({local} missing); write it there first"
    full = posixpath.join(self.workdir, rel)
    with open(local, "rb") as fh:
      data = fh.read()
    digest = hashlib.sha256(data).hexdigest()
    await self._run(f"mkdir -p {sq(posixpath.dirname(full))}", 60)
    try:
      for start in range(0, max(len(data), 1), CHUNK):
        await self.session.write_file(full, data[start:start + CHUNK], append=start > 0)
    except taskbridge.TaskError as exc:
      return f"error: push {full}: {exc}"
    remote = await self._sha(full)
    if remote != digest:
      return f"error: sha256 mismatch after pushing {full} (local {digest[:12]}, remote {(remote or '?')[:12]})"
    return f"pushed {full} ({len(data)} bytes, sha256 ok)"

  async def pull(self, path: str) -> str:
    """Copies task container -> mirror; returns a status line."""
    rel = self._rel(path)
    if rel is None:
      return f"error: {path} is denied or outside {self.workdir}"
    full = posixpath.join(self.workdir, rel)
    code, out = await self._run(f"stat -c %s {sq(full)} 2>/dev/null || wc -c < {sq(full)}", 60)
    m = re.search(r"\d+", out)
    if code != 0 or not m:
      return f"error: {full} not found in the task container"
    size = int(m.group(0))
    try:
      data = await self.session.read_file(full) if size <= READ_LIMIT else await self._read_parts(full)
    except taskbridge.TaskError as exc:
      return f"error: pull {full}: {exc}"
    if data is None:
      return f"error: pull {full}: a part failed its sha256 check"
    local = self._local(rel)
    os.makedirs(os.path.dirname(local) or self.root, exist_ok=True)
    with open(local, "wb") as fh:
      fh.write(data)
    return f"pulled {full} -> {local} ({len(data)} bytes)"

  async def _read_parts(self, full: str) -> bytes | None:
    code, out = await self._run(
        f"rm -rf {PART_DIR} && mkdir -p {PART_DIR} && split -b {CHUNK} {sq(full)} {PART_DIR}/pull. && "
        f"sha256sum {PART_DIR}/pull.*",
        600,
    )
    parts = _SHA_LINE.findall(out)
    if code != 0 or not parts:
      raise taskbridge.TaskError(f"split failed (exit {code}): {out[:200]!r}")
    buf = io.BytesIO()
    try:
      for digest, name in sorted(parts, key=lambda p: p[1]):
        data = await self.session.read_file(name)
        if hashlib.sha256(data).hexdigest() != digest:
          return None
        buf.write(data)
    finally:
      await self._run(f"rm -rf {PART_DIR}", 60)
    return buf.getvalue()

  # --- helpers ----------------------------------------------------------------

  async def _sha(self, full: str) -> str | None:
    _, out = await self._run(f"sha256sum {sq(full)}", 300)
    m = re.search(r"[0-9a-f]{64}", out)
    return m.group(0) if m else None

  async def _run(self, command: str, timeout: int) -> tuple[int, str]:
    try:
      r = await self.session.exec(command, timeout_sec=timeout)
    except taskbridge.Cancelled:
      raise
    except Exception as exc:  # pylint: disable=broad-except
      return 1, f"{type(exc).__name__}: {exc}"
    return int(r.get("exit_code") or 0), str(r.get("output") or "")
