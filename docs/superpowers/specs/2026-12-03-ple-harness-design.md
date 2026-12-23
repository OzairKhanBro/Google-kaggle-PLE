# STAMP — harness design for Physical-Engineering's Last Exam (PLE)

Date: 2026-12-03. Author: harness architect (Claude), acting as SME for structural, civil, electrical and
mechanical engineering. Research inputs: `docs/research/01..05`. Competition brief: `task.md`.

"STAMP" = the thing a licensed engineer puts on a deliverable after checking it. The harness is built around
that act: every run ends with an independent check against the source documents and a deterministic
acceptance gate before `done`.

## 1. Goal and win condition

- Stage 2 ranks by **mean score among entries on the score-vs-cost Pareto frontier** (floor 0.138).
  So the objective is: highest mean score on 56 hidden tasks that is still non-dominated on cost.
- Stage 1 is a 2,000-word writeup gate (top 100) with three figures and five rubric criteria.
- Deadline 2027-01-05 23:59 UTC. One submission per team.

Decision: **target `google-cloud/gemini-4-neon`** (best public score 0.525 test / 0.599 dev; $3/$15/$0.15
frozen). Keep `gemini-4-hydrogen` ($1.50/$7.50/$0.075; 0.502 dev @ $3.82 with Pi) as the fallback
if Neon's cost under our harness exceeds ~$12/task without a score lead. The choice is finalized from our
own dev-set score-vs-cost plot (Section 9), not from the public board.

Where points are lost (paper + public repos): 23% of runs score 0, a quarter of those with no gradable
deliverable; only 41% of designs pass every hard constraint (G gate caps at 0.4); early stopping; wrong
code clause; unit errors; shortcuts on reading drawings. The harness attacks exactly these.

## 2. Non-negotiable constraints (from the kit)

- Serve: WebSocket on `0.0.0.0:$PORT` within 120 s; protocol v1 frames exactly as `docs/protocol.md`.
- Container: 2 CPU, 4 GB, read-only `/opt/harness`, writable `/tmp` + `$HOME` (1 GiB each), no DNS,
  egress only to the model host, no runtime pip. Install: 30 min, internet, only `/opt/harness` kept,
  2 GiB packed; use `uv venv --python 3.12 /opt/harness/venv`.
- 8 in-flight requests max; exec = fresh `bash -c`, 100 KB head+tail output, ≤600 s; read/write ≤10 MB.
- `done` or `error` must be sent; `cancel` gives 10 s. 400s from the model count against us.
- No provider-hosted tools; no reading graders/reference dirs; no task-specific logic.
- Report `usage` per model call with `input_tokens` (incl. cache) and `cache_read_tokens`.
- Repo root: `submission.yaml`, `serve.py`, `harness.py`, `LICENSE` (Apache-2.0), `artifacts/`.

## 3. Architecture (one process, Python 3.12, no wrapped CLI)

```
serve.py ──► taskbridge.run(solve)
               │
               ▼
   stamp/orchestrator.py  (phase state machine + budget)
     ├─ recon.py        deterministic probe of task container (no LLM)
     ├─ inject.py       ships toolkit payload into /tmp/stamp in the task container
     ├─ agent.py        the tool-calling loop (one conversation per phase role)
     │    ├─ llm.py     provider adapter (OpenAI-compat streaming; Anthropic optional)
     │    ├─ tools.py   bash, python, read_file, write_file, edit_file, view_image,
     │    │             mcp_find, mcp_call, ledger, note
     │    └─ context.py truncation + compaction, append-only for cache hits
     ├─ ledger.py       constraint register (JSON) shared across phases
     ├─ verify.py       deterministic deliverable gate + fresh-context LLM verifier
     ├─ budget.py       time shares, deadlines, token/cost accounting
     └─ config.py       all knobs via env (ablation flags)
   toolkit/ (shipped into the task container)
     ├─ engcalc/        units, steel/concrete/geotech/NEC/HVAC/LCC helpers, IFC + DXF + PDF + XLSX helpers
     ├─ playbooks/      markdown procedures per discipline and deliverable type
     └─ wheels/         manylinux wheels fetched at install time for cp310–cp313
```

