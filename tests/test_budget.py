"""Budget: phase deadlines from time shares, elapsed fraction, fix-round gate."""

from __future__ import annotations

import pytest

from stamp.budget import Budget
from stamp.config import Config


def test_phase_deadlines_from_shares():
  cfg = Config()
  b = Budget(21600, start=1000.0, cfg=cfg)
  # 21600 s: plan ends 1728, skeleton by 4320, build until 15120, verify 2592 long
  assert b.phase_deadline(cfg.share_plan) == pytest.approx(1000.0 + 1728)
  assert b.phase_deadline(cfg.share_skeleton_by) == pytest.approx(1000.0 + 4320)
  assert b.phase_deadline(cfg.share_build_until) == pytest.approx(1000.0 + 15120)
  assert b.phase_len(cfg.share_verify) == pytest.approx(2592)
  # finalize starts at T-300 and nothing may be scheduled past it
  assert b.final_deadline == 1000.0 + 21600 - 300
  assert b.phase_deadline(0.999) == b.final_deadline


def test_elapsed_and_left():
  b = Budget(21600, start=1000.0, cfg=Config(), clock=lambda: 1000.0 + 5400)
  assert b.elapsed_sec() == 5400
  assert abs(b.elapsed_frac() - 0.25) < 1e-9
  assert b.left_sec() == 21600 - 5400


def test_fix_round_gate():
  cfg = Config()  # min_fix_share = 0.15 -> 3240 s of 21600
  now = {"t": 21600 - 4000.0}
  b = Budget(21600, start=0.0, cfg=cfg, clock=lambda: now["t"])
  assert b.can_start_fix_round()
  now["t"] = 21600 - 3000.0
  assert not b.can_start_fix_round()


def test_short_task_margin_is_scaled():
  # a 600 s task cannot give up 300 s to finalize: margin clamps to 15% (90 s)
  b = Budget(600, start=0.0, cfg=Config())
  assert b.margin_sec == 90
  assert b.final_deadline == 510
