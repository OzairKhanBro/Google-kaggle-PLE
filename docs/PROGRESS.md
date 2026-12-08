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
- [x] B3c Forma geometry kernel for all 3D modeling (rev2, 2026-12-09): forma.py wrapper, scene.to_forma/forma_check, kind:forma IfcTriangulatedFaceSet bodies, render_3d, bin/forma injection, 3d-modeling-forma playbook (binary downloaded by install.sh, never committed)
- [x] B3b scene compiler/cad_graph/cad_render/dxf_ops  - [x] B6b electrical depth  - [x] B7a/B7b mechanical depth + energy.py  - [x] B8-rev taxonomy index + B9 clause index
- [x] C2-rev configs docgraph.env, full-1-fix-round.env  - [x] C3-rev fig1 generated from orchestrator.GRAPH

## Phase 3 — eval infra, experiments, writeup, submission
- [x] C1 local env. OrbStack, Ollama, Harbor 0.20.0, setup script and runbook are ready. Hugging Face access returns HTTP 200. Local Gemma judge settings are in the ignored `.env`.
- [x] C2 ablate/cost/inventory tools  - [x] C3 classifier + figures
- [~] D1 inventory + shakedown. The ARM64 Harbor sidecar was rebuilt for AMD64. The following attempt reached Docker but produced no measurements because its run directory contained the colon from the Ollama tag. Added Docker-safe run names and launched the three-task retry at dataset revision `9ca4de831267`. See `runs/local/shakedown-docker-safe.log`.  - [ ] D2 ablations subset  - [ ] D3 effort/vision  - [ ] D4 full runs + artifacts  - [~] D5 case study has a source-grounded review checklist pending a scored trajectory.
- [~] E1 preliminary writeup at `writeup/draft.md`. Scores, two figures and the case study depend on dev runs.  - [ ] E2 GitHub repo + kit check ready + Kaggle writeup submitted (user clicks Submit)

## Notes for resumption
If this session is resumed by the scheduled "PLE continue" task: read this file, read the plan, continue
from the first unchecked item. When everything is done, delete the scheduled task.