### 3.1 Phase state machine (time shares of `agent_timeout_sec`, all configurable)

**Rev 2026-12-24 (supersedes the numbers in the table below).** Phases are planned on a **1 h soft limit**
(`STAMP_MAX_TOTAL_SEC=3600`; 0 restores the 6 h task timeout). Leading harnesses finish in about an hour, so
the rest of the 6 h is a reserve, not a target.

| Phase | Share of the soft hour |
|---|---|
| Recon | ≤ 10 min, independent probes in parallel |
| Plan | 12% (7 min), counted from the end of Recon |
| Skeleton by / gate | 30% / 35% |
| Build until | 60% |
| Verify | 10% (6 min) |
| Fix rounds | while max(10%, measured round) + the 180 s finish margin is left |
| Extension | once, ≤ 10 min (`STAMP_SOFT_GRACE_SEC`), only if a deliverable is missing or unfinished at the limit |

- **Parallel tools:** consecutive read-only calls of one reply run together (`STAMP_PARALLEL_TOOLS=4`); a call
  that writes or runs a script waits for those before it. `hpython` is parallel only for read-only roles.
- **Ledger lock:** after Plan, what a hard row demands changes only with a cited `reason`; `met` needs evidence;
  a check that crashes reopens a `met` row. The verifier sees every hard row, the builder's claims, the check
  code and every change made after planning, and cannot edit the ledger.
- **Gates:** `placeholder` (header-only sheets, TBD text, also inside zips) is a new acceptance status that sends
  the builder back once. Only MCP calls that can change state count as work on a world task.
- **Fix rounds:** deliverables are copied aside first and a file the round breaks is restored. The final message
  keeps the full findings when a later reply only reports a change.
- **Resilience:** model outages are waited out until the phase deadline; empty or cut-off replies are continued
  (3 times at most); a repeated failing command trips the error breaker; `read_file` shows the container's
  version of a file when the mirror is out of date.
- **Cost:** past `STAMP_MAX_COST_USD=20` the builder is told to finish and no new round starts.
- **Readers (off, `STAMP_READERS=1`):** `read_docs` answers up to 4 questions with parallel read-only agents. An
  ablation only: multi-agent set-ups lose on sequential, tool-heavy work (arXiv 2512.08296).

| Phase | Role / context | Tools | Ends when | Output |
|---|---|---|---|---|
| 0 Recon (≤3 min, no LLM) | — | exec/read | probe done | briefing.md: python/pip inventory, file tree by type+size, MCP catalog index, parsed deliverable paths, time budget |
| 1 Plan (≤8%) | planner, fresh | read-only + view_image + mcp_find | model replies without tool | `plan.md`, `ledger.json` (every requirement: id, quote, source file+page, hard?, how to check) |
| 2 Skeleton (≤ by 20%) | builder (same conversation continues into 3) | all | deliverable exists at exact path(s) | placeholder deliverable (zip/xlsx/docx/md/py/ifc) |
| 3 Build (until 60% elapsed or builder says done; **rev 2026-12-03**: was 70%, which made a second Fix round unreachable) | builder | all | builder final reply, or time | deliverables + ledger statuses |
| 3b LedgerRecompute (automatic, after every push, deterministic) | — | hpython | checks re-run | status flips fed back to the builder as a tool result |
| 4 Verify (≤12%) | verifier, fresh context, sees instruction + briefing + ledger + deliverable listing, NOT the builder's chat | read-only + python (compute) + view_image | PASS or gap list | `gaps.md` |
| 5 Fix (≤2 rounds; a round starts only if time left ≥ max(15%, measured cost of the previous round) + finish margin) | builder (continuing conversation) | all | gaps closed | — |
| 6 Finalize (last 300 s, deterministic) | — | exec | always | acceptance checks, kill stray processes, `done` with final_message |

