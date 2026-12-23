"""STAMP_MAX_TOTAL_SEC is the soft limit the phases are planned on (1 h; the agent timeout is 6 h)."""

from types import SimpleNamespace

from stamp.config import Config
from stamp.orchestrator import _total_sec


def _session(timeout):
  return SimpleNamespace(limits={"agent_timeout_sec": timeout})


def test_default_soft_limit_is_one_hour_and_zero_means_task_timeout():
  assert Config().max_total_sec == 3600
  assert Config.from_env({"STAMP_MAX_TOTAL_SEC": "0"}).max_total_sec == 0
  assert _total_sec(_session(21600)) == 21600.0


def test_cap_shortens_long_task_budget():
  assert _total_sec(_session(21600), cap=3600) == 3600.0


def test_cap_never_extends_short_task_budget():
  assert _total_sec(_session(600), cap=3600) == 600.0


def test_cap_read_from_env():
  assert Config.from_env({"STAMP_MAX_TOTAL_SEC": "2700"}).max_total_sec == 2700
