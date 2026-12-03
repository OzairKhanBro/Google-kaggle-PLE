"""Constraint ledger: every requirement as a row with status and evidence.

Rows: `{id, text, source, hard, check, check_code, status, evidence}` with
`check in {python, manual, n/a}` and `status in {open, met, violated, n/a}`.
The ledger is persisted to its JSON path on every change (harness-side,
`<cfg.out_dir>/ledger.json`). `apply(action, **kw)` is what the `ledger`
tool calls; `summary_md()` feeds prompts, compaction and the final message;
`recompute(toolbox)` re-runs each `check_code` through the `hpython` tool
and flips statuses from the printed `RESULT: met|violated` line.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Callable

STATUSES = ("open", "met", "violated", "n/a")
CHECKS = ("python", "manual", "n/a")
RESULT_RE = re.compile(r"RESULT:\s*(met|violated|n/a)", re.I)
CHECK_TIMEOUT = 120


class Ledger:
  """Ordered constraint rows with JSON persistence."""

  def __init__(self, path: str):
    self.path = path
    self.rows: list[dict[str, Any]] = []
    self.listeners: list[Callable[[], None]] = []
    if os.path.exists(path):
      try:
        with open(path, encoding="utf-8") as fh:
          self.rows = [self._norm(r) for r in json.load(fh).get("rows", [])]
      except (OSError, ValueError):
        self.rows = []

  # --- rows -------------------------------------------------------------------

  @staticmethod
  def _norm(row: dict[str, Any]) -> dict[str, Any]:
    hard = row.get("hard", False)
    if isinstance(hard, str):
      hard = hard.strip().lower() in ("1", "true", "yes", "hard")
    check = str(row.get("check") or ("python" if row.get("check_code") else "manual")).lower()
    status = str(row.get("status") or "open").lower()
    return {
        "id": str(row.get("id") or "").strip(),
        "text": str(row.get("text") or "").strip(),
        "source": str(row.get("source") or ""),
        "hard": bool(hard),
        "check": check if check in CHECKS else "manual",
        "check_code": row.get("check_code") or None,
        "status": status if status in STATUSES else "open",
        "evidence": str(row.get("evidence") or ""),
    }

  def get(self, row_id: str) -> dict[str, Any] | None:
    return next((r for r in self.rows if r["id"] == row_id), None)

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
      if not kw.get("text"):
        return "error: `text` is required to add a row"
      self.rows.append(self._norm({"id": row_id, **kw}))
      self._changed()
      return f"{row_id} added ({self.rows[-1]['status']}); {len(self.rows)} rows"
    if action == "update":
      return self._update(row_id, kw)
    return f"error: unknown action {action!r}; use add|update|list"

  def _update(self, row_id: str, kw: dict[str, Any]) -> str:
    row = self.get(row_id)
    if row is None:
      return f"error: no row {row_id}; add it first"
    if "status" in kw and kw["status"] is not None:
      status = str(kw["status"]).lower()
      if status not in STATUSES:
        return f"error: status must be one of {', '.join(STATUSES)}"
      row["status"] = status
    for key in ("text", "source", "evidence", "check_code"):
      if kw.get(key) is not None:
        row[key] = str(kw[key]) if key != "check_code" else kw[key]
    if kw.get("check") is not None:
      row["check"] = str(kw["check"]).lower() if str(kw["check"]).lower() in CHECKS else row["check"]
    if kw.get("hard") is not None:
      row["hard"] = self._norm({"hard": kw["hard"]})["hard"]
    self._changed()
    return f"{row_id} -> {row['status']}" + (f" ({row['evidence'][:120]})" if row["evidence"] else "")

  def _changed(self) -> None:
    self.save()
    for fn in self.listeners:
      fn()

  def save(self) -> None:
    try:
      os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
      with open(self.path, "w", encoding="utf-8") as fh:
        json.dump({"rows": self.rows}, fh, indent=1)
    except OSError:
      pass

  # --- reporting ----------------------------------------------------------------

  def counts(self) -> dict[str, int]:
    out = {s: 0 for s in STATUSES}
    for r in self.rows:
      out[r["status"]] += 1
    return out

  def violated_hard(self) -> list[str]:
    return [r["id"] for r in self.rows if r["hard"] and r["status"] == "violated"]

  def summary_md(self) -> str:
    """Markdown table of all rows plus a count line."""
    if not self.rows:
      return ""
    c = self.counts()
    lines = [f"Ledger: {len(self.rows)} rows; met {c['met']}, violated {c['violated']}, open {c['open']}, "
             f"n/a {c['n/a']}", "| id | hard | status | requirement | source | evidence |", "|---|---|---|---|---|---|"]
    for r in self.rows:
      lines.append(f"| {r['id']} | {'yes' if r['hard'] else 'no'} | {r['status']} | {_cell(r['text'], 160)} | "
                   f"{_cell(r['source'], 60)} | {_cell(r['evidence'], 160)} |")
    return "\n".join(lines)

  # --- recompute ------------------------------------------------------------------

  async def recompute(self, toolbox: Any, deadline: float | None = None) -> list[str]:
    """Re-runs every `check: python` row's `check_code` via `hpython`.

    The code must print `RESULT: met` or `RESULT: violated`; anything else
    leaves the status alone and records the check as inconclusive.
    Returns one line per status flip.
    """
    import time

    flips: list[str] = []
    for row in self.rows:
      if row["check"] != "python" or not row.get("check_code"):
        continue
      if deadline is not None and deadline - time.monotonic() < 5:
        break
      try:
        result = await toolbox.call("hpython", {"code": row["check_code"], "timeout_sec": CHECK_TIMEOUT},
                                    deadline if deadline is not None else time.monotonic() + CHECK_TIMEOUT)
        text = getattr(result, "text", str(result))
      except Exception as exc:  # pylint: disable=broad-except
        text = f"error: {type(exc).__name__}: {exc}"
      match = RESULT_RE.search(text)
      if match is None:
        row["evidence"] = f"check inconclusive: {text.strip()[-200:]}"
        continue
      new = match.group(1).lower()
      if new != row["status"]:
        flips.append(f"{row['id']}: {row['status']} -> {new}")
        row["status"] = new
      row["evidence"] = f"recomputed: {text.strip()[-200:]}"
    if self.rows:
      self._changed()
    return flips


def _cell(text: str, limit: int) -> str:
  text = " ".join(str(text or "").split()).replace("|", "\\|")
  return text if len(text) <= limit else text[: limit - 1] + "…"