**Rev 2026-12-03.** The orchestrator is an explicit state graph (`orchestrator.GRAPH`: phase nodes, guard
functions on edges, one env knob per edge) rather than a hand-written sequence, so ablation configs are
edge toggles and figure 1 is generated from the graph. Recon classifies the task as
`blind | world | geometry`; `world` tasks (deliverables are directory roots and MCP app state) use a
snapshot-diff acceptance instead of the file gate; `geometry` tasks get a shorter Plan and longer Build.
The topology stays sequential with one deterministic inner cycle (ledger recompute) and one bounded LLM
outer cycle (Verify → Fix); no multi-agent, best-of-n or debate loops (cost axis, dev-set SD 0.3–1.8 pts).

Hard rules enforced by the orchestrator, not by prompting:
- Skeleton gate: if no deliverable at 25% elapsed, inject a directive turn that forbids other work.
- Never stop early: a builder "done" before verify is only accepted after Verify returns PASS or time
  forbids more rounds.
- Never overrun: every tool result carries `[time left: Nm]`; bash timeouts clamp to the phase deadline;
  at T−300 s the loop is cut and Finalize runs; `done` sent ≥60 s before the deadline; `final_message` is
  kept fresh after every phase so a cancel still yields a summary.
- Scope guard: Verify checks for edits outside the requested deliverables and unrequested changes.

### 3.2 Tools (JSON-schema function tools)

| Tool | Notes |
|---|---|
| `bash(command, timeout_sec)` | fresh shell; cwd forced to workdir; output >20k chars middle-cut, full text spilled to `/tmp/stamp/out/<n>.txt` and the path returned |
| `python(code, timeout_sec)` | runs in the task container with injected toolkit on `PYTHONPATH` |
| `hpython(code, timeout_sec)` | runs harness-side in `/tmp/ws` with the full engineering stack; preferred for calcs, PDF/DXF/IFC work |
| `push(path)` / `pull(path)` | copy a file mirror→task container / task container→mirror |
| `read_file(path, start_line?, end_line?)` | text with line numbers; PDFs auto-extracted to text via toolkit (page-indexed cache); xlsx/docx/dxf/ifc summarised structurally instead of raw bytes |
| `write_file(path, content, append?)` | mkdir -p; refuses paths outside workdir/$HOME/tmp |
| `edit_file(path, old, new, replace_all?)` | exact-match edit |
| `view_image(path, page?, zoom_box?)` | renders PDF page/PNG/DXF to ≤1568 px PNG, returns as image content block; a `zoom_box` crops for callouts; disabled automatically if the gateway rejects images (probe at recon) |
| `mcp_find(query)` / `mcp_call(tool, args)` | catalog search over world-task MCP servers; direct exposure only if catalog ≤ 40k chars |
| `ledger(action, ...)` | add/update constraint rows; `status ∈ {open, met, violated, n/a}` with evidence string. **Rev:** rows are `toolkit.engcalc.register.Requirement`, the single schema shared with the grader-facing register (id, requirement, kind, hard, source{file,page,clause}, required, provided, unit, check, status, evidence, deliverable) |
| `note(text)` | durable scratchpad that survives compaction |
| `doc_find(query)` **(rev)** | search the document graph; returns file, page, bbox, snippet and the node id |
| `doc_neighbors(node, depth?, direction?, kind?)` **(rev2)** | follow references from one node (an id from `doc_find`, or a reference such as `S-201`, `NEC 310.16`, `AHU-1`): `in` = what cites it, `out` = what it points to, `both`; depth 1–3; `kind` filters the results; prints the node as a ready ledger `source{file,page,clause}` and a `view_image` line for located callouts. In the verifier's read-only set |
| `clause_find(topic)` **(rev)** | search the code-clause index generated from engcalc docstrings and playbooks; returns clause id, functions, playbooks |
| `playbook(name)` | reads a playbook from the harness filesystem |

### 3.3 Two execution contexts: mirror-and-push (primary) and injection (fallback)

