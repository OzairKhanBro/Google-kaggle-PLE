"""Constraint ledger: every requirement as a `Requirement` row with status and evidence.

Rows are `toolkit.engcalc.register.Requirement` (the one schema shared with
the grader-facing register, plan B1b): `{id, requirement, kind, hard,
source{file,page,clause}, required, provided, unit, check{mode,code,last_run},
status, evidence, deliverable}`. The ledger is persisted as a JSON list of
those dicts on every change (harness-side, `<cfg.out_dir>/ledger.json`).
`apply(action, **kw)` is what the `ledger` tool calls (legacy keys `text`,
`check_code` and a scalar `source`/`check` are accepted); `summary_md()`
feeds prompts, compaction and the final message; `open_hard()` is the
verifier's input slice; `recompute(toolbox)` re-runs each python check
through the `hpython` tool and flips statuses from the printed
`RESULT: met|violated` line; `to_register_xlsx(path)` delegates to B1.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
from typing import Any, Callable

from toolkit.engcalc.register import CHECK_MODES, KINDS, STATUSES, Register, Requirement
from stamp.taskbridge import Cancelled

CHECKS = CHECK_MODES
RESULT_RE = re.compile(r"RESULT:\s*(met|violated|n/a)", re.I)
CHECK_TIMEOUT = 120
_EDITABLE = ("requirement", "kind", "hard", "source", "required", "provided", "unit", "check", "check_code",
             "status", "evidence", "deliverable")


class Ledger:
  """Ordered `Requirement` rows with JSON persistence."""

  def __init__(self, path: str):
    self.path = path
    self.rows: list[Requirement] = []
    self.listeners: list[Callable[[], None]] = []
    if os.path.exists(path):
      try:
        with open(path, encoding="utf-8") as fh:
          data = json.load(fh)
        items = data.get("rows", []) if isinstance(data, dict) else data
        self.rows = [Requirement.from_dict(r) for r in items if isinstance(r, dict)]
      except (OSError, ValueError):
        self.rows = []

  # --- rows -------------------------------------------------------------------

  def get(self, row_id: str) -> Requirement | None:
    return next((r for r in self.rows if r.id == row_id), None)

  def apply(self, action: str = "list", **kw: Any) -> str:
    """Applies a `ledger` tool call; returns a one-line result for the model."""
    action = str(action or "list").lower()
    if action == "list":
      return self.summary_md() or "ledger is empty"
    row_id = str(kw.get("id") or "").strip()
    if not row_id:
      return "error: `id` is required"
    if action == "add":
      if self.get(row_id) is not None:
        return self._update(row_id, kw)
      if not (kw.get("requirement") or kw.get("text")):
        return "error: `requirement` (text) is required to add a row"
      if kw.get("status") is not None and str(kw["status"]).lower() not in STATUSES:
        return f"error: status must be one of {', '.join(STATUSES)}"
      self.rows.append(Requirement.from_dict({"id": row_id, **kw}))
      self._changed()
      return f"{row_id} added ({self.rows[-1].status}); {len(self.rows)} rows"
    if action == "update":
      return self._update(row_id, kw)
    return f"error: unknown action {action!r}; use add|update|list"

  def _update(self, row_id: str, kw: dict[str, Any]) -> str:
    row = self.get(row_id)
    if row is None:
      return f"error: no row {row_id}; add it first"
    if kw.get("status") is not None and str(kw["status"]).lower() not in STATUSES:
      return f"error: status must be one of {', '.join(STATUSES)}"
    if kw.get("kind") is not None and str(kw["kind"]).lower() not in KINDS:
      return f"error: kind must be one of {', '.join(KINDS)}"
    merged = row.to_dict()
    merged["text"] = merged.pop("requirement")
    merged["check_code"] = merged["check"].get("code")
    for key in _EDITABLE:
      if kw.get(key) is not None:
        merged[key] = kw[key]
    if "text" in kw and kw["text"] is not None:
      merged["text"] = kw["text"]
    if isinstance(merged.get("check"), str):  # a mode string keeps the existing code unless replaced
      merged["check"] = {"mode": merged["check"], "code": merged["check_code"], "last_run": row.check.get("last_run")}
    elif kw.get("check_code") is not None and not (isinstance(kw.get("check"), dict) and "code" in kw["check"]):
      merged["check"]["code"] = kw["check_code"]
    new = Requirement.from_dict(merged)
    self.rows[self.rows.index(row)] = new
    self._changed()
    return f"{row_id} -> {new.status}" + (f" ({new.evidence[:120]})" if new.evidence else "")

  def _changed(self) -> None:
    self.save()
    for fn in self.listeners:
      fn()

  def save(self) -> None:
    try:
      os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
      with open(self.path, "w", encoding="utf-8") as fh:
        json.dump([r.to_dict() for r in self.rows], fh, indent=1)
    except OSError:
      pass

  # --- reporting ----------------------------------------------------------------

  def counts(self) -> dict[str, int]:
    out = {s: 0 for s in STATUSES}
    for r in self.rows:
      out[r.status] += 1
    return out

  def violated_hard(self) -> list[str]:
    return [r.id for r in self.rows if r.hard and r.status == "violated"]

  def open_hard(self) -> list[Requirement]:
    """Hard rows still open or violated: the verifier's input slice (spec section 4)."""
    return [r for r in self.rows if r.hard and r.status in ("open", "violated")]

  def summary_md(self) -> str:
    """Markdown table of all rows plus a count line."""
    if not self.rows:
      return ""
    c = self.counts()
    lines = [f"Ledger: {len(self.rows)} rows; met {c['met']}, violated {c['violated']}, open {c['open']}, "
             f"n/a {c['n/a']}", "| id | hard | status | requirement | source | evidence |", "|---|---|---|---|---|---|"]
    for r in self.rows:
      lines.append(f"| {r.id} | {'yes' if r.hard else 'no'} | {r.status} | {_cell(r.requirement, 160)} | "
                   f"{_cell(r.source_text(), 60)} | {_cell(r.evidence, 160)} |")
    return "\n".join(lines)

  def to_register(self) -> Register:
    return Register.from_requirements(self.rows)

  def to_register_xlsx(self, path: Any) -> Any:
    """Writes the grader-facing register (B1 columns) to `path`; returns the path."""
    return self.to_register().to_xlsx(path)

  # --- recompute ------------------------------------------------------------------

  async def recompute(self, toolbox: Any, deadline: float | None = None) -> list[str]:
    """Re-runs every `check.mode == "python"` row's `check.code` via `hpython`.

    The code must print `RESULT: met` or `RESULT: violated`; anything else
    leaves the status alone and records the check as inconclusive.
    Returns one line per status flip.
    """
    import time

    flips: list[str] = []
    for row in self.rows:
      if row.check.get("mode") != "python" or not row.check.get("code"):
        continue
      if deadline is not None and deadline - time.monotonic() < 5:
        break
      try:
        result = await toolbox.call("hpython", {"code": row.check["code"], "timeout_sec": CHECK_TIMEOUT},
                                    deadline if deadline is not None else time.monotonic() + CHECK_TIMEOUT)
        text = getattr(result, "text", str(result))
      except Cancelled:
        raise
      except Exception as exc:  # pylint: disable=broad-except
        text = f"error: {type(exc).__name__}: {exc}"
      row.check["last_run"] = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
      match = RESULT_RE.search(text)
      if match is None:
        row.evidence = f"check inconclusive: {text.strip()[-200:]}"
        continue
      new = match.group(1).lower()
      if new != row.status:
        flips.append(f"{row.id}: {row.status} -> {new}")
        row.status = new
      row.evidence = f"recomputed: {text.strip()[-200:]}"
    if self.rows:
      self._changed()
    return flips


def _cell(text: str, limit: int) -> str:
  text = " ".join(str(text or "").split()).replace("|", "\\|")
  return text if len(text) <= limit else text[: limit - 1] + "…"
