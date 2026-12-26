# PLE harness project — progress log

Status key: [ ] todo, [~] in progress, [x] done

## Phase 0 — research (2026-12-03)
- [x] 01 PLE kit analysis -> docs/research/01-ple-kit-analysis.md
- [x] 05 Kaggle page intel (frozen prices, deadline 2027-01-05) -> docs/research/05-kaggle-page-intel.md
- [x] 02 harness prior art + model pricing -> docs/research/02-harness-prior-art-and-models.md
- [x] 03 engineering tooling survey -> docs/research/03-engineering-tooling.md
- [x] 04 skills inventory -> docs/research/04-skills-inventory.md

## Phase 1 — plan
- [x] docs/superpowers/specs/2026-12-03-ple-harness-design.md written
- [x] docs/superpowers/plans/2026-12-03-ple-harness.md written and self-reviewed
- [x] 2026-12-03 cross-check applied (marked [rev] in plan and spec): state-graph orchestrator, TaskKind, fix-round guard, /tmp accounting, world-task acceptance, single Requirement schema, document graph (A6b), scene-spec compiler (B3b), clause index (B9), toolkit re-weighted to Mech/Elec, B6b/B7a/B7b split

## Phase 2 — harness implementation
- [x] A1 scaffold + smoke
- [x] A2 llm adapter + pricing
- [x] A3 tools + agent loop
- [x] A4 context compaction
- [x] A5 budget/ledger/state-graph orchestrator (+ B1b single Requirement schema)
- [x] A6 recon/mirror/inject/vision probe
- [x] A7 acceptance gate + verifier + finalize (incl. [rev] world acceptance, verdict tool)
- [x] A5-rev state graph GRAPH, TaskKind, measured fix-round guard, B1b Requirement schema
- [x] A6-rev streaming mirror at $HOME/ws + A6b document graph + doc_find
- [x] Core code review (docs/reviews/2026-12-03-core-review.md)
- [x] A9 address core review findings and Astra integration review. Short phases reserve a proportional wrap-up window and the subprocess tool enforces the remaining phase budget.
- [x] A8 local Ollama kit check. The corrected entry passed build (278 s, 641 MiB), model, listen, smoke, MCP and cancel. The initial smoke failure exposed missing original instructions in the model prompts. The corrected prompt path has regression coverage. Official submission still requires exported artifacts and the official model check.
- [x] B1 units/register/selfcheck  - [x] B2 docs_io  - [x] B3 cad  - [x] B4 structural  - [x] B5 geotech  - [x] B6 electrical  - [x] B7 mechanical+lcc  - [x] B8 playbooks
- [x] B3c sculta geometry kernel for all 3D modeling (rev2, 2026-12-09): sculta.py wrapper, scene.to_sculta/sculta_check, kind:sculta IfcTriangulatedFaceSet bodies, render_3d, bin/sculta injection, 3d-modeling-sculta playbook (binary downloaded by install.sh, never committed)
- [x] B3c-rename (2026-12-09): the kernel is Sculta (`wrong-nebula/sculta`, npm `sculta-3d` 0.4.6; the npm build is WASM under Node). The v0.4.6 native musl archives are unchanged (same sha256 pins), but upstream kept a legacy asset prefix and binary name inside them. `install.sh` is the only place those names appear, and it installs the binary as `toolkit/bin/<arch>/sculta`. The harness, docs, plan and tests use Sculta throughout: `engcalc.sculta`, `SCULTA_BIN`, scene `kind: sculta`, `to_sculta`/`sculta_check`, playbook `3d-modeling-sculta`. Tests: 551 passed with `SCULTA_BIN` (Docker busybox:musl shim around the aarch64 binary), 545 passed + 6 skipped without it.
- [x] B3b scene compiler/cad_graph/cad_render/dxf_ops  - [x] B6b electrical depth  - [x] B7a/B7b mechanical depth + energy.py  - [x] B8-rev taxonomy index + B9 clause index
- [x] A6c `doc_neighbors` (2026-12-13): multi-hop reference walk over the document graph (`DocGraph.resolve/neighbors/cite`, virtual `located-at` and page→reference edges), ledger-ready `source` per node, node ids in `doc_find` output; added to the verifier's read-only tools. LadybugDB considered and deferred (rationale in spec 3.3). Tests: 557 passed, 6 skipped.
- [x] C2-rev configs docgraph.env, full-1-fix-round.env  - [x] C3-rev fig1 generated from orchestrator.GRAPH
- [x] P07 competitor ideas (2026-12-14, plan `docs/research/07-competitor-ideas-plan.md`, survey `06`).
  - T1: register-ID completeness. Recon builds `required_ids`; acceptance marks a register `incomplete` when IDs from a family it already lists are missing or a hard ledger row was dropped; zip members are checked too; the builder is sent back once. Knob `STAMP_REGISTER_IDS`.
  - T2: repeated-tool-error breaker (nudge at 3 identical errors, end the run at 6, reset per run). Knob `STAMP_ERROR_BREAKER`.
  - T3: authority precedence, masked-failure, guard-band and BOM-ceil rules in the prompts and playbooks.
  - T4: `tools/compare.py` (paired bootstrap, honest denominator, judge check); `ablate.py` writes `run_meta.json` with the judge.
  - T6: a PASS is dropped when the finalize fixups change a deliverable.
  - T7: `configs/compact-150k.env` is queued in the runbook.
  - Open: T5 (egress telemetry) waits for a D2 run log; T8 (path regression tests) waits for the dev-task instruction text, since `dev_set.yaml` has only paths.
  - Tests: 586 passed, 6 skipped.