The harness container holds the full engineering stack (`docs/research/03`, core tier: numpy, scipy,
pandas, shapely, ifcopenshell 0.9, trimesh+fcl, pymupdf, pdfplumber, openpyxl, python-docx, ezdxf,
PyNite, fluids, CoolProp, psychrolib, ...) but the task container has unknown packages and no network.
So:

- **Mirror**: at recon, if the task's input tree (files under `workdir` excluding MCP app code, ≤ 400 MB;
  **rev**: was 600, lowered for the 1 GiB writable limits) fits, it is pulled into `$HOME/ws/` in the
  harness container: `tar | split -b 8M` task-side via `exec`, each chunk fetched with `read_file`
  (≤ 10 MB) and deleted on both sides as it is streamed into extraction, so archive and tree never coexist
  (exec output is capped at 100 KB, so chunks never travel through exec output). `hpython(code)` runs
  harness-side with the full stack and `cwd=$HOME/ws`.
- **Document graph (rev)**: built on the mirror at recon, deterministically (regex over pdf text, xlsx
  sheets, DXF text, IFC storeys): file/page/sheet/table/callout/spec-section nodes, cross-reference
  edges (sheet refs, clause ids, grid labels, equipment tags). A ≤ 4 KB index goes into the briefing;
  `doc_find(query)` returns page + bounding box for `view_image(zoom_box)`. This is the semantic layer the
  planner and verifier navigate instead of raw files.
- **Reference walking (rev2, 2026-12-13)**: `doc_neighbors` walks the same graph breadth-first so one call
  answers questions that otherwise take a chain of `doc_find` calls ("which sheets cite NEC 310.16",
  "what does S-201 reference"). Two virtual edges are added at query time, never stored: `located-at`
  joins a resolved hub (sheet S-201) to the page it lives on, and each page points straight at what its
  callouts reference, so sheet → page → reference is two hops. `cite(id)` turns a node into the ledger
  `source{file,page,clause}` (a callout citing exactly one clause names it), which gives each constraint
  row a traceable link to the document node it came from without changing the shared `Requirement`
  schema. An embedded graph database (LadybugDB, Cypher) was considered and rejected for now: graphs are
  hundreds to a few thousand nodes, so an in-memory walk is already milliseconds; free-form Cypher is a
  failure mode for weaker models; the `ladybug` import name collides with Ladybug Tools (`ladybug-core`),
  which energy/HVAC work may want; and it adds a native dependency late. Revisit only if trajectories show
  agents needing queries a fixed walk cannot express.
- **Push**: `push(path)` copies a file from `/tmp/ws/<rel>` to `<workdir>/<rel>` in the task container
  (`write_file`, chunked, ≤10 MB per call with `append`). Deliverables must be pushed; the acceptance gate
  checks the *task container*, not the mirror.
- **Injection (fallback)**: for scripts that must run in the task container (`solution.py` deliverables that
  the grader executes, world tasks with 17 GB images, files > 10 MB), a pure-Python toolkit subset plus
  compiled wheels matching the detected interpreter tag are shipped to `/tmp/stamp/site` and the
  `python` tool prepends it to `PYTHONPATH`. `solution.py`-type deliverables are written so that they
  import only what the task image provides (the recon inventory says what that is).

### 3.3.1 Toolkit contents

Task containers have no network and unknown Python packages. At recon the harness probes `python3 -V`
and `pip list`; then `inject.py` ships `payload.tar` (via `write_file`, chunked) to `/tmp/stamp` and
unpacks: pure-Python libs always; compiled manylinux wheels (numpy, scipy, lxml, pillow, shapely,
ifcopenshell, pymupdf) only for the detected interpreter tag, unzipped into `/tmp/stamp/site`.
`python` tool prepends `/tmp/stamp/site` to `PYTHONPATH`. If the task image already has a package, the
image's copy wins. Budget: ≤ 350 MB of wheels in `/opt/harness`, ≤ 120 MB shipped per task.

`engcalc/` (pure Python, unit-aware via `pint`-free simple unit helpers to avoid dependency weight):
- `units.py` — SI/US conversions with explicit names (`kip_to_kN`, `psf_to_kPa`, …) and a `Q` wrapper that
  refuses to add mismatched units (the "unit error" failure class).
