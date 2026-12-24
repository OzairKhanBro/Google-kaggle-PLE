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
2. Compute with code, not by hand: every number in a deliverable comes from a script or spreadsheet formula you ran. Keep units explicit in variable names (V_kN, L_ft) and check them. Prefer `hpython` (full engineering stack, harness side) for calculations and document parsing; use `python`/`bash` in the task container for things that must run there. The same absolute paths work in all of them.
3. Deliverables go exactly at the paths and in the formats the instruction names:
{deliverables}
A file that exists in the right format earns points; a perfect calculation that was never written earns nothing. Write a complete first version early, then improve it.
4. Hard constraints (code limits, capacities, clearances, budgets, required sections) are pass/fail. Track each one; a design that violates one is a failed design.
5. Watch the clock: every tool result ends with `[time left: Nm]`. Leave time to re-open each deliverable and check it. Stop using tools and reply with your summary when asked to wrap up.
6. Change only what the task asks for. Do not edit other files, do not create extra deliverables, and never touch tests, reference or grader directories.
7. Use only these tools; there are no provider-hosted tools. Put independent reads and searches (read_file, view_image, doc_find, clause_find, playbook, MCP reads) in one reply: they run in parallel. Calls that write or run scripts go one after another, in order.
"""

PLANNER = """## Task instruction
{instruction}

{briefing}

## Playbooks available (call `playbook` with a name to read one)
{playbooks}

## Your job now: plan, do not build
You are the planner and you have about {minutes} minutes. Read the instruction and the governing source documents (read_file, view_image, mcp_find, mcp_read), several per reply. Then:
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
1. Skeleton first: within your first few steps, create every deliverable at its exact path with the right structure (sheets, headings, sections, members). Header-only sheets, empty value columns and TBD text are rejected as unfinished later, so replace all of it: a reasoned estimate marked as such beats an empty cell.
   Working calls: a workbook with a template: `wb = openpyxl.load_workbook(template)`, fill the cells, `wb.save(path)`. DXF: `doc = ezdxf.new("R2010"); doc.layers.add("L"); msp = doc.modelspace(); msp.add_lwpolyline(points, close=True, dxfattribs={{"layer": "L"}}); msp.add_text("T", height=2, dxfattribs={{"layer": "L"}}).set_placement((x, y)); doc.saveas(path)`. Zip from inside the folder so names stay short: `cd folder && zip x.zip a b`.
   Keep each call under about 150 lines: write a long file in parts (`append`), or one script per deliverable. A call that is cut off is lost whole.
2. Then compute: scripts, not mental math. Fill the deliverables with real results, sources and units. Keep a calculation file or notes so each number is traceable.
3. After each constraint is checked, update its ledger row with status and evidence. Use `note` for facts you will need later.
4. Re-open every deliverable at the end and confirm it opens and matches the instruction's list.
When everything is delivered, reply without a tool call: each deliverable, its path, the key results with units, and anything unfinished.
"""

VERIFIER_SYSTEM = SYSTEM_BASE + """
You are the independent verifier (the one who stamps the work). You did not build it and you must not trust its summary: check the raw sources and the delivered files yourself with read_file, view_image and hpython. Your tools are read-only; `pull` copies a delivered file into the mirror for hpython, and `mcp_read` shows app state.
"""

VERIFIER = """## Task instruction
{instruction}

{briefing}

## Hard constraints in the ledger, with the builder's claims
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

SKELETON_DIRECTIVE = """[harness directive] Much of the time has passed and these deliverables do not all exist yet:
{deliverables}
Stop all other work now. Create each deliverable at its exact path with the required structure and placeholder content, confirm with `bash` that each file exists and is non-empty, then continue the build. Do not reply with a summary until this is done.
"""

READS_OFF = """[harness] Reading is switched off until you write. Use what you already have: create the deliverables now with `write_file` or `python`, with the values you know and estimates marked as such for the rest. Reading works again after that."""

BUILD_TIME_UP = """[harness] The time for building is over and every deliverable exists. Start nothing new: reply now with your summary (each deliverable, its path, the key results with units, anything unfinished). An independent verification follows.
"""

NOT_DONE = """[harness] Not finished: these deliverables are missing, empty, incomplete or still placeholders in the task container:
{missing}
Create or push them at exactly those paths; for a register with missing IDs, add one row per missing ID (with status and evidence) rather than dropping it. Confirm with `bash`, then continue. Reply with your summary only after every deliverable exists and is complete.
"""

FIX_ROUND = """[harness] An independent verification found these gaps (fix round {round} of {max_rounds}):
{gaps}
{flips}
Fix each gap in the deliverables themselves, update the matching ledger rows with status and evidence, and re-open each file to confirm. Then reply with the complete final summary, which replaces your earlier one: every deliverable and its path, all key results with units, the assumptions, and anything unfinished.
"""

LEDGER_FLIPS = """[harness] Ledger checks were recomputed deterministically (hpython) after your last write; status changes:
{flips}
Fix each newly violated requirement in the deliverables, update its ledger row with evidence, then continue.
"""

GRACE = """[harness] The planned time is over, but these deliverables are not finished:
{missing}
You have one extension of about {minutes} minutes. Work only on these files: write the best complete version you can from what you already know, state open assumptions in them, confirm with `bash` that they exist, then reply with your full summary.
"""

COST_LIMIT = """[harness] The cost budget for this task is used up. Start no new analysis: finish and check the deliverables with what you have, then reply with your full summary.
"""

_TIME_UP = "[time is nearly up: about {secs} s left. Tools are off now. "
PLANNER_WRAP_UP = _TIME_UP + """Reply with `plan.md` from what you have read so far; it is the only thing the builder gets from you, so write instructions for the builder, not a report on yourself.
First, one line for each requirement and limit you know from the instruction and the sources, in exactly this form (hard = pass/fail):
R1 | hard | requirement with its number and unit | file, page or clause
Then, briefly: the approach, the quantities to compute, the source files still to read with their full paths, the exact deliverables, and the order of work.]"""
VERIFIER_WRAP_UP = _TIME_UP + """Give your verdict from what you have checked: `PASS` or `GAPS` on the first line, then the numbered list of gaps (file, what is wrong, what would fix it). Name every hard constraint you could not check as a gap.]"""
READER_WRAP_UP = _TIME_UP + "Answer the question from what you have read, with values, units and locations, and say which files you did not get to.]"

READER = """You are a document reader for an engineering team. Answer one question from the files listed, reading them with your tools. Reply without a tool call, in at most 250 words: the facts that answer it, each with its value, unit and location (file, page or sheet, clause or cell), quoted exactly where the wording matters. Mention superseded or conflicting values you see. Say "not found" for anything the files do not contain; never guess.

Files:
{paths}

Question: {question}
"""
