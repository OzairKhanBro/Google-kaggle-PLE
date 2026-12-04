"""Workspace mirror: the task's input tree copied harness-side, and file transfer both ways (spec 3.3).

`Workspace(session, workdir, root="$HOME/ws")`:
- `mirror(max_mb)`: when `du` says the tree (minus excluded dirs) fits, the
  task container runs `tar cf - . | split -b 8M - /tmp/stamp/chunks/c.` and
  reports the sha256 of the whole stream; each chunk is fetched with
  `read_file` (<= 10 MB), streamed straight into a tar extractor under `root`
  and deleted on both sides as soon as it is consumed, so the archive and the
  extracted tree never coexist (peak resident ~ one chunk + the tree). The
  running sha256 of the stream is compared with the container's at the end; a
  mismatch removes the partial tree.
- `local(path)`: mirror path for a task-container path under `workdir`, or
  `None` (not mirrored, outside `workdir`, or on the deny-list).
- `push(path)`: mirror -> task container (`write_file` in 8 MB appends, then
  `sha256sum` compared with the local digest).
- `pull(path)`: task container -> mirror (`read_file`, or `split` chunks for
  files over the 10 MB single-read limit), sha256-verified.

Excluded from the mirror: `tools/`, `.apps_data/`, `node_modules/`,
`__pycache__/`, `.git/` and every fair-play denied name.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import os
import posixpath
import queue
import re
import shutil
import tarfile
import threading
from typing import Any

from stamp import paths, recon, taskbridge

CHUNK = 8_000_000  # bytes per push/pull part (under the 10 MB read/write limits)
SPLIT_SIZE = "8M"  # `split -b` for the mirror stream: 8 MiB = 8,388,608 bytes, still under the read limit
READ_LIMIT = 10_000_000  # one `read_file` returns at most this many bytes
CHUNK_DIR = "/tmp/stamp/chunks"
PART_DIR = CHUNK_DIR  # kept for callers of the old name
_SHA_LINE = re.compile(r"^([0-9a-f]{64})\s+\*?(\S.*)$", re.M)
_SHA_ONLY = re.compile(r"^([0-9a-f]{64})\s", re.M)


def sq(text: str) -> str:
  return "'" + str(text).replace("'", "'\\''") + "'"


def default_root() -> str:
  return os.path.join(os.path.expanduser("~"), "ws")


class _ChunkStream(io.RawIOBase):
  """Blocking file-like object fed chunk by chunk from the event loop (tarfile reads it in a thread)."""

  def __init__(self) -> None:
    super().__init__()
    self.q: queue.Queue = queue.Queue(maxsize=1)
    self.buf = b""
    self.eof = False
    self.digest = hashlib.sha256()

  def readable(self) -> bool:
    return True

  def read(self, n: int = -1) -> bytes:  # type: ignore[override]
    while not self.eof and (n < 0 or len(self.buf) < n):
      data = self.q.get()
      if data is None:
        self.eof = True
        break
      self.buf += data
    out, self.buf = (self.buf, b"") if n < 0 else (self.buf[:n], self.buf[n:])
    return out

  def readinto(self, b) -> int:  # type: ignore[override]
    data = self.read(len(b))
    b[:len(data)] = data
    return len(data)


class Workspace:
  """Harness-side mirror of the task tree; implements `stamp.tools.Workspace`."""

  def __init__(self, session: Any, workdir: str, root: str | None = None):
    self.session = session
    self.workdir = posixpath.normpath(workdir or "/")
    self.root = os.path.abspath(os.path.expanduser(root or default_root()))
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
    """Pulls the tree under `workdir` into `root`; False when too large or the stream fails."""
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
        f"rm -rf {CHUNK_DIR} && mkdir -p {CHUNK_DIR} && "
        f"tar cf - -C {sq(self.workdir)} {excludes} . | split -b {SPLIT_SIZE} - {CHUNK_DIR}/c. && "
        f"cat {CHUNK_DIR}/c.* | sha256sum && ls -1 {CHUNK_DIR}",
        900,
    )
    digest = _SHA_ONLY.search(out)
    names = sorted(f"{CHUNK_DIR}/{ln.strip()}" if "/" not in ln else ln.strip()
                   for ln in out.splitlines() if ln.strip().startswith(("c.", f"{CHUNK_DIR}/c.")))
    if code != 0 or not digest or not names:
      await self.session.log(f"mirror: tar/split failed (exit {code}): {out[:300]!r}")
      await self._run(f"rm -rf {CHUNK_DIR}", 60)
      return False
    ok = await self._stream_extract(names, digest.group(1))
    await self._run(f"rm -rf {CHUNK_DIR}", 60)
    if not ok:
      shutil.rmtree(self.root, ignore_errors=True)
      return False
    self.mirrored = True
    await self.session.log(f"mirror: {size_mb} MB from {self.workdir} -> {self.root} ({len(names)} chunks, sha256 ok)")
    return True

  async def _stream_extract(self, names: list[str], expected: str) -> bool:
    """Feeds the chunks into a tar extractor thread; each chunk is deleted task-side once consumed."""
    shutil.rmtree(self.root, ignore_errors=True)
    os.makedirs(self.root, exist_ok=True)
    stream = _ChunkStream()
    errors: list[str] = []

    def extract() -> None:
      try:
        with tarfile.open(fileobj=stream, mode="r|*") as tar:
          tar.extractall(self.root, filter="data")
      except (tarfile.TarError, ValueError, OSError) as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
        while stream.q.get() is not None:  # drain so the producer never blocks
          pass

    worker = threading.Thread(target=extract, name="mirror-extract", daemon=True)
    worker.start()
    try:
      for name in names:
        data = await self.session.read_file(name)
        stream.digest.update(data)
        await asyncio.to_thread(stream.q.put, data)
        await self._run(f"rm -f {sq(name)}", 60)
    except taskbridge.Cancelled:
      await asyncio.to_thread(stream.q.put, None)
      raise
    except Exception as exc:  # pylint: disable=broad-except
      errors.append(f"reading chunks: {type(exc).__name__}: {exc}")
    await asyncio.to_thread(stream.q.put, None)
    await asyncio.to_thread(worker.join)
    got = stream.digest.hexdigest()
    if errors:
      await self.session.log(f"mirror: {errors[0][:300]}; not mirroring")
      return False
    if got != expected:
      await self.session.log(f"mirror: stream sha256 mismatch ({got[:12]} != {expected[:12]}); not mirroring")
      return False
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
        f"rm -rf {CHUNK_DIR} && mkdir -p {CHUNK_DIR} && split -b {CHUNK} {sq(full)} {CHUNK_DIR}/pull. && "
        f"sha256sum {CHUNK_DIR}/pull.*",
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
        await self._run(f"rm -f {sq(name)}", 60)
    finally:
      await self._run(f"rm -rf {CHUNK_DIR}", 60)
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
