# Plan: port the worthwhile competitor ideas into STAMP

Date: 2026-12-14. Input: `docs/research/06-competitor-notebooks.md`. Each idea was checked against the current code before it went into this plan.

**Rule for every task:** a parallel session edits `stamp/` and `tests/`. Before touching a file, run `git status` and `git diff <file>`. Build on the uncommitted changes; do not overwrite them. `stamp/llm.py`, `stamp/tools.py`, `stamp/config.py` and `stamp/budget.py` currently have uncommitted edits.

No task adds task-specific logic. Every check below is generic: it works from the instruction text, the ledger and the files.

## Already covered (no work)

| Idea (source) | Where STAMP already does it |
|---|---|
| An empty or timed-out verifier reply must not count as PASS (pablodiegoo) | `verify.parse_verdict` returns FAIL on empty text. `verdict_from_args` returns FAIL when `passed` is set and gaps are listed, or when gaps are missing. |
| Preserve Gemini `thought_signature` (Dual-Tier) | `llm.py` keeps provider extra fields on the delta, the tool call and the function (`extra_fields`, `merged`). |
| No "[tool call]" or empty final message (VeriFlow) | `orchestrator._refresh` builds `final_message` deterministically after every node. |
| Stage-0 snapshot / world diff (pablodiegoo, Dual-Tier) | `verify.snapshot` + `world_acceptance`. |
| Deterministic pre-verify artifact gate (monya1, Dual-Tier) | `verify.acceptance` runs at skeleton, before verify and at finalize. |
| Fresh-context cold-read verifier (several) | `verify.verifier` uses a fresh history, the read-only role and a forced `report_verdict`. |
| Edit-invalidates-verification (Field Lab) | The graph runs Verify after every Fix, and nothing but the finalize fixups writes after a PASS. Task 6 covers the one remaining gap. |

## Correction to report 06

The report said Neon prices double above 200k tokens. That is wrong for the frozen Kaggle table in `stamp/pricing.py`: only `gemini-3.1-pro-preview` has a >200k tier. So compaction is not a price-cliff issue for Neon. It remains a cost lever: a smaller context means fewer cached input tokens per turn. Task 7 treats it as an ablation, not a code change.

---

## Task 1: register-ID completeness check (highest value)

**Why:** two notebooks show that missing register rows trip the hard gate even when the work is right:
- Dual-Tier, `frame-extension-method`: p = 0.913 but score 0.353, from 5 dropped rows.
- pablodiegoo: a register with 24 of 29 IDs drops from 0.893 to 0.365.

STAMP has nothing that compares the IDs it was asked to cover against the IDs it wrote.

**What:**
1. `stamp/recon.py`: extract the **required IDs** into `briefing.required_ids`. Sources:
   - the instruction text;
   - text files and spreadsheet first columns whose name or header matches `requirement|criteria|checklist|register|comment|rfi` (the files are already indexed by recon and docgraph).
   - The ID regex is `\b[A-Z]{1,4}-?\d{1,3}(?:\.\d{1,2})?[a-z]?\b`. Keep only IDs that appear in an enumerated context (table row, list item, or the first cell of a row).
   - Drop tokens that docgraph already knows as sheet numbers or code clauses (`S-201`, `NEC 310.16`) unless they sit in such a requirement file.
2. `stamp/verify.py`:
   - Add `_register_ids(session, ws, path)`. It reads the IDs from a register-like deliverable: xlsx first column or a column named `id`, csv, md table, or docx table. Reuse the parsers `_check_pulled` already uses.
   - In `acceptance`, for each deliverable whose name or header looks like a register, compute `missing = required_ids - written_ids`.
   - If `missing` is non-empty, set the item status to `incomplete` with detail `missing IDs: ...`, at most 30 listed.
   - Also check every **hard ledger row** ID against the register when the register is exported from the ledger (`Register.from_ledger`).
3. Wiring:
   - `incomplete` makes `Report.passed` false, so the listing that reaches the verifier already shows it.
   - Add one line to `prompts.VERIFIER`: "a register item marked `incomplete` is a hard gap".
   - Make `g_done_rejected` treat `incomplete` like `missing`, so the builder is sent back once. Check the edge in `stamp/graph.py`.
4. Knob: `STAMP_REGISTER_IDS=1` (default on), so the check can be ablated.

**Tests:** `tests/test_verify.py`:
- an xlsx register missing 2 of 10 IDs gives `incomplete`;
- a complete register gives `ok`;
- a sheet-number-only instruction gives no `required_ids` (no false positive);
- a register exported from the ledger with a dropped hard row gives `incomplete`.

`tests/test_recon.py`: ID extraction from a list, a table and a requirements csv.

