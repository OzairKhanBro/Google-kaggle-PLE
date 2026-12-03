"""Workspace mirror: size gate, tar/base64 chunk transfer, push/pull with sha256 checks."""

from __future__ import annotations

import base64
import hashlib
import io
import os
import tarfile

from stamp.workspace import Workspace
from tests.fakes import ExecSession

WORKDIR = "/filesystem/x__blind"


def _tar_b64(files: dict[str, bytes]) -> str:
  buf = io.BytesIO()
  with tarfile.open(fileobj=buf, mode="w:gz") as tar:
    for name, data in files.items():
      info = tarfile.TarInfo("./" + name)
      info.size = len(data)
      tar.addfile(info, io.BytesIO(data))
  return base64.b64encode(buf.getvalue()).decode()


def _mirror_session(files: dict[str, bytes], size_mb: int = 1, parts: int = 2) -> ExecSession:
  s = ExecSession(workdir=WORKDIR)
  s.on("du ", lambda c: f"{size_mb}\t{WORKDIR}")
  b64 = _tar_b64(files)
  n = max(1, -(-len(b64) // parts))

  def do_split(_cmd):
    names = []
    for i in range(0, len(b64), n):
      name = f"/tmp/stamp/x/part.{len(names):03d}"
      s.files[name] = b64[i:i + n].encode()
      names.append(name)
    return "\n".join(f"{hashlib.sha256(s.files[p]).hexdigest()}  {p}" for p in names)

  s.on("tar ", do_split, anywhere=True)
  return s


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
  assert "split -b 8" in tar_cmd


async def test_mirror_detects_corrupt_part(tmp_path):
  s = _mirror_session({"a.txt": b"x"})
  s.on("rm -rf /tmp/stamp/x", lambda c: "")
  real = s.read_file

  async def bad_read(path):
    data = await real(path)
    return data[:-1] + b"!"

  s.read_file = bad_read
  ws = Workspace(s, WORKDIR, root=str(tmp_path / "ws"))
  assert await ws.mirror(600) is False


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
      name = f"/tmp/stamp/x/pull.{len(names):03d}"
      s.files[name] = data[i:i + 8_000]
      names.append(name)
    return "\n".join(f"{hashlib.sha256(s.files[p]).hexdigest()}  {p}" for p in names)

  s.on("split ", do_split, anywhere=True)
  ws = Workspace(s, WORKDIR, root=str(tmp_path / "ws"))
  assert "pulled" in await ws.pull(path)
  assert (tmp_path / "ws" / "big.bin").read_bytes() == data
