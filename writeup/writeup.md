Commit: `<40-character SHA of the submission commit; pending>` · Repo: https://github.com/OzairKhanBro/Google-kaggle-PLE · Stage 2 model: `google-cloud/gemini-4-neon`

# STAMP: check the engineering deliverable before you sign it

**Status.** This writeup describes the harness and its first dev trajectory. It does not yet include dev-set scores from a Google-sponsored model. No local route to those models was available, so `artifacts/` and the scored sections below are pending a 12-task run on `gemini-4-neon`. Every number reported here was measured. Anything not yet measured is marked pending.

A licensed engineer stamps a drawing only after checking it against the governing documents. STAMP is built around that check. A builder model produces the deliverable. A constraint ledger records what the project documents require. A fresh-context verifier then reads the delivered files against that ledger before the harness says `done`.

## 1. Insight and failure analysis

**The idea.** PLE tasks fail less because of hard calculations than because of missed requirements. Examples are a superseded clause, an adjusted ambient temperature in the design criteria, or a fifth file the ZIP was supposed to contain. STAMP makes requirements explicit objects:

- **Recon** (no model call) mirrors the task tree into the harness workspace. It builds a document graph (files, pages, sheets, clauses) and parses the instruction for deliverable paths. It also probes Python, packages, architecture and MCP tools.
- **Ledger.** Each requirement is a row with its source location, a check (a rerunnable Python snippet where possible), evidence and the deliverable it affects. A deterministic recompute runs every check after each build phase. A check that flips to *violated* sends the builder a targeted message.
- **Verifier.** A fresh context sees only the briefing, the ledger slice and the delivered files. It returns concrete gaps. A fix round starts only if the remaining budget covers one, estimated from the previous round.
- **Acceptance gate.** Before `done`, the harness checks deterministically that every deliverable exists, opens, and has the expected members or contents.

**First trajectory: a failure in the harness, not the model.** We ran `wind-diaphragm-shear` end to end with hosted `gemma4:31b` as both agent and judge. It scored **0.0**. The infrastructure held: the egress proxy stayed up through the 2 h 25 min trial and two fix rounds. The trajectory showed the cause:

1. *Compaction thrash.* The harness looked up context windows by model name and gave every `gemma4:*` model the 32k default of a local Ollama install. Both compaction thresholds therefore sat near 16k tokens, below the system prompt plus briefing. The history was summarised after about every third model call: 442 of the 1,811 calls were summaries, and they wrote 68% of all output tokens. The builder read the wind-tunnel Cp table and then lost it at once. It wrote workbooks with headers only, a calculation PDF containing only a table of contents, and a register with no requirement family. The grader computed infinite cost and an absurd deflection of 146,038 in.
2. *The verifier worked, and it didn't help.* Both fix rounds received accurate gap lists, such as "lateral_schedule.xlsx: all worksheets empty except headers" and "constraint_register.xlsx: Register sheet is empty". Each repair started from a summary that no longer held the data it needed.
3. *Recon listed an input as a deliverable.* The instruction said "read `task.md` there first; write your deliverable to …/output/submission.zip". The parser listed `task.md` and a relative alias of the ZIP as deliverables, so the agent wrote stray files at the workdir root.

**Fixes, with regression tests.** Compaction thresholds now follow the window the endpoint reports: 262,144 tokens for hosted Gemma 4, 32,768 for local hosts, or an explicit `STAMP_CONTEXT_WINDOW`. Recon treats bare names under a task directory the instruction names as inputs, and drops relative aliases of absolute deliverables. Two cosmetic issues found on the same trajectory were also fixed. The serve container had no fonts, which caused 762 ezdxf warnings and DXF text with no glyphs; the toolkit now falls back to the DejaVu fonts bundled with matplotlib. The cost rollup also counted tasks that never ran as zeros.

**Lesson.** Verification pays off only when the builder can keep enough state to act on it. A self-checking loop multiplies whatever context discipline the harness has, good or bad. We now treat the context budget as a first-class constraint and size it per endpoint, not per model name.

*Pending:* paired ablations on the 12-task subset in `configs/d2-subset.txt` (baseline → recon → document graph → ledger → verify → full), with failure classes per discipline.

