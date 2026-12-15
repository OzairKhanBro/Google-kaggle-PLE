"""Domain rules that must survive later prompt/playbook edits."""
from __future__ import annotations

from pathlib import Path

from stamp import prompts

PLAYBOOKS = Path(__file__).resolve().parents[1] / "toolkit" / "playbooks"
MASKED = "the full method governs and a pass that relies on the shortcut is a gap"


def _planner() -> str:
  return prompts.render(prompts.PLANNER, instruction="x", briefing="", playbooks="", deliverables="")


def _verifier() -> str:
  return prompts.render(prompts.VERIFIER, instruction="x", briefing="", ledger="", deliverables="")


def test_planner_has_authority_precedence():
  text = _planner()
  assert "AHJ/authority letter > addendum/bulletin > RFI response > field directive" in text
  assert "issued-for-construction set > bid set > permit set > preliminary" in text
  assert "latest date or revision wins" in text
  assert "mark the row `open`" in text


def test_verifier_has_masked_failure_and_incomplete_rule():
  text = _verifier()
  assert MASKED in text
  assert "recompression-only vs full consolidation" in text
  assert "status `incomplete`" in text and "hard gap" in text


def test_playbooks_carry_new_rules():
  read = lambda n: (PLAYBOOKS / f"{n}.md").read_text(encoding="utf-8")
  reg = read("constraint-register")
  assert "AHJ/authority letter > addendum/bulletin" in reg
  assert "DCR <= 0.90" in reg and "near limit" in reg and "0.95" in reg
  assert MASKED in read("footing-design-and-settlement")
  assert MASKED in read("lv-cable-sizing")
  assert "ceil(" in read("device-takeoff")