- `structural.py` — ASCE 7 wind/seismic base shear helpers (Cs, Fx distribution), diaphragm shear per
  unit length, shear-wall load aggregation, AISC shapes table (CSV), steel deck diaphragm capacity
  interface, concrete bearing/footing checks (ACI 318 simplified), load combinations.
- `geotech.py` — Terzaghi/Meyerhof bearing capacity, consolidation settlement (Cc/Cr, e0, σ'), immediate
  settlement, aggregate pier stiffness-ratio method, compaction acceptance (% Proctor) checks.
- `electrical.py` — NEC 310.16 ampacity table + temperature/adjustment factors, voltage drop (AC, pf),
  conductor resistance/reactance tables (Ch. 9 T9), duct-bank derating (Neher–McGrath simplified),
  short-circuit by impedance, transformer sizing, panel load summaries, conductor cost roll-ups.
- `mechanical.py` — psychrometrics, chilled/condenser water flow from load (Q = m·cp·ΔT), pipe sizing
  (Darcy–Weisbach + Colebrook), pump head, cooling tower approach/range, fan laws, duct sizing,
  energy use from load profiles.
- `lcc.py` — NPV, annuity, escalation, 25-year life-cycle cost table generator (xlsx with formulas).
- `docs_io.py` — PDF text+tables (pymupdf if available, pypdf fallback), page render, xlsx read/write
  with formulas (openpyxl), docx write (python-docx if lxml present, else minimal OOXML writer),
  csv/json helpers, zip builder that validates members before writing.
- `cad.py` — DXF read (ezdxf): layers, entities, text/callouts with coordinates, grid lines; IFC4 authoring
  (ifcopenshell.api: project/site/building/storey, walls, slabs, columns, beams, ducts, pipes, trays,
  sprinklers as proxies), IFC read/summary, AABB + mesh clash check (trimesh when available, AABB fallback),
  simple orthogonal router (A* on a voxel grid with keep-outs) for MEP tasks.
- `register.py` — the canonical `Requirement` schema (shared with the harness ledger) and exporters
  (xlsx + md) matching what graders look for: id, requirement, source clause, value required, value
  provided, status, evidence.
- `scene.py` (rev) — declarative JSON scene spec (storeys, typed elements as boxes/paths/polygons, systems,
  keep-outs, `satisfies` requirement ids) compiled deterministically to IFC4 with `ifcopenshell.validate`,
  clash check and a requirement pset; `to_solution_py` emits the same as a self-contained script. The
  model writes the spec, never raw ifcopenshell code (BIM-Edit / "Done Is Not Correct" failure mode).
- `cad_graph.py`, `cad_render.py`, `dxf_ops.py` (rev) — IFC containment/system graph; plan-view and DXF
  renders to PNG for `view_image` self-checks; DXF revision ops list compiled by ezdxf and re-diffed.
- `sculta.py` (rev2): all 3D solid modeling goes through the Sculta v0.4.7 geometry kernel (a static musl Rust CLI, GPL-3.0, downloaded at install and never committed, shipped to the task container as `bin/sculta`). It has a Python wrapper (`run`, `lint`), the `scene.to_sculta` bridge, `kind: sculta` equipment bodies written to IFC as `IfcTriangulatedFaceSet`, and `render_3d` quad/iso previews. IFC semantics stay with ifcopenshell. See plan Task B3c.
- `energy.py` (rev) — EnergyPlus `.idf` parser/summary and output totals (pure text; no EnergyPlus).
- `clauses.py` + `data/clauses.json` (rev) — clause index generated from docstrings and playbooks.
- Weighting (rev): hidden tasks are 23 Mech / 18 Elec / 9 Civil / 6 Struct; `mechanical.py` and
  `electrical.py` get the most depth; `structural.py` stays at the listed helpers.
- `selfcheck.py` — deliverable acceptance: zip opens and lists members; xlsx opens, no `#REF!`, formulas
  evaluate; docx opens; ifc parses and has ≥1 storey; python script runs within N s.

`playbooks/` (markdown, loaded by the planner when relevant; one page each):
`lateral-load-path`, `footing-design-and-settlement`, `shoring-and-groundwater`, `earthwork-acceptance`,
`spillway-hydraulics`, `lv-cable-sizing`, `mv-conveyance`, `interconnection-review`, `device-takeoff`,
`division-26-specs`, `hvac-lcc`, `piping-flush-mop`, `fire-cfd-review`, `mep-routing-ifc`,
`site-model-ifc`, `drawing-revision-package`, `constraint-register`, `memo-writing`. Each lists the
engineer's workflow, the code clauses usually invoked, the quantities to compute, common agent errors,
and a checklist for the verifier. They are written from first principles, not from dev-task prompts.

### 3.4 Context management and cost

- Append-only message history (stable prefix → implicit Gemini caching; `cache_control` marks if Claude).
- Tool results >20k chars are middle-cut; older tool results are shrunk to 400 chars once history passes
  `COMPACT_AT_TOKENS` (default 180k); a notes-based compaction (summary + ledger + last 8 messages) runs at
  `HARD_COMPACT_AT` (default 400k). `note` and `ledger` survive compaction.
- Reasoning effort per phase: plan/verify `high`, build `medium` by default (ablation knob).
- Streaming with `stream_options.include_usage`; idle timeout 1800 s; retries on 408/409/429/5xx/dropped
  streams with backoff (5,15,30,60,120); never retry 400 unchanged; 400 remediation (window size, param
  renames) copied from `custom-openai`.
- `usage` frame per call: `input_tokens = prompt_tokens`, `cache_read_tokens = prompt_tokens_details.cached_tokens`,
  `output_tokens = completion_tokens` (includes reasoning).
- Cost model (frozen table, `stamp/pricing.py`) is computed locally per call and logged so every dev run
  yields $ directly.

### 3.5 Provider adapter

Default route: OpenAI Chat Completions at `OPENAI_BASE_URL` for all 11 models (uniform tool schema).
Images sent as `image_url` data URIs; if the gateway returns 400 for images on the recon probe, vision is
off for the run and `view_image` returns OCR/text fallback. Anthropic Messages route only when
`MODEL_NAME` starts with `claude` (cache marks, no sampling params, `tool_choice` auto only).
Gemini-native route is not used (Chat Completions is sufficient and keeps one code path).

## 4. Verification design

1. **Deterministic gate** (`verify.py::acceptance`): for each deliverable path from the instruction,
   file exists, non-empty, opens with the right parser, zip members listed, xlsx formulas resolve,
   required register columns present. Runs at Skeleton, before Verify, and at Finalize.
2. **Ledger recomputation**: every ledger row with `check: python` is re-run from a script stored in
   `/tmp/stamp/checks/<id>.py`; status flips are reported to the builder.
3. **Fresh-context LLM verifier** reads raw sources (not the builder's summary), checks (a) each hard
   constraint with evidence, (b) code clause correctness, (c) units, (d) scope (no unrequested changes),
   (e) deliverable completeness vs. the instruction's list. **Rev:** its input is the open/violated hard
   requirement slice plus the document-graph index; its output is a forced `report_verdict(passed, gaps)`
   tool call (JSON), not free text. For `world` tasks the deterministic gate is a snapshot diff under the
   deliverable roots plus MCP write count and a non-empty `final_message`.
4. **Final message** lists each deliverable, path, key numbers, and open caveats (rubric tasks read it).

## 5. Fair play

The harness never reads `/tests`, `reference/`, `ground_truth*`, or grader paths (hard deny list in tools);
no task ids or dev prompts in code or playbooks; no network except the model; usage reported honestly.

## 6. Repository layout (submission repo `ple-stamp`)

```
submission.yaml  serve.py  harness.py  LICENSE  README.md  requirements.txt  install.sh
stamp/            (package, Section 3)
toolkit/          engcalc/ playbooks/  (wheels/ created by install.sh, gitignored)
tests/            unit tests (pytest) for stamp/ and toolkit/engcalc/
tools/            ablate.py cost.py figures.py inventory.py  (dev-side only)
writeup/          draft.md figures/
artifacts/        exported by eval/run.py (committed in the final commit only)
docs/             research + specs + plans (this repo's docs are copied over)
```

`install`: `bash {src}/install.sh` → `uv venv --python 3.12 /opt/harness/venv`, `uv pip install -r
requirements.txt`, then `pip download` of the compiled wheel set for cp310–cp313 manylinux2014 x86_64 into
`/opt/harness/wheels`, then build `payload.tar` variants per Python tag, then byte-compile.

## 7. Dev and evaluation infrastructure

- `eval/run.py` via OrbStack Docker (≥6 CPU, 16.25 GB per slot; this machine: 12 CPU/32 GB → 1–2 slots).
- Model access for dev: Gemini API key (AI Studio) through the kit's LiteLLM proxy (`gemini/` prefix) for
  neon/hydrogen/3.8-flash; local `gemma-4-26b` via Ollama (OpenAI-compatible) for the open-weight axis.
  Judge for rubric tasks: `JUDGE_MODEL` = the same Gemini key (documented in the writeup) unless an
  Anthropic key is available for Opus 5.5.
- `tools/ablate.py <config-name> --tasks ... --trials N` wraps `eval/run.py`, tags the run with config
  flags (env), and appends `{config, model, task, score, tokens, $, seconds}` rows to `runs/ledger.csv`.
- `tools/figures.py` renders: architecture (static SVG), score-vs-cost (per config/model, dev set),
  failure breakdown (per task family and failure class from trajectories).

## 8. Experiment plan (what the writeup needs)

| # | Experiment | Tasks | Models | Purpose |
|---|---|---|---|---|
| E0 | Inventory run (recon only, $0) | 29 | — | python/pip/MCP inventory per task; input modality table |
| E1 | Baseline loop (minimal-style) | 29 | neon, hydrogen | reference score/cost |
| E2 | +recon+toolkit | 29 | neon | tooling effect |
| E3 | +ledger +skeleton gate | 29 | neon | constraint satisfaction (p, G) |
| E4 | +verifier/fix | 29 | neon | verification effect and its cost |
| E5 | effort medium vs high in Build | 12-task subset | neon | cost lever |
| E6 | vision on/off | drawing tasks | neon | drawings matter? |
| E7 | full system × 3 trials | 29 | neon, hydrogen, 3.8-flash, gemma-4 local | cross-model table, variance |
Headline figure: score vs $/task for E1→E7 points, plateau marked.

Budget estimate (Neon ≈ $8–13/task): E1–E4 ≈ 4 × 29 × $10 ≈ $1.2k; E7 ≈ 3 × 29 × ($10+$4+$2.5) ≈ $1.4k.
Use the 12-task subset for E2–E6 if budget is tight (≈ $0.5k).

## 9. Decision rules

- Final `model_api`: the model with the highest 3-trial dev mean whose $/task is ≤ 1.6× the next-best
  model's $/task; otherwise the cheaper one. Expected: Neon.
- A harness change ships only if the 3-trial mean improves by more than the observed SD on the subset.

## 10. Risks

| Risk | Mitigation |
|---|---|
| Gateway rejects image input | recon probe; OCR/text fallback via pymupdf + rapidocr if it fits, else text-only |
| Task Python lacks pip / ABI mismatch | pure-Python tier always works; wheel unzip for cp310–cp313; `python` tool reports import failures clearly |
| MEP-routing graders disagree with drawings | router respects grader-stated constraints from the instruction first; verifier flags unresolved conflicts in final_message |
| Rate limits on the sponsored gateway | retries with backoff; long idle timeouts; streaming |
| Repo >1 GiB with artifacts history | squash to one commit before submission |
| Dev data gate / keys unavailable | user actions listed in PROGRESS.md; everything else proceeds |
