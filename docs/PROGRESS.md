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
- [ ] A5 budget/ledger/state-graph orchestrator (+ B1b single Requirement schema)
- [x] A6 recon/mirror/inject/vision probe
- [x] A7 acceptance gate + verifier + finalize (incl. [rev] world acceptance, verdict tool)
- [~] A5-rev state graph GRAPH, TaskKind, measured fix-round guard, B1b Requirement schema
- [~] A6-rev streaming mirror at $HOME/ws + A6b document graph + doc_find
- [x] Core code review (docs/reviews/2026-12-03-core-review.md)
- [ ] A9 fix review findings M1-M7 + minors (B1 via A6-rev, M8 via A7) after current wave lands
- [~] A8 kit check (build/smoke/mcp/cancel) passes locally with Ollama model
- [x] B1 units/register/selfcheck  - [x] B2 docs_io  - [x] B3 cad  - [x] B4 structural  - [x] B5 geotech  - [x] B6 electrical  - [x] B7 mechanical+lcc  - [x] B8 playbooks
- [~] B3b scene compiler/cad_graph/cad_render/dxf_ops  - [~] B6b electrical depth  - [~] B7a/B7b mechanical depth + energy.py  - [x] B8-rev taxonomy index + B9 clause index
- [ ] C2-rev configs docgraph.env, full-1-fix-round.env  - [ ] C3-rev fig1 generated from orchestrator.GRAPH

## Phase 3 — eval infra, experiments, writeup, submission
- [ ] C1 local env (BLOCKERS needing the user: HF gate + HF_TOKEN, Gemini API key, optional Anthropic key for judge, OrbStack running)
- [x] C2 ablate/cost/inventory tools  - [x] C3 classifier + figures
- [ ] D1 inventory + 3-task shakedown  - [ ] D2 ablations subset  - [ ] D3 effort/vision  - [ ] D4 full runs + artifacts  - [ ] D5 case study
- [ ] E1 writeup draft  - [ ] E2 GitHub repo + kit check ready + Kaggle writeup submitted (user clicks Submit)

## Notes for resumption
If this session is resumed by the scheduled "PLE continue" task: read this file, read the plan, continue
from the first unchecked item. When everything is done, delete the scheduled task.
