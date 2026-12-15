# Competitor notebooks: top 11 by votes (snapshot 2026-12-14)

Source: https://www.kaggle.com/competitions/physical-engineerings-last-exam/code (sorted by votes).
Each notebook's rendered output was downloaded and read in full. Numbers are as the notebooks report them; none were re-run.

## TL;DR

- **No public notebook reports a measured PLE score for its own harness**, with one exception: Dual-Tier reports 0.334 mean on 15 dev tasks with Gemini 3.8 Flash. Every other "result" is one of three things: the official starter baseline (Opus 5.5 Pi, 0.491 on 29 dev tasks), a synthetic demo, or simulated numbers (Code-Gated).
- **The shared themes are already in STAMP.** These include the 0.40 hard-gate cliff, register-ID completeness, superseded addenda, a deterministic pre-finish artifact gate, a cold-read verifier, append-only context for prefix caching and the dual `/filesystem/*/output` mirror trap.
- **The ideas STAMP lacks are listed in the final section.** Most can be done in an hour or less: SHA-bound PASS, edit-invalidates-verification, masked-failure (naive vs full method) checks, egress-log telemetry diagnostics, authority-precedence ordering and an MCP tool-catalog budget.

## Comparison table

| # | Notebook (author, votes) | Type | Real agent loop? | Verification | Context strategy | Model | Own measured score |
|---|---|---|---|---|---|---|---|
| 1 | Starter Notebook: covariate shift, 0.40 cliff, cold-read harness (pablodiegoo, 88) | Analysis + hardened starter | Yes (patched official starter) | Cold-read verifier, PASS only if the reply is exactly "PASS" and the container SHA is unchanged; format gates; register atomicity | Stage-0 snapshot, append-only, catalog switch at >80 MCP tools | Opus 5.5 default, all 11 | None (unit/loopback tests only) |
| 2 | Code-Gated Agent Harness (avikdas567, 49) | Paper-style writeup | **No, stub** (`execute_task` returns `hard_gate_pass: 1`) | Proposed G=1 audit loop | n/a | Opus 5.5 (never called) | **Simulated with `np.random`**; inconsistent |
| 3 | PELE Dev Set Audit + Deterministic Verifiers (monya1, 28) | Contract audit + drop-in gate | Wraps Field Lab's loop | Zero-token pre-finish hook on `ToolRouter.execute`; raises so the agent repairs | n/a | None | 13/13 synthetic faults blocked, 0/5 false positives |
| 4 | PLE-Bench: Context Engineering (hisma000, 19) | Telemetry audit of 22 Harbor runs | No (analyzes someone's runs) | n/a | Thesis: compact at 100–160k into a 4-block state ledger, keep the prefix stable | Unnamed | None (cost simulation only) |
| 5 | Empirical Dual-Tier Harness (vishalverma28, 12) | Harness writeup (private repo) | Yes: plan → worker → deterministic pre-audit → PE auditor → ≤2 fixes | Snapshot diff + format checks, then LLM auditor | Watermark compaction at 150k, byte-identical prefix | Gemini 3.8 Flash (claims Argon) | **0.334 mean on 15 dev** (2 MEP timeouts at 0) |
| 6 | PLE Field Lab: Agent Harness Starter (kalidenaiarys, 11) | Offline starter kit + analysis tools | Yes (small) | `finish` rejected if the check is stale (revision counter); evidence ledger with locator | Lazy MCP discovery, shortened old tool results | Gemini 3.8 Flash (not run) | None (25 unit tests, 6/6 injected faults) |
| 7 | IDA Agent (imheroeskiller, 7) | Concept + toy demos | No | `check_report` reopens and checks the saved artifact | Head+tail clipping with re-read hint | GPT-OSS 20B locally | 0.00 on one dev task |
| 8 | Gate ledger (chaitanyajamble, 6) | Deterministic gate library | No | DCR per gate, masked-failure flag, Monte Carlo fragility (GFI) | n/a | None | None |
| 9 | PE-VeriFlow Hard-Gate Harness (robinamirbahar, 5) | Showcase (repo not shown) | Not shown | 3 gates: authority precedence, physics solvers, cold-read H1–H10 | n/a | Routing matrix for 8 models | Synthetic demo only (0 → 1) |
| 10 | Verifiable Physics-First Harness (opossoporr, 4) | Skeleton | No | Source-file must exist; pint units | n/a | Gemini 4 Neon (named) | None |
| 11 | Artifacts (chaitanyajamble, 4) | Gate ledger + artifact factory | No (toy LLM extraction) | Hashed manifest, zero-byte guard | n/a | gpt-4o-mini (disabled) | None |

**Reference numbers quoted across notebooks:**
- Official starter (Opus 5.5, Pi): 0.491 mean on 29 dev tasks, median 0.516, 84 mean steps, 4 zeros.
- Domain means: Civil 0.617, Elec 0.482, Mech 0.448, Struct 0.305.
- Public leaderboard on hidden-56: Neon 52.5% (hermes), Neon 51.9% at $10.71 (claude-code), Opus 48.6% at $14.87, Flash 0.282 at $3.21.
- Stage-2 floor 0.138. Mechanical + Electrical is 73.2% of the hidden set (41/56), against a lower share in dev.

---

## Per-notebook reports

### 1. Physical Engineerings Last Exam: Starter Notebook (pablodiegoo, 88 votes)
- **What it is:** The most thorough public notebook. It analyzes why the official starter fails and ships a hardened exportable starter, `veriflow-ple-starter`.
- **Architecture:**
  - Loop: WebSocket `serve.py` + `taskbridge.py`, tested over loopback. Up to `MAX_NUDGES=3` continuation nudges on `finish_reason=length` or an aborted placeholder reply. Retries on 408/409/429/5xx.
  - MCP: Streamable-HTTP client with `Mcp-Session-Id`. Above 80 tools it switches to `search_mcp_tools` + `call_mcp_tool`, keeping up to 50 direct slots in domain-priority order.
  - Verification: a cold-read verifier gets 330 + 30 min. PASS counts only if the reply is exactly "PASS" **and** the pre/post container SHA-256 digests match. This fixes an upstream bug where an empty timeout reply counted as PASS.
  - Format gates: stub `.docx` (<20 chars), `#REF!` in xlsx, empty Git blobs.
  - Register atomicity: `MAX_NUMS=8`, `MAX_ROWS=150`, ≤40% empty hard values. A DCR ≥ 0.95 is flagged as razor-edge.
  - Context: Stage-0 `(size, mtime_ns)` snapshot so inherited defects are not blamed on the agent. Append-only KV-safe checkpoints. `_can_start_model_request` holds a wall-clock reserve. `_sanitize_kwargs()` strips per-model disallowed params.
  - Verifier library: AISC LRFD beam, NEC feeder, Terzaghi settlement, hydronic LCC NPV, Neher-McGrath duct bank, 3D tray AABB clash, and an AST-safe claim re-derivation audit.
- **Results:**
  - Quotes the starter's 0.4912 dev mean, with 10/15 check tasks below 0.40.
  - Telemetry: 1,576 LLM POSTs against 9,018 RPCs; 17/22 tasks above 200k tokens.
  - **No score for its own harness.**
- **Steal:**
  - Treat the 0.40 cliff as the main lever: one G=0 turns 0.98 into 0.38.
  - A register with 24 of 29 IDs drops from 0.893 to 0.365.
  - SHA-bound PASS.
  - Stage-0 snapshot.
  - A LiteLLM `max_budget` without a database is a silent no-op, so a cost guard has to work some other way.
- **Weak:** Diffuse (16 sections). Fixes are validated against stubs only, and there is no end-to-end score.

### 2. Code-Gated Agent Harness for Physical Engineering (avikdas567, 49 votes)
- **What it is:** A paper-style writeup proposing three stages: a revision-graph parser, closed-form solvers (`StructuralBeamSolver`, `ElectricalFeederSolver`, `MechanicalHydraulicSolver`, `CivilEarthworkSolver`) and a G=1 audit loop.
- **Reality:**
  - `harness.py` is a stub: `execute_task` returns the hard-coded `{"hard_gate_pass": 1}`.
  - `serve.py` is a toy TCP server.
  - There is no LLM loop.
- **Results:**
  - Produced by `simulate_harness_evaluation()` with `np.random(seed=42)`.
  - The numbers contradict each other: Opus is 74.8 in the abstract and 87.66 in the conclusion.
  - **Treat them as fabricated.**
- **Steal:** Only the failure taxonomy (superseded addenda, unit drift, 3D clash blindness, no pre-submit audit) and the solver checklists.
- **Weak:** Everything else. It is the second-most-voted notebook despite having no working code.

### 3. PELE Dev Set Audit and Deterministic Verifiers (monya1, 28 votes)
- **What it is:** An audit of the 29 dev deliverable contracts, plus a drop-in pre-finish gate for the Field Lab harness (`pele_verifiers.py`, stdlib only).
- **Architecture:**
  - It wraps `ToolRouter.execute`. On a failure it raises `ValueError`, so the agent sees `hard_failures` and repairs the artifact. A pass costs 0 tokens.
  - `resolve_authority`: AHJ letter > Addendum > RFI > Field directive > IFC > Bid > Permit > Preliminary.
  - `audit_unit_consistency`: catches 1000× errors.
  - `audit_deliverable_artifact`: checks `.py` AST, IFC header, zip CRC, CSV NaN and JSON validity.
  - Also: `check_dual_filesystem_mirror`, `check_dc_ratio`, `check_nec_voltage_drop`, `check_bom_rollup`.
- **Results:**
  - 15/29 dev tasks are strict-path (`final_message: false`) and 14/29 are rubric (`final_message: true`).
  - 4 tasks have the `/filesystem/filesystem/` mirror trap: eor-review-corrections, foundation-strategy, frame-extension-method and lv-cable-sizing.
  - Of the 15 strict tasks, 12 are zip, 2 `.py` and 1 `.ifc`.
  - 13/13 synthetic faults blocked.
  - One avoided G=0 is worth +0.0107 mean.
- **Steal:**
  - Use the `final_message` flag to classify grader mode (checks vs rubric).
  - The authority-precedence order.
  - The 4 named mirror-trap tasks.
- **Weak:** Format and arithmetic checks only, with no domain reading. The fault suite is self-authored. No end-to-end gain is shown.

### 4. PLE-Bench: Context Engineering for Agent Harnesses (hisma000, 19 votes)
- **What it is:** A telemetry audit of 22 completed Harbor runs, plus a reusable profiler. It is not a solver.
- **Findings:**
  - 1,576 POSTs (71.6 turns/task); 353M input tokens, 87.4% cached; mean prompt 224k tokens.
  - 17/22 tasks average above 200k, where prices double.
  - **Zero compactions fired under a 450k cap.**
  - Simulated cost: $301 at a 450k cap against $108 at a 140k cap with 95% reuse (−64%).
- **Proposes:** Compact at 100–160k into four blocks: verified numeric ledger, evidence coverage map, active constraints, and deliverable state with next actions.
- **Tools:**
  - Count real LLM POSTs from `agent/egress.log` (`kind=="allowed"`, `method=="POST"`); `serve_requests` understates them 5.7×.
  - `detect_prefix_bust_drops` finds downward drops in `bytes_up`.
  - `diagnose_task_harness` raises the flags `CONTEXT_BLOAT_OVER_200K`, `KV_PREFIX_THRASHING` (<85% reuse) and `SAWTOOTH_HISTORY_MUTATION`.
- **Weak:** No accuracy data. Savings are simulated, and the token counts are byte-scaled estimates.
- **Relevant to STAMP:** our defaults are `COMPACT_AT_TOKENS=180k` and `HARD_COMPACT_AT=400k`. *Correction:* the frozen Kaggle price table has no >200k tier for Neon; only gemini-3.1-pro-preview has one. So lower compaction is only a cached-token cost lever, to measure as an ablation.

### 5. Empirical Dual-Tier Agent Harness for Google PLE (vishalverma28, 12 votes)
- **What it is:** The only writeup with **real measured dev scores**. The code is in a private repo at commit b81b4f6.
- **Architecture:** A 4-stage state machine, the closest to STAMP.
  - Stage 0: workspace snapshot + `MCPRegistry` (≤128 tools / 40 KB).
  - Stage 1: read-only planner (420 s) that must abstain when inputs are missing.
  - Stage 2: worker (5,400 s) with read/edit/write/bash and a 3-strike loop breaker for repeated tool errors.
  - Stage 3: deterministic pre-audit (snapshot diff, zero-byte files, CSV, NaN, IFC header, docx/xlsx schema), then a PE auditor (420 s), then ≤2 fix rounds (900 s each).
  - Context: watermark compaction at 150k with a byte-identical prefix. It preserves Gemini `thought_signature` and Claude thinking blocks.
- **Results (Gemini 3.8 Flash):**
  - 15 tasks, mean 0.334; 0.386 excluding the two MEP-routing timeouts (202 min each, scored 0).
  - Best: data-center-site-model 1.0, landscape-sheet-revision 0.883.
  - Worst: division-26-specifications 0.073.
  - frame-extension-method lost G from 5 dropped register rows: p = 0.913 but score 0.353.
- **Steal:**
  - Assert that the required register IDs are a subset of the written IDs.
  - A 3-strike tool-error breaker.
  - Preserve `thought_signature` (Gemini 4 needs it on multi-turn tool calls).
  - Do not assume the nominal seed origin; extract portal coordinates from the source files.
  - Run an AABB clash check before finishing.
- **Weak:** Private code. The fixes are untested on the tasks that motivated them. MEP-routing timeouts are unsolved. No cost figures or ablations.

### 6. PLE Field Lab | Agent Harness Starter (kalidenaiarys, 11 votes)
- **What it is:** An offline, honest starter kit: 19 SHA-checked files, official taskbridge plus its own `harness.py` and an analysis toolkit. It makes no accuracy claims.
- **Architecture:**
  - Tools: `shell`, `read_text`, `write_text`, `checkpoint`, `verify`, `discover`, `describe`, `call_mcp`, `verify_mcp`, `finish`.
  - The `State` dataclass keeps `revision` and `checked_revision`. Every mutation invalidates the last check, and **`finish` is rejected while the check is stale** or a declared path is missing.
  - When a budget is hit it returns "INCOMPLETE / not certified".
  - `checkpoint` writes an evidence ledger (value, unit, source, locator, assumption).
  - Budgets: 64 turns, 600k tokens.
- **Analysis tools:**
  - A `results.json` importer that keeps the full 29-task denominator and treats `measured=False` as a failure.
  - A paired bootstrap and a tokens-vs-score Pareto plot.
  - A failure taxonomy: `source_or_revision`, `units_or_arithmetic`, `missing_deliverable`, `premature_stop`.
- **Steal:** Edit-invalidates-verification, the importer's honest-denominator rules, and the paired bootstrap for ablations.
- **Weak:** The model writes its own verification. No PDF, vision or CAD. No scores.

### 7. IDA Agent: Autonomous Engineering Harness (imheroeskiller, 7 votes)
- **What it is:** A concept notebook with toy demos. It says plainly that it is not a result.
- **Demos:**
  - `check_report`: reopens the saved JSON and checks type, unit, finiteness and tolerance.
  - `shorten_output`: keeps 2/3 head and 1/3 tail and inserts "[Skipped N chars; read again]".
  - `can_start_request(reserve=65s)`: a quota admission check.
- **Results:** 0.00 on one dev task with GPT-OSS 20B, and one ungraded rerun.
- **Steal:** Little that STAMP lacks; the quota-reserve admission gate is the only new idea.

### 8. Gate ledger (chaitanyajamble, 6 votes)
- **What it is:** A pure-Python gate library with 5 toy kernels: beam, conductor, pad, pipe and revision resolver. No LLM.
- **Ideas:**
  - The `Gate` dataclass carries `dcr`, `passed` and **`masked_failure`**, raised when the shortcut method passes but the full method fails. Example: a clay pad gives Cr-only 25.7 mm against the full method's 82.1 mm, with a 25 mm limit.
  - `fragility()`: a 400-trial Monte Carlo over input tolerances, giving the Gate Fragility Index.
  - `verifier_rounds(q, k, catch, target)`: a survival formula for how many verify rounds are needed (3 rounds at q = 0.91, k = 9).
  - `cold_read_brief()`: tells the verifier to also run the naive method and report flips.
  - Designs are picked under a 0.90 guard band.
- **Steal:** Masked-failure checks (run naive and full methods side by side), the guard band, and `ceil` for BOM counts.
- **Weak:** Toy tables, no PLE integration, no score.

### 9. PE-VeriFlow Hard-Gate Agent Harness PLE (robinamirbahar, 5 votes)
- **What it is:** A showcase of a 3-gate harness on a synthetic campus corpus with traps. The real `harness.py` is in a separate repo and is not shown.
- **Gates:**
  1. Authority and revision precedence.
  2. Physics: (2A) Neher-McGrath duct-bank thermal (perimeter-first, empty core ducts); (2B) voltage-drop budgets propagated from leaves to feeders, `min(3.0, 5.0 − se_vd − worst_leaf)`.
  3. Cold-read auditor with H1–H10 checks on a deterministic zip (1980 timestamps). `audit_bundle` catches a "[tool call]" final message, `#REF!` and truncated DXF/IFC.
- **Results:**
  - Demo: 0.000 → 1.000 on its own synthetic task, scored by its own evaluator.
  - Restates starter telemetry: 0.491 mean, Struct 0.305.
  - Cites the paper's failure split: 70.4% invalid deliverable, 25.3% early stop, 4.3% crash.
- **Steal:** Treat a "[tool call]" or empty final message as a defect. Leaf-up VD budgeting. A deterministic zip.
- **Weak:** The demo is rigged; the harness is a hand-coded solver for that one task. No real run.

### 10. Verifiable Physics-First Engineering Harness (opossoporr, 4 votes)
- **What it is:** A minimal skeleton: `submission.yaml` (Neon, `max_steps: 25`) plus `harness.py`. Only stage 1 (a file listing) is wired up.
- **Ideas:** Pint + sympy unit-typed evaluation. A clause or parameter is rejected unless its source file exists.
- **Weak:** No LLM loop, no output, an `eval` hack, and 25 steps against the starter's 84 mean steps. Nothing to steal beyond pint.

### 11. Artifacts (chaitanyajamble, 4 votes)
- **What it is:** Gate ledger plus a GPU Monte Carlo backend (2M trials) and an "artifact factory" over 5 demo tasks.
- **Ideas:**
  - Dual extraction: regex wins, the LLM only fills gaps, out-of-range values are rejected, and conflicts are logged.
  - The LLM memo is limited to "use only the numbers given".
  - `manifest.json` stores a SHA-256 per file, with a zero-byte guard.
  - A `verifier_brief.txt` is written next to every answer.
- **Weak:** The LLM path is never exercised (gpt-4o-mini, disabled). Toy tasks. No PLE integration.

---

## STAMP vs the field

| Capability | STAMP | Best public equivalent |
|---|---|---|
| Phase state machine with time shares | Yes: `orchestrator.GRAPH`, guards per edge | Dual-Tier (fixed per-stage caps) |
| Deterministic deliverable gate | Yes (`verify.acceptance`, at skeleton, pre-verify and finalize) | monya1 hook, pablodiegoo gates |
| Requirement ledger with source file/page/clause | Yes (single `Requirement` schema + `doc_neighbors` citations) | Field Lab `checkpoint` (value, unit, source, locator) |
| Ledger recompute (python checks re-run on push) | Yes | None |
| Fresh-context verifier with forced JSON verdict | Yes (`report_verdict`) | pablodiegoo cold-read (exact "PASS" + SHA) |
| Document graph / clause index / vision | Yes (`doc_find`, `doc_neighbors`, `clause_find`, `view_image`) | **None**: nobody else reads drawings or tiles PDFs |
| Engineering toolkit + playbooks, 3D kernel | Yes (engcalc, Sculta, IFC/DXF, playbooks) | Closed-form snippets only (pablodiegoo, Gate ledger) |
| World-task snapshot-diff acceptance | Yes | Dual-Tier, pablodiegoo Stage-0 snapshot |
| Skeleton gate / never-stop-early | Yes | Field Lab (partial "INCOMPLETE") |
| Compaction | 180k soft / 400k hard | Dual-Tier 150k; hisma000 argues for 100–160k |
| **Measured dev score** | **None yet** (D1 wind run scored 0.0 before the fixes; D2 queued) | Dual-Tier 0.334 (Flash), starter 0.491 (Opus) |

**Where STAMP stands:** STAMP has the deepest architecture of any public entry. It is the only one with a document graph, vision on drawings, a 3D kernel, deterministic ledger recompute and a state-graph orchestrator with ablation knobs. The weak spot is the same one the whole field has: **no measured score**. One honest dev run on Neon would put STAMP ahead of every public notebook on evidence as well as design.

## Ideas worth porting into STAMP (by value / effort)

1. **Register-ID completeness assert** (Dual-Tier, pablodiegoo). Make the acceptance gate fail when the set of required requirement IDs is not a subset of the IDs written to the register. Two notebooks show this single miss costs about 0.5 points per task. Check whether `verify.acceptance` already does this.
2. **SHA-bound verifier PASS** (pablodiegoo). Hash the deliverables at Verify start and re-hash at Finalize. If the builder edited them after PASS, the PASS becomes stale. Also treat an empty or timed-out verifier reply as FAIL, never PASS.
3. **Edit-invalidates-verification** (Field Lab). After a Verify PASS, any `write_file`/`push` to a deliverable path should drop the PASS and force a recheck or a deterministic gate.
4. **Compaction threshold as an ablation** (hisma000). *Correction:* Neon has no >200k price tier in the frozen table, so this is only a cached-token cost lever. Measure 150k against 180k, and measure prefix-cache reuse with the `egress.log` POST counter and the `bytes_up` drop detector.
5. **Masked-failure prompts** (Gate ledger). Add to the verifier/playbooks: "compute the naive and full method; if the verdict flips, the full method governs." The clay Cr-only vs Cc case and lug-capped VD are concrete examples.
6. **Authority precedence** (monya1): AHJ letter > Addendum > RFI > Field directive > IFC > Bid > Permit > Preliminary. Put it in the plan prompt and as `doc_neighbors` tie-breaking.
7. **Empty or "[tool call]" final message is a defect** (VeriFlow). Assert this in Finalize for rubric tasks.
8. **3-strike repeated-tool-error breaker** (Dual-Tier) and Gemini `thought_signature` preservation. Check `llm.py`.
9. **Guard band**: design to DCR ≤ 0.90 and flag razor-edge ≥ 0.95 (Gate ledger, pablodiegoo). Put it in the playbooks.
10. **Mirror-trap task list** (monya1): eor-review-corrections, foundation-strategy, frame-extension-method and lv-cable-sizing. Use them as regression tests for the recon deliverable-path parser (this is not task-specific logic in the harness).
11. **Dev-to-hidden shift**: Mechanical + Electrical is 73% of hidden. This supports the existing toolkit weighting and argues for picking D2 ablation tasks from Mech/Elec.