**Done when:** the tests pass and the full suite stays green. Manual check on the `upstream/ple/eval` dev-task instructions, where they are available locally: print the `required_ids` found for each task and confirm there are no obvious false positives. Fix the regex, never by task name.

**Effort:** ~half a day.

## Task 2: repeated-tool-error breaker

**Why:** Dual-Tier halts after 3 identical tool errors. STAMP's `agent._execute` turns exceptions into `error:` results, but nothing notices a loop. The D1 wind run was 897 requests and 48 minutes, and loops like this waste exactly that kind of budget.

**What:** in `stamp/agent.py`:
- Keep a small counter keyed by `(tool name, first 80 chars of the error text)`.
- On the 3rd consecutive identical error, append a harness `user` message: "The same error has occurred 3 times: <error>. Stop retrying this call; change the approach (different tool, smaller step, or read the error source)."
- Reset the counter on any non-error result.
- On the 6th, end the current phase run the way a cut-off does (return `None`), so the orchestrator moves on.

Knob `STAMP_ERROR_BREAKER=3` (0 = off).

**Tests:** `tests/test_agent.py`, with a fake toolbox that always errors:
- the message is injected once at 3;
- the loop ends at 6;
- an interleaved success resets the count.

**Effort:** ~2 hours.

## Task 3: prompt and playbook rules (cheap, no new code paths)

**Why:** these are the domain lessons the competitors made concrete. STAMP's prompts and playbooks do not state them.

1. **Authority precedence** (monya1, PE-VeriFlow). Add to `prompts.PLAN` and the `constraint-register` playbook:
   - When documents conflict: AHJ/authority letter > addendum/bulletin > RFI response > field directive > issued-for-construction set > bid set > permit set > preliminary.
   - Within the same class, the latest date or revision wins.
   - Same date with different values: record both, mark the row `open` with the conflict in its evidence, and state the assumption in the final message.
2. **Masked failure** (Gate ledger). Add to `prompts.VERIFIER`: "Where a shortcut and a full method exist (e.g. recompression-only vs full consolidation settlement, VD without lug or termination limits, flexure without deflection), compute both; if the verdicts differ, the full method governs and a pass that relies on the shortcut is a gap." Put the same sentence in the `footing-design-and-settlement` and `lv-cable-sizing` playbooks next to their checks.
3. **Guard band** (Gate ledger, pablodiegoo). In the `constraint-register` playbook:
   - Where the task asks us to choose a design, target DCR ≤ 0.90.
   - Write any provided/required ratio ≥ 0.95 in the register evidence as "near limit", so a rounding difference cannot flip G.
4. **BOM counts round up** (Artifacts). One line in `device-takeoff.md`: package and carton counts use `ceil`, never round.

**Tests:** the existing prompt-render tests must pass. Add an assertion that `PLAN` and `VERIFIER` contain the new rules, so they are not lost in a later prompt edit. The clause index (`tools/build_clause_index.py`) must be rebuilt if playbooks change; run it and commit the regenerated index.

**Effort:** ~1–2 hours.

## Task 4: eval analysis, honest denominator + paired bootstrap

**Why:** Field Lab's importer is the right standard for D2 ablations and for the writeup:
- it keeps the full task denominator;
- an unmeasured task is not a success;
- it never mixes judges;
- paired bootstrap CIs on per-task deltas.

`tools/cost.py` now reports measured n and an unmeasured count, but there is no paired comparison between two configs.

**What:** `tools/compare.py <run_a> <run_b>`:
- joins the two runs on task id;
- reports n_common, the n only in A or only in B, and the unmeasured count per side;
- mean Δ score with a 10k-resample paired bootstrap 95% CI;
- mean Δ cost;
- a per-task table (score A, score B, Δ);
- refuses to compare when the judge model differs (read it from the run metadata `cost.py` already parses).

Output is markdown, for the writeup's ablation table. Read inputs with the same loader as `tools/cost.py`; do not write a second parser.

**Tests:** `tests/test_compare.py` with two synthetic run dirs: a known Δ, a disjoint task, an unmeasured task, and a judge mismatch that raises.

**Effort:** ~3 hours.

## Task 5: context telemetry from Harbor runs

**Why:** hisma000 showed two things. First, counting tool RPCs understates LLM calls 5.7×; the real number comes from `agent/egress.log` POSTs. Second, prefix-cache busts show up as drops in uploaded bytes. STAMP's design depends on append-only history for cache hits (spec 3.4), and no tool measures that today.

**What:** extend `tools/cost.py` with `--telemetry`, or add `tools/telemetry.py` if it would grow past ~150 lines. Per task:
- LLM POST count from `egress.log` (`kind=allowed`, `method=POST`);
- mean and max prompt tokens per call, and cache-read share;
- the number of calls above 200k;
- prefix-bust drops: request bytes falling more than 20% below the previous call outside a logged compaction;
- flags `KV_PREFIX_THRASHING` (<85% cache reuse) and `CONTEXT_OVER_200K`.