- [x] P08 one-hour harness (2026-12-24, spec 3.1 rev 2026-12-24). From the review against Anthropic's multi-agent and long-running-agent posts; the topology stays sequential.
  - 1 h soft limit with one 10 min extension; parallel read-only tool calls; soft cost limit; optional parallel readers (`configs/full-readers.env`), `configs/full-serial-tools.env` as the ablation of parallel calls.
  - Nine defects fixed, each reproduced first and covered by a test (`tests/test_one_hour.py`): the verifier missed rows marked met and the builder could weaken hard rows; outages over 4 min ended the task; a fix reply replaced the findings in the final message; a cut-off reply counted as done; MCP reads passed the world gate; header-only files passed; compaction rewrote the prompt prefix on most turns; failing commands never tripped the breaker; `read_file` could show a stale mirror copy.
  - Token estimates now follow the prompt sizes the endpoint reports.
- [x] C4 Colab evaluation server (2026-12-24): `tools/colab_server.py` (gateway, supervision), generated notebook, `tools/colab_client.py` for the Mac. Used for the first Colab run below; `tools/colab_session.py` runs it from the terminal without a tunnel.
  - Tests: 651 passed.

- [x] D1b first Colab run (2026-12-24): `roof-deck-design`, `gemma4:12b-it-qat` on a free T4 (65k context, ~15 tokens/s written), harness commit 7b4f9df, 58 min, 83 requests, 1.40M input tokens (82% cached), 32k output. **Score 0.0**: the zip held 1 of 4 files, a workbook skeleton. The chain (Colab, SSH forward, Docker, grader) held for the whole run. Causes in the harness, all fixed afterwards with tests:
  - the plan was empty: the planner's last reply ran into the phase deadline;
  - 6 history summaries took 1,032 s, over a third of the model time: trimming and summarising shared one threshold on a small window;
  - ~9 min went into verifying a package that did not exist; a missing deliverable now goes straight back to the builder;
  - the 10 min extension did not cover a run that ends in verification;
  - a zip without the files the instruction names was `ok`; it is now `partial` (checked on the 9 local zip tasks: no false names);
  - the model server filled the VM's system RAM and was killed once at 55 min (it recovered in under a minute); its caches are now bounded.
  - The model never put two tool calls in one reply, so parallel calls had no effect on this run.
