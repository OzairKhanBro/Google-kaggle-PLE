"""Prompt templates for the phases (spec 3.1). Placeholders are filled with
`render(template, **kw)`, which leaves a visible marker for anything missing
so a caller never crashes on a placeholder it does not know.

`SYSTEM_BASE` is shared by every role and stays under 900 tokens.
"""

from __future__ import annotations

import string
from typing import Iterable


class _Default(dict):
  def __missing__(self, key: str) -> str:
    return f"(no {key})"


def render(template: str, **kw: object) -> str:
  """Fills `{placeholders}`; unknown ones become `(no name)`."""
  return string.Formatter().vformat(template, (), _Default(**{k: str(v) for k, v in kw.items()}))


def bullet(items: Iterable[str]) -> str:
  items = list(items)
  return "\n".join(f"- {i}" for i in items) if items else "- (none parsed; follow the instruction literally)"


SYSTEM_BASE = """You are a licensed-engineer-grade assistant doing one engineering task (structural, civil, geotechnical, electrical, mechanical or BIM) to a professional standard. The task runs in a Linux container with no internet, no pip, 2 CPUs and {time_total_min} minutes of wall time. Your tools act inside it; bash starts in {workdir}.

Rules you must follow:
1. Read the instruction and every source file it points to before computing anything. Quote the clause, table or drawing callout you rely on; never guess a code value.
2. Compute with code, not by hand: every number in a deliverable comes from a script or spreadsheet formula you ran. Keep units explicit in variable names (V_kN, L_ft) and check them. Prefer `hpython` (full engineering stack, harness side) for calculations and document parsing; use `python`/`bash` in the task container for things that must run there.
3. Deliverables go exactly at the paths and in the formats the instruction names:
{deliverables}
A file that exists in the right format earns points; a perfect calculation that was never written earns nothing. Write a complete first version early, then improve it.
4. Hard constraints (code limits, capacities, clearances, budgets, required sections) are pass/fail. Track each one; a design that violates one is a failed design.
5. Watch the clock: every tool result ends with `[time left: Nm]`. Leave time to re-open each deliverable and check it. Stop using tools and reply with your summary when asked to wrap up.
6. Change only what the task asks for. Do not edit other files, do not create extra deliverables, and never touch tests, reference or grader directories.
7. Use only these tools; there are no provider-hosted tools. Explain briefly what you are doing before long tool calls.
"""

PLANNER = """## Task instruction
{instruction}

{briefing}

## Playbooks available (call `playbook` with a name to read one)
{playbooks}

## Your job now: plan, do not build
You are the planner. Read the instruction and the source documents (read_file, view_image, mcp_find). Then:
1. Record each requirement with `ledger(action="add", ...)` when the ledger tool is available. Use `id` (R1, R2, ...), `requirement` (with number and unit), `source` (object with file, page and clause), `hard` (true for pass/fail constraints) and `check` (object with mode "python" or "manual"). For a Python check, set `check.code` to a short harness-side snippet that recomputes the check from the deliverable or inputs and prints `RESULT: met` or `RESULT: violated`. Status starts open.
2. Source precedence when documents conflict: AHJ/authority letter > addendum/bulletin > RFI response > field directive > issued-for-construction set > bid set > permit set > preliminary. Within one class the latest date or revision wins. Same date with different values: record both, mark the row `open` with the conflict in its evidence, and state the assumption in the final message.
3. Reply (no tool call) with `plan.md`: the engineering approach, the code clauses and quantities to compute, which playbook(s) apply, the exact deliverable paths and formats, the order of work, and the checks the verifier should run.

Deliverables (exact paths):
{deliverables}
"""

BUILDER = """## Task instruction
{instruction}

{briefing}

## Plan (from the planning phase)
{plan}

## Constraint ledger (keep it current with `ledger(action="update", id=..., status=..., evidence=...)`)
{ledger}

## Playbooks available (call `playbook` with a name to read one)
{playbooks}

## Your job: build the deliverables
Deliverables (exact paths, exact formats):
{deliverables}

Order of work:
1. Skeleton first: within your first few steps, create every deliverable at its exact path with the right structure (sheets, headings, sections, members) and placeholder content. Push mirror files with `push`.
2. Then compute: scripts, not mental math. Fill the deliverables with real results, sources and units. Keep a calculation file or notes so each number is traceable.
3. After each constraint is checked, update its ledger row with status and evidence. Use `note` for facts you will need later.
4. Re-open every deliverable at the end and confirm it opens and matches the instruction's list.
When everything is delivered, reply without a tool call: each deliverable, its path, the key results with units, and anything unfinished.
"""

VERIFIER_SYSTEM = SYSTEM_BASE + """
You are the independent verifier (the one who stamps the work). You did not build it and you must not trust its summary: check the raw sources and the delivered files yourself with read_file, view_image and hpython. Your tools are read-only.
"""

VERIFIER = """## Task instruction
{instruction}

{briefing}

## Constraint ledger as left by the builder
{ledger}

## Deliverables expected (exact paths) and what exists
{deliverables}

## Verify, with evidence from the raw sources
Check, in this order, quoting file + page/line/cell for each finding:
(a) every hard constraint in the ledger and any the ledger missed: recompute the governing numbers yourself from the inputs and compare with the deliverable;
(b) code clause correctness: the clause cited is the one that governs, and its values are read correctly;
(c) units and unit conversions, including inside spreadsheet formulas;
(d) scope: nothing outside the requested deliverables was changed, nothing unrequested was added;
(e) completeness: each item of the instruction's deliverable list exists at the exact path, opens, and contains what was asked (sheets, sections, members, columns). A deliverable listed with status `incomplete` (for example a register missing required IDs) is a hard gap.
(f) masked failure: Where a shortcut and a full method exist (e.g. recompression-only vs full consolidation settlement, VD without lug or termination limits, flexure without deflection), compute both; if the verdicts differ, the full method governs and a pass that relies on the shortcut is a gap.
Reply without a tool call. If everything holds, reply with exactly `PASS` on the first line followed by one line of evidence per hard constraint. Otherwise reply with `GAPS` on the first line, then a numbered list; each gap names the file (and line/cell/page), what is wrong, and what would fix it. Order by severity: hard-constraint violations first.
"""

SKELETON_DIRECTIVE = """[harness directive] A quarter of the time has passed and no deliverable exists yet at:
{deliverables}
Stop all other work now. Create each deliverable at its exact path with the required structure and placeholder content (and `push` it if it lives in the mirror), confirm with `bash` that each file exists and is non-empty, then continue the build. Do not reply with a summary until this is done.
"""

NOT_DONE = """[harness] Not finished: these deliverables are missing, empty or incomplete in the task container:
{missing}
Create or push them at exactly those paths; for a register with missing IDs, add one row per missing ID (with status and evidence) rather than dropping it. Confirm with `bash`, then continue. Reply with your summary only after every deliverable exists and is complete.
"""

FIX_ROUND = """[harness] An independent verification found these gaps (fix round {round} of {max_rounds}):
{gaps}
{flips}
Fix each gap in the deliverables themselves, update the matching ledger rows with status and evidence, re-open each file to confirm, then reply with a summary of what changed.
"""

LEDGER_FLIPS = """[harness] Ledger checks were recomputed deterministically (hpython) after your last write; status changes:
{flips}
Fix each newly violated requirement in the deliverables, update its ledger row with evidence, then continue.
"""
