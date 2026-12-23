"""Budget: phase deadlines from time shares, elapsed fraction, fix-round gate."""

from __future__ import annotations

import pytest

from stamp.budget import Budget
from stamp.config import Config


def long_cfg():
  """The 6 h shares these tests do their arithmetic with (the defaults are tuned for 1 h)."""
  return Config(share_plan=0.08, share_skeleton_by=0.20, share_verify=0.12, min_fix_share=0.15, finish_margin_sec=300)


def test_phase_deadlines_from_shares():
  cfg = long_cfg()
  b = Budget(21600, start=1000.0, cfg=cfg)
  # 21600 s: plan ends 1728, skeleton by 4320, build until 12960 (rev: 60%), verify 2592 long
  assert b.phase_deadline(cfg.share_plan) == pytest.approx(1000.0 + 1728)
  assert b.phase_deadline(cfg.share_skeleton_by) == pytest.approx(1000.0 + 4320)
  assert b.phase_deadline(cfg.share_build_until) == pytest.approx(1000.0 + 12960)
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
  cfg = long_cfg()  # min_fix_share = 0.15 -> 3240 s of 21600, plus the 300 s finish margin = 3540 s
  now = {"t": 21600 - 4000.0}
  b = Budget(21600, start=0.0, cfg=cfg, clock=lambda: now["t"])
  assert b.can_start_fix_round()
  now["t"] = 21600 - 3540.0
  assert b.can_start_fix_round()  # exactly at the floor
  now["t"] = 21600 - 3000.0
  assert not b.can_start_fix_round()


def test_fix_round_guard_uses_measured_cost():
  """left >= max(min_fix_share * total, measured round) + finish margin (spec 3.1 rev)."""
  cfg = long_cfg()  # 21600 s: 15% = 3240 s, margin 300 s
  now = {"t": 0.0}
  b = Budget(21600, start=0.0, cfg=cfg, clock=lambda: now["t"])
  now["t"] = 21600 - 0.17 * 21600  # 17% left = 3672 s
  # round 1 cost 9% (1944 s): floor 3240 wins -> 3240 + 300 = 3540 <= 3672 -> allowed
  assert b.can_start_fix_round(0.09 * 21600)
  # round 1 cost 16% (3456 s): 3456 + 300 = 3756 > 3672 -> refused
  assert not b.can_start_fix_round(0.16 * 21600)
  # the recorded round is the default measurement
  b.record_round(0.16 * 21600)
  assert b.last_round_sec == 0.16 * 21600
  assert not b.can_start_fix_round()
  b.record_round(0.09 * 21600)
  assert b.can_start_fix_round()
  # an explicit measurement overrides the recorded one
  assert not b.can_start_fix_round(0.16 * 21600)
  # 16% left (3456 s) with a cheap round: below the 15% + margin floor -> refused
  now["t"] = 21600 - 0.16 * 21600
  assert not b.can_start_fix_round(0.05 * 21600)


def test_short_task_margin_is_scaled():
  # a 600 s task cannot give up 180 s to finalize: margin clamps to 15% (90 s)
  b = Budget(600, start=0.0, cfg=Config())
  assert b.margin_sec == 90
  assert b.final_deadline == 510


def test_tiny_budget_keeps_half_for_work():
  # a 60 s task: the 60 s floor would leave no time at all, so it caps at 50%
  b = Budget(60, start=0.0, cfg=Config())
  assert b.margin_sec == 30
  assert b.final_deadline == 30


def test_extend_moves_the_end_but_never_past_the_hard_limit():
  b = Budget(3600, start=0.0, cfg=Config(), hard_sec=21600)
  assert (b.end, b.final_deadline) == (3600, 3420)
  assert b.extend(600) == 600
  assert (b.end, b.final_deadline) == (4200, 4020)
  assert Budget(3600, start=0.0, cfg=Config(), hard_sec=3700).extend(600) == 100
  assert Budget(3600, start=0.0, cfg=Config()).extend(600) == 0


def test_one_hour_plan_leaves_room_for_a_fix_round():
  """Recon 5 min, plan, build to its deadline, one full verify: a fix round must still fit in the soft hour."""
  cfg = Config()
  now = {"t": 300.0}
  b = Budget(cfg.max_total_sec, start=0.0, cfg=cfg, clock=lambda: now["t"])
  assert b.deadline_in(b.phase_len(cfg.share_plan)) < b.phase_deadline(cfg.share_skeleton_by)
  now["t"] = b.phase_deadline(cfg.share_build_until) + b.phase_len(cfg.share_verify)
  assert b.can_start_fix_round()
  assert b.final_deadline - now["t"] - b.phase_len(cfg.share_verify) >= 300  # at least 5 min of fixing