- [x] D1c second Colab run (2026-12-24 07:18): same task, model, context and GPU, harness commit 3961150, 60 min, 155 requests, 3.49M input tokens (84% cached), 26.6k output. **Score 0.0**, with all 4 named files delivered this time, but at the wrong place in the zip and mostly unfilled.

  | model time | D1b | D1c |
  |---|---|---|
  | plan | 163 s, 10 calls | 279 s, 15 calls |
  | build | 1,057 s, 34 calls | 1,835 s, 76 calls |
  | history summaries | 1,032 s, 6 | 0 s, 0 |
  | verify | 545 s, 23 calls | 782 s, 52 calls |

  Fixes of D1b in this run: (1) plan not empty, but a status report instead of a plan, and no ledger rows: half fixed; (2) no summaries: works; (3) not exercised, the package existed at each verification; (4) extended by 600 s after a verification: works; (5) works, by indirect evidence: right after the check of a zip without `design_basis.md` the builder wrote that file, and the check replayed on that member list gives `partial` (harness messages are not in the trajectory); (6) limits confirmed in the Ollama log (`size limit: 2048 MiB`, `checkpoint n of 8`), RAM free 6.3 GB or more for 68 min, no restart: works.
  New causes, fixed afterwards with tests, not yet run on a GPU:
  - `zip -r` with absolute paths put every file under `filesystem/.../output/` instead of the root the instruction asks for, and the check compared base names only. This alone probably explains the 0;
  - the register was filled in the extension but never zipped again. `verify.repair_zips` now repairs both without the model;
  - the wrap-up message asked every role "what was delivered". The planner wrote a status report, and the verifier answered "nothing was delivered", which went to the builder as a gap. Each role now has its own wrap-up, and `R1 | hard | ...` lines of the plan become ledger rows;
  - after each trim the builder read the same documents again (20 reads of 4 files in 10 min). A repeated read now says so and asks for a `note`;
  - 4 of 6 workbook sheets held only a header row and were not reported; they are now a placeholder;
  - the connection dropped at 07:50 and Colab refused reconnects (HTTP 429) for about 2 min, which cost the builder about 4 min. `colab_session.py` now clears the dead client first. The live test failed because the network was down, so this is unproven.
  Open: 8 checkpoints instead of 32 keep the RAM safe, but after a trim the server reads the whole prompt again (11 times, 761 s, 26% of the model time). More checkpoints (170 MB each) or fewer trims need a GPU run to compare.
- [x] D1d third Colab run (2026-12-24 09:21): same task, model and GPU, harness commit 77a48f7, context 131,072, 66 min. **Score 0.0, nothing delivered.** 39 requests, 1.63M input tokens (96% cached), 21k output.
  Works: the prompt cache (1 full read of the prompt instead of 11, no trims, 7.1 GB RAM free or more), 14 source documents in the first message (no document read twice), an unfinished package goes back to the builder in 0 s (3 times), GPU released and logs saved without a person.
  Causes, fixed afterwards with tests:
  - `hpython` runs beside the harness, where the task's folder does not exist. All 10 build scripts used the paths of the instruction and failed with "Read-only file system". The paths now work there, and what a script writes is copied to the task container;
  - 6 cut-off replies took 2,324 s, 59% of the run, and left nothing. The skeleton window and the 60% build limit cut files in the middle of the writing. Now a pause waits for the running reply, the build limit ends only a finished package, one reply is at most 6,144 tokens (about 6.5 min), and the thinking of a cut-off reply is given back to the model as a harness note;
  - Gemma's thinking is only on or off, so a "low" wrap-up was all thinking: the plan was empty after 448 s. Gemma wrap-ups now send "none";
  - smaller: `pip install` for a missing package (the error now names `hpython`), MCP tools offered without an MCP server, `task.md` read although it is the instruction.
  An offline rehearsal (real orchestrator, mirror and task image, scripted model) delivered an accepted package with the same kind of scripts. Not yet run with the model.
  Free Colab quota: 5,672 at 05:00, 610 at 10:28 (thousandths of a compute unit; a T4 costs 1.32 an hour), refill 2026-12-25 04:55. `up` now checks it. A short diagnostic session at 10:47 was refused (HTTP 503, no T4), so commit 3c610b2 has not run with the model yet.
