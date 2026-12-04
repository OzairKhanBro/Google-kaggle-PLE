"""Workspace mirror: size gate, streamed tar/split chunk transfer, push/pull with sha256 checks."""

from __future__ import annotations

import hashlib
import io
import os
import tarfile

from stamp.workspace import CHUNK_DIR, Workspace
from tests.fakes import ExecSession

WORKDIR = "/filesystem/x__blind"


def _tar(files: dict[str, bytes]) -> bytes:
  buf = io.BytesIO()
  with tarfile.open(fileobj=buf, mode="w") as tar:
    for name, data in files.items():
      info = tarfile.TarInfo("./" + name)
      info.size = len(data)
      tar.addfile(info, io.BytesIO(data))
  return buf.getvalue()


def _mirror_session(files: dict[str, bytes], size_mb: int = 1, parts: int = 2) -> ExecSession:
  """Fake container: `tar | split` writes chunk files, `rm -f` deletes them, reads are recorded."""
  s = ExecSession(workdir=WORKDIR)
  s.reads: list[str] = []
  s.on("du ", lambda c: f"{size_mb}\t{WORKDIR}")
  stream = _tar(files)
  n = max(1, -(-len(stream) // parts))

  def do_split(_cmd):
    names = []
    for i in range(0, len(stream), n):
      name = f"{CHUNK_DIR}/c.{len(names):03d}"
      s.files[name] = stream[i:i + n]
      names.append(name)
    return hashlib.sha256(stream).hexdigest() + "  -\n" + "\n".join(names)

  def do_rm(cmd):
    for tok in cmd.split():
      s.files.pop(tok.strip("'"), None)
    if cmd.startswith("rm -rf"):
      for k in [k for k in s.files if k.startswith(CHUNK_DIR)]:
        del s.files[k]
    return ""

  s.on("tar ", do_split, anywhere=True)
  s.on("rm -f ", do_rm)
  s.on("rm -rf ", do_rm)
  real = s.read_file

  async def read(path):
    s.reads.append(path)
    return await real(path)

  s.read_file = read
  return s


def test_default_root_is_home_ws():
  ws = Workspace(ExecSession(workdir=WORKDIR), WORKDIR)
  assert ws.root == os.path.join(os.path.expanduser("~"), "ws")


async def test_mirror_skips_when_too_large(tmp_path):
  s = _mirror_session({"a.txt": b"x"}, size_mb=900)
  ws = Workspace(s, WORKDIR, root=str(tmp_path / "ws"))
  assert await ws.mirror(600) is False
  assert ws.local(f"{WORKDIR}/a.txt") is None
  assert not any("tar " in c for c in s.execs)


async def test_mirror_extracts_tree_and_maps_paths(tmp_path):
  s = _mirror_session({"input/plans.pdf": b"%PDF", "README.md": b"hi"}, parts=3)
  ws = Workspace(s, WORKDIR, root=str(tmp_path / "ws"))
  assert await ws.mirror(600) is True
  local = ws.local(f"{WORKDIR}/input/plans.pdf")
  assert local == str(tmp_path / "ws" / "input" / "plans.pdf")
  assert open(local, "rb").read() == b"%PDF"
  assert ws.local("/elsewhere/x") is None
  assert ws.local(f"{WORKDIR}/tests/x.py") is None  # denied even when it exists
  tar_cmd = next(c for c in s.execs if "tar " in c)
  for name in ("tools", ".apps_data", "node_modules", "__pycache__", ".git", "tests", "reference"):
    assert f"--exclude={name}" in tar_cmd
  assert "tar cf - " in tar_cmd and f"split -b 8M - {CHUNK_DIR}/c." in tar_cmd


async def test_mirror_streams_chunks_and_deletes_them(tmp_path):
  files = {f"input/f{i}.bin": os.urandom(30_000) for i in range(3)}
  tree_bytes = sum(len(v) for v in files.values())
  s = _mirror_session(files, parts=3)
  root = tmp_path / "ws"
  peak = {"resident": 0}

  def resident() -> int:
    local = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(root) for f in fs) if root.exists() else 0
    return local + sum(len(v) for k, v in s.files.items() if k.startswith(CHUNK_DIR))

  real_read = s.read_file

  async def read(path):
    peak["resident"] = max(peak["resident"], resident())
    return await real_read(path)

  s.read_file = read
  ws = Workspace(s, WORKDIR, root=str(root))
  assert await ws.mirror(600) is True
  assert len(s.reads) == 3
  assert not any(k.startswith(CHUNK_DIR) for k in s.files)  # every chunk deleted task-side
  for i, name in enumerate(s.reads[:-1]):  # chunk i is removed before chunk i+1 is read
    rm_index = next(j for j, c in enumerate(s.execs) if c.startswith("rm -f ") and name in c)
    assert s.execs[rm_index + 1:], "rm must be followed by more work"
    assert name not in s.reads[i + 1:]
    assert any(c.startswith("rm -f ") and name in c for c in s.execs)
  names = {f for _, _, fs in os.walk(root) for f in fs}
  assert names == {"f0.bin", "f1.bin", "f2.bin"}  # no tar/chunk file left harness-side
  assert not any(n.endswith((".tar", ".tgz")) or n.startswith("c.") for n in names)
  for rel, data in files.items():
    assert (root / rel).read_bytes() == data
  assert peak["resident"] <= 1.2 * tree_bytes
  assert any(c.startswith("rm -rf ") and CHUNK_DIR in c for c in s.execs)


async def test_mirror_detects_corrupt_stream(tmp_path):
  s = _mirror_session({"a.txt": b"x" * 2000}, parts=2)
  real = s.read_file

  async def bad_read(path):
    data = await real(path)
    return data[:-1] + b"!"

  s.read_file = bad_read
  ws = Workspace(s, WORKDIR, root=str(tmp_path / "ws"))
  assert await ws.mirror(600) is False
  assert ws.mirrored is False and ws.local(f"{WORKDIR}/a.txt") is None
  assert not (tmp_path / "ws" / "a.txt").exists()  # partial tree removed
  assert not any(k.startswith(CHUNK_DIR) for k in s.files)


def _push_session() -> ExecSession:
  s = ExecSession(workdir=WORKDIR)
  def sha(c):
    path = c.split(None, 1)[1].strip("'")
    return f"{hashlib.sha256(s.files[path]).hexdigest()}  {path}"

  s.on("sha256sum ", sha)
  return s


async def test_push_roundtrip_sha_verified(tmp_path):
  s = _push_session()
  ws = Workspace(s, WORKDIR, root=str(tmp_path / "ws"))
  ws.mirrored = True
  os.makedirs(tmp_path / "ws" / "output")
  payload = os.urandom(9_000_000)  # two 8 MB chunks
  (tmp_path / "ws" / "output" / "big.bin").write_bytes(payload)
  line = await ws.push(f"{WORKDIR}/output/big.bin")
  assert s.files[f"{WORKDIR}/output/big.bin"] == payload
  assert "sha256 ok" in line and "9000000" in line
  assert any(c.startswith("mkdir -p ") and "/output" in c for c in s.execs)


async def test_push_reports_mismatch_and_missing(tmp_path):
  s = ExecSession(workdir=WORKDIR)
  s.on("sha256sum ", lambda c: "0000  x")
  ws = Workspace(s, WORKDIR, root=str(tmp_path / "ws"))
  os.makedirs(tmp_path / "ws")
  (tmp_path / "ws" / "a.txt").write_bytes(b"abc")
  assert "mismatch" in await ws.push(f"{WORKDIR}/a.txt")
  assert "not in the mirror" in await ws.push(f"{WORKDIR}/nope.txt")
  assert "denied" in await ws.push(f"{WORKDIR}/tests/a.py")


async def test_pull_small_file_via_read_file(tmp_path):
  s = ExecSession(workdir=WORKDIR)
  s.files[f"{WORKDIR}/output/r.csv"] = b"a,b\n"
  s.on("stat ", lambda c: "4")
  ws = Workspace(s, WORKDIR, root=str(tmp_path / "ws"))
  line = await ws.pull(f"{WORKDIR}/output/r.csv")
  assert "pulled" in line
  assert ws.local(f"{WORKDIR}/output/r.csv") == str(tmp_path / "ws" / "output" / "r.csv")
  assert (tmp_path / "ws" / "output" / "r.csv").read_bytes() == b"a,b\n"


async def test_pull_large_file_in_parts(tmp_path):
  s = ExecSession(workdir=WORKDIR)
  data = os.urandom(20_000)
  path = f"{WORKDIR}/big.bin"
  s.on("stat ", lambda c: "11000000")  # pretend it is over the single-read limit

  def do_split(_cmd):
    names = []
    for i in range(0, len(data), 8_000):
      name = f"{CHUNK_DIR}/pull.{len(names):03d}"
      s.files[name] = data[i:i + 8_000]
      names.append(name)
    return "\n".join(f"{hashlib.sha256(s.files[p]).hexdigest()}  {p}" for p in names)

  s.on("split ", do_split, anywhere=True)
  ws = Workspace(s, WORKDIR, root=str(tmp_path / "ws"))
  assert "pulled" in await ws.pull(path)
  assert (tmp_path / "ws" / "big.bin").read_bytes() == data
