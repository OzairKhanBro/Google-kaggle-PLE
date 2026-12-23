"""Time budget for one task: phase deadlines from shares, wrap-up margins.

`Budget(total_sec, start, cfg)` maps the spec's time shares (`cfg.share_*`)
onto `time.monotonic()` deadlines. Every deadline is capped at
`final_deadline = start + total - margin`, where Finalize starts; the margin
is `cfg.finish_margin_sec` (180 s) clamped to `MAX_MARGIN_FRAC` of the total
so short tasks keep most of their time, and never below `MIN_MARGIN_SEC`
unless that would take more than `MAX_FLOOR_FRAC` of a very short budget.
`clock` defaults to `time.monotonic`; tests pass a controllable one.

Fix-round guard (spec 3.1 rev 2026-12-03): a Fix+Verify round may start only
while `left_sec() >= max(min_fix_share * total, measured_round_sec) +
finish_margin_sec`, where the measurement is the previous round's cost
(`record_round`) unless the caller passes one.

Soft limit: `total_sec` is the budget the phases are planned on; `hard_sec`
(the task's own timeout) may be longer, and `extend()` moves the end towards it.
"""

from __future__ import annotations

import time
from typing import Any, Callable

MAX_MARGIN_FRAC = 0.15
MIN_MARGIN_SEC = 60
MAX_FLOOR_FRAC = 0.5  # a tiny budget still leaves half its time for work


class Budget:
  """Deadlines for the phases of a task, all in `time.monotonic()` seconds."""

  def __init__(self, total_sec: float, start: float | None = None, cfg: Any = None,
               clock: Callable[[], float] | None = None, hard_sec: float | None = None):
    self.clock = clock or time.monotonic
    self.total = float(total_sec)
    self.start = self.clock() if start is None else float(start)
    self.cfg = cfg
    margin = float(getattr(cfg, "finish_margin_sec", 180) or 180)
    floor = min(MIN_MARGIN_SEC, MAX_FLOOR_FRAC * self.total)
    self.margin_sec = max(floor, min(margin, MAX_MARGIN_FRAC * self.total))
    self.final_deadline = self.start + self.total - self.margin_sec
    self.end = self.start + self.total
    self.hard_end = self.start + max(self.total, float(hard_sec or 0.0))
    self.last_round_sec: float | None = None  # cost of the last Fix+Verify round (`record_round`)

  def elapsed_sec(self) -> float:
    return self.clock() - self.start

  def elapsed_frac(self) -> float:
    return self.elapsed_sec() / self.total if self.total > 0 else 1.0

  def left_sec(self) -> float:
    """Seconds until the task's own deadline (not the Finalize cut)."""
    return self.end - self.clock()

  def phase_len(self, share: float) -> float:
    """Seconds a phase with time share `share` may take."""
    return share * self.total

  def phase_deadline(self, share_end: float) -> float:
    """Deadline at `share_end` of the total, never past `final_deadline`."""
    return min(self.start + share_end * self.total, self.final_deadline)

  def deadline_in(self, seconds: float) -> float:
    """`now + seconds`, never past `final_deadline`."""
    return min(self.clock() + seconds, self.final_deadline)

  def extend(self, seconds: float) -> float:
    """Moves the end (and Finalize) later by up to `seconds`, never past the hard end; returns the grant."""
    grant = max(0.0, min(float(seconds), self.hard_end - self.end))
    self.end += grant
    self.final_deadline += grant
    return grant

  def record_round(self, sec: float) -> None:
    """Stores the measured cost of the Fix+Verify round that just ended."""
    self.last_round_sec = max(0.0, float(sec))

  def can_start_fix_round(self, measured_round_sec: float | None = None) -> bool:
    """True while `left >= max(min_fix_share * total, measured round) + finish margin`.

    Args:
      measured_round_sec: Cost of the previous Fix+Verify round; defaults to
        the last `record_round` value (0 when no round has run yet).
    """
    share = float(getattr(self.cfg, "min_fix_share", 0.10) or 0.10)
    measured = self.last_round_sec if measured_round_sec is None else float(measured_round_sec)
    need = max(share * self.total, measured or 0.0) + self.margin_sec
    return self.left_sec() >= need and self.clock() < self.final_deadline
