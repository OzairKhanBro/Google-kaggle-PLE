"""STAMP_MAX_TOTAL_SEC caps the task budget for local dev runs (D1: 6 h agent timeout)."""

from types import SimpleNamespace

from stamp.config import Config
from stamp.orchestrator import _total_sec


def _session(timeout):
  return SimpleNamespace(limits={"agent_timeout_sec": timeout})


def test_no_cap_by_default_uses_task_timeout():
  assert Config().max_total_sec == 0
  assert _total_sec(_session(21600)) == 21600.0


def test_cap_shortens_long_task_budget():
  assert _total_sec(_session(21600), cap=3600) == 3600.0


def test_cap_never_extends_short_task_budget():
  assert _total_sec(_session(600), cap=3600) == 600.0


def test_cap_read_from_env():
  assert Config.from_env({"STAMP_MAX_TOTAL_SEC": "2700"}).max_total_sec == 2700