## 2. Engineering reasoning

STAMP gives the model the tools a practising engineer reaches for first, not a generic code sandbox:

- **`engcalc` (31 modules).** Structural, geotechnical, electrical, mechanical, hydraulics, energy and life-cycle-cost calculations. Every public function cites its standard and clause in the docstring: ASCE 7-22, NEC 2023, ACI 318-19, AISC 360-22, ASHRAE 90.1-2022, IEEE 1584-2018.
- **A clause index (195 rows)** is generated from those docstrings and from 19 discipline playbooks. A `clause_find` tool maps a topic to the clause, the function that implements it and the playbook that explains it. The planner asks for one clause decision per turn, with evidence.
- **Playbooks** spell out each workflow, the quantities to compute, common agent errors and a verifier checklist. Examples are LV cable sizing, lateral load path, spillway hydraulics, MEP routing to IFC, and fire CFD review.
- **Geometry.** Solid bodies come from the Sculta kernel (`sculta-3d` v0.4.7). It evaluates scripts with a strict manifold check, exports OBJ, and the harness writes `IfcTriangulatedFaceSet` bodies through ifcopenshell. Sculta is GPL-3.0 and is never committed: `install.sh` downloads it, pinned by sha256, and the harness runs it only as a separate process.

*Pending:* a step-by-step case study comparing an agent trajectory with an engineer's workflow on `lv-cable-sizing`. The checklist is in `writeup/case-study.md`. It needs a scored trajectory from the Neon run.

## 3. Cross-model performance

| Model (role) | Tasks | Runs | Mean score | Unmeasured | Judge |
| --- | --- | --- | --- | --- | --- |
| hosted `gemma4:31b` (agent; harness before D1 fixes) | 1 (wind) | 1 | 0.0 | 2 stopped by hand | hosted `gemma4:31b` |
| `gemini-4-neon` (Stage 2 target) | 12 | — | pending | — | pending |

The single gemma result measures the harness bug described above, not the model, and should not be compared across models.

## 4. Efficiency and scaling

Measured on the D1 trajectory: 26.7M input tokens (16.1M cached) and 2.0M output tokens across 1,811 calls in 2 h 25 min. At Kaggle's Neon prices that is about **$64**; at Hydrogen prices about $32. About two thirds of the output tokens were compaction summaries caused by the bug, so this is not an estimate for a task of this size. Budget controls built into the harness:

- A one-hour soft limit on which all phases are planned, far below the six-hour task limit. If a deliverable is still missing or unfinished then, the run is extended once, by ten minutes.
- Read-only tool calls of one reply run in parallel. Calls that write stay in order.
- A soft cost limit, after which no new round starts.
- A fix round starts only when the remaining budget covers its estimated cost.
- Verification runs in a fresh, short context, not the builder's long one.
- Recon and the document graph cost no model tokens.

*Pending:* figure 2, score against cost per configuration with its Pareto line.

## 5. Architecture and reproducibility

Figure 1 (`writeup/figures/fig1_architecture.svg`) is generated from the orchestrator's runtime state graph, so it can't drift from the code. Each edge carries its guard and the environment switch that disables it in an ablation. Every knob is a `STAMP_*` environment variable, and ablation configurations differ only in those variables.

Verified locally:

- **Unit tests:** 651 pass. The suite needs no network: a fake model stream and a fake evaluator play the PLE WebSocket protocol.
- **Local kit check:** passed build (278 s, 641 MiB bundle), model, listen, smoke, MCP and cancel stages.
- **Dev runs:** the D1 run used dataset revision `9ca4de831267`.

To reproduce: `bash tools/setup_env.sh`, `.venv/bin/python -m pytest`, then `tools/ablate.py --config full --tasks "$(grep -v '^#' configs/d2-subset.txt | paste -sd, -)" --model google-cloud/gemini-4-neon` with a local model proxy (`docs/runbook.md`).

**Dev setup disclosure.** Agent and judge for the only dev trajectory: hosted `gemma4:31b` through an OpenAI-compatible endpoint. No Google-sponsored model has been run yet. `submission.yaml` targets `google-cloud/gemini-4-neon` for Stage 2.
