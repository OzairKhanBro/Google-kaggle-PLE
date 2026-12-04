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