**Precondition:** no `egress.log` exists under `runs/` yet. Write the parser against the format in the Harbor 0.20 source, or against the first D2 run's output, and do not guess. If neither is available, leave this task blocked until D2 produces a run.

**Tests:** a fixture egress log cut from a real run.

**Effort:** ~3 hours once a log exists.

## Task 6: PASS goes stale after finalize edits

**Why:** pablodiegoo ties PASS to the content hash. In STAMP the only writes after a PASS are the `verify.finalize` fixups, which can build a missing zip. When that happens, `final_message` still says "Independent verification: PASS" about content the verifier never saw.

**What:**
- In `_verify`, record `sha256` and size for each deliverable through one `session.exec`. Reuse `_probe` if it can carry a hash cheaply; otherwise run one `sha256sum`.
- In `_finalize`, after the fixups, re-hash. If anything changed, set `state.verify_passed = None` and add the caveat "deliverables changed after verification (finalize fixups): <paths>".

**Tests:** in `tests/test_orchestrator.py`, a fake session where a fixup changes a deliverable. Expect the final message to have no "PASS" and to carry the caveat. Without a change, PASS is kept.

**Effort:** ~1–2 hours. Low value but cheap; do it last.

## Task 7: compaction threshold ablation (config only)

Add `configs/compact-150k.env` with `STAMP_COMPACT_AT_TOKENS=150000` and add it to the D2 queue in `docs/runbook.md`. Compare against `full.env` with Task 4's `compare.py`, on score and cost. Keep the default unchanged unless the paired CI shows the change is no worse on score and cheaper.

**Effort:** 15 minutes plus run time (the run needs the user's go-ahead, per the PROGRESS note).

## Task 8: deliverable-path regression tests from the dev set

**Why:** monya1 names 4 dev tasks whose instructions contain the dual `/filesystem/filesystem/` mirror trap: eor-review-corrections, foundation-strategy, frame-extension-method and lv-cable-sizing. D1 already found one recon path bug (fixed).

**What:**
- If `upstream/ple/eval/dev_set.yaml` or the local task dirs contain those instructions, add them as fixtures to `tests/test_recon.py` / `test_orchestrator.py::parse_deliverables`. Assert that the exact deliverable paths are parsed, with no stray inputs and no relative aliases.
- The fixtures live in tests only; harness code stays generic.

**Effort:** ~1 hour.

---

## Order and sequencing

| Order | Task | Value | Effort | Depends on |
|---|---|---|---|---|
| 1 | T1 register-ID completeness | High (avoids G=0) | ½ day | — |
| 2 | T3 prompt/playbook rules | Medium–high | 1–2 h | — |
| 3 | T2 tool-error breaker | Medium (cost) | 2 h | — |
| 4 | T8 path regression tests | Medium (guards a known failure) | 1 h | dev-task text locally |
| 5 | T4 compare.py | High for the writeup | 3 h | — |
| 6 | T6 stale PASS | Low | 1–2 h | — |
| 7 | T7 compaction ablation | Unknown until measured | 15 min + run | T4, user go-ahead |
| 8 | T5 telemetry | Medium (writeup, cache proof) | 3 h | first D2 run |

T1, T2 and T3 touch different files (`recon.py`/`verify.py`, `agent.py`, `prompts.py`/playbooks), so they can go to parallel subagents. T4 and T8 are independent of all three. After each task run the full suite; it currently stands at 557 passed and 6 skipped. Record each finished task in `docs/PROGRESS.md` under Phase 2 with its test count.

## Rejected ideas

| Idea | Reason |
|---|---|
| Monte Carlo gate fragility index (Gate ledger) | Costs runtime for a number the grader never reads. The ≥0.95 "near limit" rule in T3 gets most of the benefit. |
| `verifier_rounds` survival formula | Its inputs (q, catch rate) are guesses. STAMP already bounds fix rounds by measured round cost. |
| Regex-first dual extraction (Artifacts) | Only works on toy phrasings. STAMP reads sources through docgraph and the ledger. |
| Domain solver libraries from notebooks (AISC, NEC, Neher-McGrath) | `toolkit/engcalc` already covers these in more depth. Port only a specific formula if a D2 trajectory shows it missing. |
| MCP catalog switch at >80 tools (pablodiegoo) | STAMP already has `mcp_find`/`mcp_call`, with direct exposure only when the catalog is ≤40k chars. |
| Hard 600k-token / 64-turn budgets (Field Lab) | STAMP budgets by time share and phase. A turn cap would cut long build phases short on world tasks. |
| Pint + sympy `eval` units (Physics-First) | `engcalc.units` already wraps units, and the eval approach is unsafe. |
