"""Toolkit injection: payload built from engcalc + data + matching wheel dir, extracted task-side."""

from __future__ import annotations

import io
import tarfile
import zipfile

from stamp import inject, recon
from stamp.config import Config
from tests.fakes import ExecSession


def _wheels(tmp_path, tag="cp311"):
  d = tmp_path / "wheels" / tag
  d.mkdir(parents=True)
  with zipfile.ZipFile(d / "foo-1.0-cp311-cp311-manylinux2014_x86_64.whl", "w") as z:
    z.writestr("foo/__init__.py", "X = 1\n")
    z.writestr("foo-1.0.dist-info/METADATA", "Name: foo\n")
  return tmp_path / "wheels"


def _briefing(python: str) -> recon.Briefing:
  return recon.Briefing(python=python, packages={}, has_pip=False, tree=[], deliverables=[],
                        mcp_index=None, total_mb=0.0, vision_ok=True)


def _names(session: ExecSession) -> list[str]:
  payload = session.files[inject.PAYLOAD]
  with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as tar:
    return tar.getnames()


async def test_inject_picks_matching_wheel_dir(tmp_path, monkeypatch):
  monkeypatch.setattr(inject, "WHEEL_ROOT", _wheels(tmp_path))
  s, cfg = ExecSession(), Config()
  site = await inject.ship(s, _briefing("3.11.4"), cfg)
  assert site == inject.SITE and cfg.site_dir == inject.SITE
  names = _names(s)
  assert "toolkit/schemas/scene.schema.json" in names
  assert "foo/__init__.py" in names and "foo-1.0.dist-info/METADATA" in names
  assert "toolkit/engcalc/units.py" in names and "toolkit/__init__.py" in names
  assert any(n.startswith("toolkit/data/") and n.endswith(".csv") for n in names)
  assert any(c.startswith("mkdir -p ") and "tar " in c and inject.SITE in c for c in s.execs)


async def test_inject_without_matching_tag_ships_pure_only(tmp_path, monkeypatch):
  monkeypatch.setattr(inject, "WHEEL_ROOT", _wheels(tmp_path))
  s, cfg = ExecSession(), Config()
  await inject.ship(s, _briefing("3.9.2"), cfg)
  names = _names(s)
  assert not any(n.startswith("foo") for n in names) and "toolkit/engcalc/units.py" in names


async def test_inject_reports_failure(tmp_path, monkeypatch):
  monkeypatch.setattr(inject, "WHEEL_ROOT", tmp_path / "none")
  s, cfg = ExecSession(), Config()
  s.on("mkdir -p ", lambda c: {"exit_code": 1, "output": "tar: not found"})
  assert await inject.ship(s, _briefing(""), cfg) is None
  assert getattr(cfg, "site_dir", "") == ""


async def test_inject_ships_sculta_binary_for_task_arch(tmp_path, monkeypatch):
  monkeypatch.setattr(inject, "WHEEL_ROOT", tmp_path / "none")
  bin_root = tmp_path / "bin"
  (bin_root / "x86_64").mkdir(parents=True)
  (bin_root / "x86_64" / "sculta").write_bytes(b"\x7fELF fake")
  monkeypatch.setattr(inject, "BIN_ROOT", bin_root)
  payload, manifest = inject.build_payload("cp311", arch="x86_64")
  with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as tar:
    info = tar.getmember("bin/sculta")
    assert info.mode == 0o755 and tar.extractfile(info).read() == b"\x7fELF fake"
  assert manifest["bins"] == ["sculta"]
  payload, manifest = inject.build_payload("cp311", arch="aarch64")  # no binary for this arch
  with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as tar:
    assert "bin/sculta" not in tar.getnames()
  assert manifest["bins"] == []
  s = ExecSession()
  b = _briefing("3.11.4")
  b.arch = "x86_64"
  await inject.ship(s, b, Config())
  assert "bin/sculta" in _names(s)


def test_inject_ships_bob_next_to_sculta(tmp_path, monkeypatch):
  monkeypatch.setattr(inject, "WHEEL_ROOT", tmp_path / "none")
  bin_root = tmp_path / "bin"
  (bin_root / "x86_64").mkdir(parents=True)
  for tool in ("sculta", "bob"):
    (bin_root / "x86_64" / tool).write_bytes(tool.encode())
  monkeypatch.setattr(inject, "BIN_ROOT", bin_root)
  payload, manifest = inject.build_payload("cp311", arch="x86_64")
  with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as tar:
    assert tar.getmember("bin/bob").mode == 0o755
  assert manifest["bins"] == ["sculta", "bob"]