- [x] D1e Kaggle GPU route (2026-12-24): `tools/kaggle_session.py` and `tools/jupyter_link.py` carry the model server's port over Kaggle's documented Jupyter connection. Rehearsed end to end against a local Jupyter server with a stand-in model (parallel streams, a dropped web socket, hang-ups, failures). `up` now starts and ends the session itself with the Kaggle CLI's library (create-session, operation result with the Jupyter address, cancel-session). Shown on real Kaggle CPU sessions: a kernel of our own, 1 MB requests intact in 3.4 s, streamed output, recovery from a dropped web socket, the session ended by `down`. Until the account's phone number was verified, a session asked for with `NvidiaTeslaT4` silently had no GPU and no internet; afterwards it had both. First full run: D1f. Free Colab is on hold: its FAQ bans SSH on free sessions, which our connection uses, and switching accounts to get around the limits.
- [x] D1f first Kaggle run (2026-12-24 12:23): same task and model, one T4 of a Kaggle session, context 131,072, harness commit 3c610b2, 51.5 min. **Score 0.014, the first above 0** (one run; a small model's luck cannot be told from progress at this size). 47 requests, 0.98 GPU hours, the connection never dropped, the session was ended by the tool.

  | | D1d | D1f |
  |---|---|---|
  | delivered | nothing | all 4 files, at the top of the zip |
  | cut-off or capped replies | 6, 2,324 s | 6, 1,397 s |
  | plan | empty | empty |
  | verifier's verdict | none | none |

  Fixes of 3c610b2 in this run: `hpython` with the task's paths works (its files reached the task container); no build reply was cut by a phase; `verify.repair_zips` put the files at the top of the zip three times. **Not working:** the thinking of a cut-off reply is not given back, because Ollama sends such a reply only when it is complete (0 to 17 characters had arrived). The Gemma wrap-up without thinking failed both times.
  Causes, fixed afterwards with tests, not yet run with the model:
  - plan and verdict were both empty: turning thinking off changes the start of the prompt, so 39k tokens were read again (80 of the 101 s of the plan's wrap-up), and an unfinished reply leaves nothing. The harness now measures the endpoint's speeds, reserves time for both and limits the answer to what fits. Without a verdict there was no fix round, although time was left;
  - 2 build replies ran into the limit of 6,144 tokens (796 s). The text of the first stayed in the conversation, the second left nothing. The thinking of such a reply is now quoted back when the server returns it; whether Ollama does is not shown.
  Open: the package looks complete but is mostly empty of results. `CalcSummary`, `Diaphragm` and `Drifts` hold only zeros, `BOM` round guesses, the drawing 4 entities. Fixed afterwards with a test: two or more result sheets of zeros now count as unfinished and go back to the builder, which is told to calculate and never to invent a value; the check catches this run's workbook. Not yet run with the model.

- [x] D1g Kaggle run (2026-12-25 09:02 PKT): `roof-deck-design`, same model and GPU, harness commit 9240705, 56.7 min, 1.00M input tokens (753k cached), 34k output, about 1.08 GPU hours with the session start. **Score 0.043** (D1f: 0.014; one run each). Seen during the run: the plan was not empty (1.6 KB plan with rows R1, R2, ..., 9 KB ledger), one build reply ran into the 6,144-token limit. Exported into `artifacts/` with `kit artifacts --from`. The artifacts come from the self-hosted `openai-compatible/gemma4:12b-it-qat`; Kaggle's Evaluation page allows this (with `model_api` switched before committing and model and judge disclosed), `upstream/ple/docs/rules.md` says artifacts must come from the declared model: unresolved conflict.
- [x] D1h Kaggle runs (2026-12-25/26, harness commit 9240705). `seismic-diaphragm-shear`: **0.101**, 4027 s; the planner gave no plan (cut at the phase deadline). `frame-extension-method`: a first run on 12-25 scored 0.000 during a network outage on the Mac and was not imported; the rerun on 12-26 10:56 PKT, with no outage, scored **0.000**, 3426 s, and is imported. Its log also shows the planning calls cut at the deadline and several build replies ending at the 6,144-token limit. From 12-26 the session runs two model servers, one per T4 (commit 308b674, tooling only), so two tasks run at once and share the Mac. `mv-conveyance-study` (12-26, beside the frame run): **0.065**, 4027 s. `wind-diaphragm-shear` (12-26): **0.000**, 2452 s. `heat-rejection-life-cycle-cost` (12-26): **0.000**, 3810 s. `lv-cable-sizing` (12-26): **0.081**, 3321 s.

## Phase 3 — eval infra, experiments, writeup, submission
- [x] C1 local env. OrbStack, Ollama, Harbor 0.20.0, setup script and runbook are ready. Hugging Face access returns HTTP 200. Local Gemma judge settings are in the ignored `.env`.
- [x] C2 ablate/cost/inventory tools  - [x] C3 classifier + figures
- [x] D1 inventory + shakedown (2026-12-09). The 12-04 attempt never produced a score: on wind its egress proxy stopped 10 min into the agent phase and the job was cancelled. The 12-09 rerun used Ollama-cloud `gemma4:31b` (`https://ollama.com/v1`) as both agent and judge. It ran wind end to end with no infrastructure failure (egress up the whole run, 2 h 25 min, 1,811 model calls, 2 fix rounds; corrected 2026-12-24) and scored 0.0. The other two tasks were stopped on purpose (`unmeasured`). Diagnosis from the trajectory: (1) `config._context_window` gave every `gemma4:*` model the 32k local-Ollama window, so both compaction thresholds sat near 16k tokens and the agent summarised its history after almost every turn. It ended up writing header-only xlsx files, a TOC-only PDF and a register with no requirement family, which gave infinite cost and a nonsense deflection of 146,038 in. Fix: hosted gemma4 gets 262,144 (the context length Ollama cloud reports), local hosts keep 32k, and `STAMP_CONTEXT_WINDOW` overrides. (2) recon listed `task.md` (an input under the named task dir) and the relative alias `output/submission.zip` as deliverables, so the agent wrote stray `/filesystem/task.md` and `/filesystem/output/submission.zip`. Fixed. (3) ezdxf found no system fonts in the serve container and logged 762 "no fonts available" warnings, rendering DXF text without glyphs. `engcalc._fonts` now loads matplotlib's bundled DejaVu fonts. (4) The unpriced-model warning fired on every call and now fires once per model. (5) The `cost.py` summary counted unmeasured tasks as 0 in `n` and the mean. It now reports measured `n`, an unmeasured count, and the mean over measured tasks only. Tests: 545 passed, 6 skipped. Per the user (2026-12-09), no further eval runs on Ollama, locally or on Gemini until the remaining non-run tasks are complete.
  - [ ] D2 ablations subset: tasks chosen in `configs/d2-subset.txt` (wind held out) and commands queued in `docs/runbook.md`; runs await the go-ahead  - [ ] D3 effort/vision  - [ ] D4 full runs + artifacts  - [~] D5 case study has a source-grounded review checklist pending a scored trajectory.
- [~] E0 submission requirements, read on Kaggle's Evaluation and Submission Requirements pages 2026-12-24. **No Google model is needed for the dev artifacts:** "you can run local experiments and generate `artifacts/` with any self-hosted open-weight model", and switching `model_api` to the `google-cloud/` target before committing does not disqualify, if the writeup names the model and judge used. The kit's `docs/rules.md` says otherwise (artifacts from the declared model); Kaggle's page is specific to this and newer, but ask the organizers if in doubt. Hand-made artifacts stay forbidden. Missing for a valid entry: `artifacts/` from the 29 dev tasks, figure 2 (score against cost), figure 3 (failure breakdown), a cover image, `kit check` and `kit artifacts` passing, a pushed commit without the ngrok token of fd5b607 (not on origin so far), and its SHA in the writeup. Writeups can be un-submitted and re-submitted until 2027-01-05 23:59 UTC. Prizes need a Stage 2 mean of at least 0.138.
- [~] E1 writeup at `writeup/writeup.md` (2026-12-09, Kaggle-ready layout, verified facts only). The user chose "writeup only, no run": no Google-model route exists locally (the AI Studio key is rejected, there is no Vertex proxy, and the user declined to supply a key). The Neon dev scores, figures 2–3, the case study and `artifacts/` are pending, so E2 cannot pass `kit artifacts` yet. Earlier draft: `writeup/draft.md`. Scores, two figures and the case study depend on dev runs.  - [ ] E2 GitHub repo + kit check ready + Kaggle writeup submitted (user clicks Submit)

- [x] [rev] 3D tools (2026-12-24): Sculta 0.4.6 -> 0.4.7; added Bob v1.2.1 (renders and animation only; its `clearance` cannot detect clashes). Routing: `toolkit/playbooks/3d-rendering-bob.md`.

## Notes for resumption
If this session is resumed by the scheduled "PLE continue" task: read this file, read the plan, continue
from the first unchecked item. When everything is done, delete the scheduled task.
