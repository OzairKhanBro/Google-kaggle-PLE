"""Time budget for one task: phase deadlines from shares, wrap-up margins.

`Budget(total_sec, start, cfg)` maps the spec's time shares (`cfg.share_*`)
onto `time.monotonic()` deadlines. Every deadline is capped at
`final_deadline = start + total - margin`, where Finalize starts; the margin
is `cfg.finish_margin_sec` (300 s) clamped to `MAX_MARGIN_FRAC` of the total
so short tasks keep most of their time, and never below `MIN_MARGIN_SEC`.
`clock` defaults to `time.monotonic`; tests pass a controllable one.
"""

from __future__ import annotations

import time
from typing import Any, Callable

MAX_MARGIN_FRAC = 0.15
MIN_MARGIN_SEC = 60


class Budget:
  """Deadlines for the phases of a task, all in `time.monotonic()` seconds."""

  def __init__(self, total_sec: float, start: float | None = None, cfg: Any = None,
               clock: Callable[[], float] | None = None):
    self.clock = clock or time.monotonic
    self.total = float(total_sec)
    self.start = self.clock() if start is None else float(start)
    self.cfg = cfg
    margin = float(getattr(cfg, "finish_margin_sec", 300) or 300)
    self.margin_sec = max(MIN_MARGIN_SEC, min(margin, MAX_MARGIN_FRAC * self.total))
    self.final_deadline = self.start + self.total - self.margin_sec
    self.end = self.start + self.total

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

  def can_start_fix_round(self) -> bool:
    """True while at least `cfg.min_fix_share` of the total is still left."""
    share = float(getattr(self.cfg, "min_fix_share", 0.15) or 0.15)
    return self.left_sec() >= share * self.total and self.clock() < self.final_deadline
