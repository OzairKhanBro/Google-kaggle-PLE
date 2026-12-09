# STAMP harness for PLE — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship a Kaggle-ready PLE submission repo (`ple-stamp`): a phase-structured, self-verifying engineering agent harness on `google-cloud/gemini-4-neon`, with committed dev artifacts, ablation data, three figures and a ≤2,000-word writeup, by 2027-01-05.

**Architecture:** Single Python 3.12 process speaking the PLE WebSocket protocol through `taskbridge`; an orchestrator implemented as an explicit state graph (phase nodes, guard-function edges, every edge an env knob) drives Recon → Plan → Skeleton → Build ⇄ LedgerRecompute → Verify → Fix → Finalize with hard time gates; recon classifies the task into a `TaskKind` (blind package / world rubric / geometry) that selects the pipeline variant, time shares and acceptance mode; heavy engineering compute runs harness-side on a mirrored workspace with a full library stack and deliverables are pushed into the task container; a single requirement schema (ledger = register), a deterministic document graph over the input set, and a fresh-context verifier target the hard-constraint gate that dominates PLE scoring; 3D/2D deliverables are authored as a declarative JSON scene spec compiled deterministically to IFC4/DXF with validation, clash check and plan-view renders.

**Cross-check 2026-12-03:** this plan was revised after a cross-check against the spec, the research notes and the code on disk (fix-round arithmetic, `/tmp` accounting, world-task deliverables, duplicate constraint schemas, toolkit weighting vs the hidden-task mix, one wrong hand number, file-layout drift). Changes are marked **[rev]**.

**Tech Stack:** Python 3.12 (uv), `openai` SDK (Chat Completions, streaming), `websockets`, `taskbridge.py` (Apache-2.0, from google-research/ple), numpy/scipy/pandas, ifcopenshell 0.9, trimesh+python-fcl, pymupdf, pdfplumber, openpyxl, python-docx, ezdxf, PyNite, fluids, CoolProp, psychrolib, pytest. Dev side: Docker (OrbStack), `eval/run.py`, LiteLLM proxy from the kit, matplotlib.

**Spec:** `docs/superpowers/specs/2026-12-03-ple-harness-design.md` (read it first). Research: `docs/research/01..05`.

## Global Constraints

- Repo root must contain `submission.yaml`, `serve.py`, `harness.py`, `LICENSE` (Apache-2.0), `artifacts/`; `name: stamp`; `model_api: google-cloud/gemini-4-neon` in the final commit.
- `install` ≤ 30 min, only `/opt/harness` survives, ≤ 2 GiB packed; use `uv venv --python 3.12 /opt/harness/venv`; no `apt` reliance at runtime.
- Serve container: 2 CPU, 4 GB RAM, read-only root, `/tmp` and `$HOME` writable (1 GiB each); listen on `0.0.0.0:$PORT` within 120 s; `ping_interval=None`, `max_size=16*2**20`.
- **[rev] Disk accounting:** mirror lives under `$HOME/ws` (cap `mirror_max_mb=400`), transfer chunks under `/tmp/stamp/chunks` and are deleted as each is extracted; `/tmp` also holds outputs, ledger, spilled tool output. Never hold tar + extracted tree at once. Chunks travel via `read_file`/`write_file` (≤ 10 MB per call), never via `exec` output (100 KB cap).
- **[rev] Hidden-task mix drives toolkit effort:** 23 Mechanical, 18 Electrical, 9 Civil, 6 Structural. Mechanical + Electrical helpers and playbooks get the most depth and the most tests.
- Protocol v1 exactly as `upstream/ple/docs/protocol.md`; ≤ 8 in-flight requests; exec ≤ 600 s, output ≤ 100 KB; read/write ≤ 10 MB per call.
- Always end with `done` (≥ 60 s before deadline) or `error`; answer `cancel` within 10 s.
- Never send sampling params or forced `tool_choice`; never use provider-hosted tools; never retry a 400 unchanged.
- Report `usage` per model call: `input_tokens` (all prompt tokens), `cache_read_tokens`, `output_tokens`.
- Deny-list for all file tools and shell: paths containing `/tests`, `reference/`, `ground_truth`, `grader`, `.plebench`. No task ids, dev prompts or grader logic in code or playbooks.
- No API key strings anywhere in the repo (`kit check` key regex); `.env` gitignored.
- Every knob is an env var read in `stamp/config.py` so ablations are config-only.
- Commit after every task; conventional commit messages.

## Review Focus

1. `cancel` arrives while a 600 s bash is in flight → harness must still send `done` within 10 s with the latest `final_message` (Task A5 test `test_cancel_mid_exec_sends_done`).
2. Model returns a tool call with malformed JSON arguments → loop must reply with a tool error, not crash (Task A3 `test_bad_tool_args_returns_error_result`).
3. Instruction names a deliverable path with the mirrored `/filesystem/filesystem/...` quirk or several paths → acceptance gate must check every path literally as written (Task A7 `test_acceptance_checks_every_listed_path`).
4. Gateway returns 400 for an image content block → vision must switch off for the run and `view_image` must fall back to text (Task A6 `test_vision_probe_failure_disables_images`).
5. History exceeds the compaction threshold while a `note`/ledger exists → compaction must preserve notes, ledger and the last 8 messages verbatim (Task A4 `test_compaction_preserves_notes_and_tail`).
6. **[rev]** Verify returns gaps with 17 % of time left after a first Fix round that cost 9 % → a second round must start only if `time_left ≥ measured_round_cost + finish_margin`, never from a fixed share (Task A5 `test_fix_round_guard_uses_measured_cost`).
7. **[rev]** Task kind is `world` (deliverables are directory roots + app state) → acceptance must pass on "snapshot changed under a listed root or an MCP write happened, and `final_message` is non-empty", not on file existence (Task A7 `test_world_acceptance_uses_snapshot_diff`).

---

## Phase A — harness core (protocol, loop, phases)

### Task A1: Repo scaffold, submission contract, smoke-capable serve

**Files:**
- Create: `submission.yaml`, `serve.py`, `harness.py` (re-exports `serve.main`), `LICENSE` (Apache-2.0), `README.md`, `requirements.txt`, `install.sh`, `pyproject.toml` (pytest config), `stamp/__init__.py`, `stamp/taskbridge.py` (verbatim copy of `upstream/ple/sample_submissions/taskbridge.py`, keep header), `tests/test_serve_smoke.py`, `.gitignore` (add `toolkit/wheels/`, `runs/`, `.env`, `artifacts/` is NOT ignored).

**Interfaces:**
- Produces: `serve.py::solve(session: taskbridge.Session) -> None` entry; `install.sh` idempotent; `requirements.txt` core tier from `docs/research/03-engineering-tooling.md` §2 (pin: `openai==3.26.1`, `websockets==15.0.1`, `ifcopenshell==0.9.0.post1`, `pymupdf==1.26.7`, `cytriangle==1.0.1`, `numpy-financial==1.0.0`, `pandas<3`).

- [ ] **Step 1: Write the failing test** `tests/test_serve_smoke.py::test_smoke_writes_hello_and_done` — start `serve.py` on a free port in a subprocess with `MODEL_NAME=fake`, connect with `websockets`, send a `task` frame with instruction "Write HELLO to /app/hello.txt", answer every `exec`/`write_file` with `{"ok":true,...}` from a fake evaluator, assert a `write_file` to `/app/hello.txt` with base64 `HELLO` occurs and a `done` frame arrives within 30 s. (Smoke mode: when `STAMP_SMOKE=1` or the instruction matches the kit smoke pattern is NOT allowed — instead the harness's Finalize must naturally satisfy it; for this unit test stub the LLM with `STAMP_FAKE_LLM=1` which returns a scripted `write_file` tool call then a final reply.)
- [ ] **Step 2: Run** `uv run pytest tests/test_serve_smoke.py -v` → FAIL (no serve.py).
- [ ] **Step 3: Implement** `serve.py` with `taskbridge.run(solve)`, `solve` calling `stamp.orchestrator.run(session)` (orchestrator stub for now: with `STAMP_FAKE_LLM=1`, perform the scripted write and `done`). Write `submission.yaml`:
  ```yaml
  name: stamp
  model_api: google-cloud/gemini-4-neon
  install: bash {src}/install.sh
  serve: /opt/harness/venv/bin/python {src}/serve.py
  env:
    STAMP_EFFORT_BUILD: "medium"
  ```
  `install.sh`: `uv venv --python 3.12 /opt/harness/venv && uv pip install --python /opt/harness/venv/bin/python -r "$SRC/requirements.txt"` then wheel download (Task A6 extends it), then `python -m compileall -q`.
- [ ] **Step 4: Run test** → PASS.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: scaffold stamp harness with protocol smoke"`.

### Task A2: LLM adapter (OpenAI-compat streaming, usage, retries, pricing)

**Files:**
- Create: `stamp/llm.py`, `stamp/pricing.py`, `stamp/config.py`, `tests/test_llm.py`, `tests/test_pricing.py`, `tests/fakes.py` (fake OpenAI server via `aiohttp`-free `http.server` or by monkeypatching `AsyncOpenAI`).

**Interfaces:**
- Produces: `class LLM: async def chat(self, messages: list[dict], tools: list[dict], *, effort: str, max_output_tokens: int, tool_choice: str = "auto") -> Reply` where `Reply(text: str, tool_calls: list[ToolCall(id, name, arguments: dict | str)], usage: Usage(input_tokens, cache_read_tokens, output_tokens), finish_reason: str, raw_message: dict)`; `LLM.cost_usd: float` accumulator; `pricing.price(model_name: str, usage: Usage) -> float` using the frozen table in `docs/research/05-kaggle-page-intel.md` §1; `config.Config` dataclass loaded from env with fields: `model_name, base_url, api_key, effort_plan="high", effort_build="medium", effort_verify="high", max_output_tokens=32000, compact_at_tokens=180000, hard_compact_at=400000, result_chars=20000, share_plan=0.08, share_skeleton_by=0.20, share_build_until=0.60, share_verify=0.12, min_fix_share=0.15, finish_margin_sec=300, vision="auto", mirror_max_mb=400, fake_llm=False, fake_script=""` **[rev]** plus graph-edge knobs `skeleton_gate=True, ledger=True, verify=True, docgraph=True, delegated_reading=True, max_fix_rounds=2` (each one disables an orchestrator edge; ablation configs are edge toggles). **[rev]** `share_build_until` drops from 0.70 to 0.60 so a second Fix round is reachable; `mirror_max_mb` drops to 400 for `/tmp` accounting.
- Consumes: `session.usage(...)` from taskbridge.

- [ ] **Step 1: Tests** — `test_pricing_neon_example` (1,000,000 in / 200,000 cached / 50,000 out → `3.0*0.8 + 0.15*0.2 + 15*0.05 = 3.18`); `test_usage_reported_per_call` (fake stream with `usage` chunk → `session.usage` called once with the right ints); `test_retries_on_429_then_succeeds` (fake raises 429 twice; backoff patched to 0); `test_400_not_retried`; `test_effort_passed_as_reasoning_effort`; `test_claude_route_adds_cache_control` (when `model_name.startswith("claude")`, system and last user content carry `cache_control`).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `stamp/llm.py` using `AsyncOpenAI(base_url, api_key, max_retries=0, timeout=1800)`, streaming with `stream_options={"include_usage": True}`, assemble tool calls from deltas, backoff `(5,15,30,60,120)` on 408/409/429/5xx/connection/dropped streams, 400 remediation copied from `upstream/ple/sample_submissions/custom-openai/serve.py` (window size learn, `max_completion_tokens`→`max_tokens`, drop `reasoning_effort`), `FAKE_LLM` mode that replays a scripted list of replies from `STAMP_FAKE_SCRIPT` (JSON path). Log each call `{phase, effort, in, cached, out, usd, secs}` via `session.log`.
- [ ] **Step 4: Run tests** → PASS. **Step 5: Commit** `feat: llm adapter with usage, retries and frozen pricing`.

### Task A3: Tool registry and agent loop

**Files:**
- Create: `stamp/tools.py`, `stamp/agent.py`, `stamp/paths.py` (deny-list + workdir resolution), `tests/test_tools.py`, `tests/test_agent.py`.

**Interfaces:**
- Produces: `class Toolbox(session, cfg, ws: Workspace | None)` with `schemas(roles: set[str]) -> list[dict]` and `async call(name, args: dict, deadline: float) -> ToolResult(text: str, images: list[bytes] = [])`; tools per spec §3.2: `bash, python, hpython, read_file, write_file, edit_file, view_image, push, pull, mcp_find, mcp_call, ledger, note` **[rev]** plus `doc_find` (A6b), `clause_find` (B9), `playbook` (B8). Roles: `"ro"` (verifier subset: `read_file, view_image, hpython, doc_find, clause_find, mcp_find, ledger(read), note`; **[rev]** `hpython` cannot be made read-only, so the guarantee is structural: no `bash`, `python`, `write_file`, `edit_file`, `push`, `mcp_call` in the role, so nothing in the task container can change), `"rw"` (all).
- Produces: `class Agent(llm, toolbox, cfg, session)`, `async run(system: str, user: str, *, role: str, effort: str, deadline: float, stop_when: Callable[[Reply], bool] | None) -> str` returning the final text reply; appends `[time left: Nm]` to every tool result; emits `tool_choice="none"` + wrap-up message when `deadline - now < 240`.
- `paths.deny(path) -> bool` true for segments `tests`, `reference`, `ground_truth*`, `grader*`, `.plebench`.

- [ ] **Step 1: Tests** — `test_bash_cwd_and_truncation` (fake session returns 50 KB output → result middle-cut to 20k chars and spilled file path mentioned); `test_bad_tool_args_returns_error_result` (arguments `"{not json"` → ToolResult text starts with `error:`); `test_denied_path_refused` (`read_file("/app/tests/x")` → refusal, no session call); `test_agent_appends_time_left`; `test_agent_wrap_up_when_near_deadline` (fake LLM asked with `tool_choice="none"` on the last call); `test_ro_role_has_no_write_tools` (asserts none of `bash, python, write_file, edit_file, push, mcp_call` appear in `schemas({"ro"})`).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** `bash` wraps the command as `cd '<workdir>' || exit 1; <cmd>`; `write_file` refuses denied paths and paths outside `workdir`, `$HOME`, `/tmp`; `edit_file` reads, exact-replaces, writes; `mcp_*` use `taskbridge.MCPClient` with a cached catalog (`mcp_find` = substring + token-overlap ranking over name+description, top 10); `ledger`/`note` implemented in Task A5 (stub returns "unavailable").
- [ ] **Step 4: Run** → PASS. **Step 5: Commit** `feat: tool registry and agent loop`.

### Task A4: Context management

**Files:**
- Create: `stamp/context.py`, `tests/test_context.py`.

**Interfaces:**
- Produces: `class History(cfg)` with `messages: list[dict]`, `append(msg)`, `estimate_tokens() -> int` (chars/3.5 + image blocks at 1,000 each), `maybe_compact(llm) -> bool`: stage 1 at `compact_at_tokens` shrinks tool results older than the last 12 to 400 chars; stage 2 at `hard_compact_at` asks the LLM for a structured summary (`## Done`, `## Key numbers`, `## Open items`) and rebuilds as `[system, task user msg, notes msg, ledger msg, summary msg, last 8 messages]`. `notes: list[str]` and `ledger_text: str` are kept out of band and re-injected.

- [ ] **Step 1: Tests** — `test_stage1_shrinks_old_tool_results_only`; `test_compaction_preserves_notes_and_tail` (after stage 2 the last 8 messages are byte-identical and notes text present); `test_no_compaction_below_threshold`.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `feat: two-stage context compaction`.

### Task A5: Budget, ledger, orchestrator phases

**Files:**
- Create: `stamp/budget.py`, `stamp/ledger.py`, `stamp/orchestrator.py`, `stamp/prompts.py`, `tests/test_budget.py`, `tests/test_ledger.py`, `tests/test_orchestrator.py`.

**Interfaces:**
- Produces: `class Budget(total_sec, start)` with `elapsed_frac()`, `left_sec()`, `phase_deadline(share_end: float) -> float`, **[rev]** `can_start_fix_round(measured_round_sec: float | None) -> bool` = `left_sec() ≥ max(min_fix_share·total, measured_round_sec or 0) + finish_margin_sec`; `record_round(sec)` stores the last Fix+Verify round cost.
- **[rev] One requirement schema.** `stamp/ledger.py` does not define its own rows; it wraps `toolkit.engcalc.register.Requirement` (B1, canonical, ships into the task container): `{id, requirement, kind: "numeric"|"presence"|"clause"|"scope", hard: bool, source: {file, page, clause}, required: str, provided: str, unit: str, check: {mode: "python"|"manual"|"n/a", code: str|None, last_run: str|None}, status: "open"|"met"|"violated"|"n/a", evidence: str, deliverable: str}`. `class Ledger(path="/tmp/stamp/ledger.json")`: `apply(action, **kw)`; `summary_md()`; `open_hard() -> list[Requirement]` (the verifier's input slice); `recompute(toolbox) -> list[str]` runs `check.code` via `hpython` and flips statuses; `to_register_xlsx(path)` delegates to B1.
- **[rev] Orchestrator as an explicit state graph.** `orchestrator.GRAPH: dict[str, list[tuple[Guard, str]]]` where `Guard = Callable[[State], bool]` and `State(budget, ledger, kind, acceptance, verify_result, cfg)`; `run(session)` walks the graph. Edges:
  ```
  recon      → plan        [always]
  plan       → skeleton    [cfg.skeleton_gate] | build [else]
  skeleton   → build       [acceptance.ok or elapsed ≥ share_skeleton_by (directive injected)]
  build      → recompute   [cfg.ledger and a push happened] | verify [builder done or elapsed ≥ share_build_until]
  recompute  → build       [new violations] | verify [builder done or time]
  verify     → fix         [cfg.verify and gaps and budget.can_start_fix_round(last) and rounds < max_fix_rounds] | finalize
  fix        → recompute   [cfg.ledger] | verify [else]
  finalize   → done
  ```
  `kind == "world"` swaps `verify.acceptance` for `verify.world_acceptance` (A7); `kind == "geometry"` sets `share_plan=0.05, share_build_until=0.65` unless overridden. Every edge knob is in `config.py`, so `configs/*.env` (C2) are literal edge toggles and `tools/figures.py` draws figure 1 from `GRAPH`.
- Produces: `orchestrator.run(session)`: `session.final_message` refreshed after each node from `Ledger.summary_md()` + deliverable listing; Finalize calls the acceptance for the task kind (Task A7), kills stray processes (`pkill -f /tmp/stamp || true`), sends `done`.
- `prompts.py`: `SYSTEM_BASE` (< 900 tokens: role, container facts, "compute with code, not by hand", exact deliverable paths, time awareness, no provider tools), `PLANNER`, `BUILDER`, `VERIFIER`, `SKELETON_DIRECTIVE`, `WRAP_UP`; prompts take `{briefing}`, `{playbooks}`, `{deliverables}`, `{ledger}` placeholders.

- [ ] **Step 1: Tests** — `test_phase_deadlines_from_shares` (21600 s → plan ends 1728, skeleton by 4320, **[rev]** build until 12960, verify 2592 long); `test_skeleton_directive_injected_when_missing_at_25pct` (fake acceptance says missing; the next builder user message equals `SKELETON_DIRECTIVE`); `test_early_done_rejected_until_verify_pass`; `test_cancel_mid_exec_sends_done` (fake session raises `taskbridge.Cancelled` from the pending exec future; the `done` path must run from the `except Cancelled` handler, with non-empty final_message); `test_ledger_recompute_flips_status`; `test_final_message_updated_each_phase`; **[rev]** `test_fix_round_guard_uses_measured_cost` (round 1 cost 9 %, 17 % left → round 2 allowed; round 1 cost 14 %, 17 % left → refused); `test_graph_walk_with_edges_disabled` (`ledger=False, verify=False` → path is recon→plan→skeleton→build→finalize); `test_world_kind_uses_world_acceptance`; `test_ledger_rows_are_register_requirements` (round-trip through `Register.to_xlsx` keeps every column).
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `feat: phase orchestrator with budget and constraint ledger`.

### Task A6: Recon, mirror, vision probe, toolkit injection, wheel download

**Files:**
- Create: `stamp/recon.py`, `stamp/workspace.py`, `stamp/inject.py`, `toolkit/__init__.py`, `tests/test_recon.py`, `tests/test_workspace.py`, `tests/test_inject.py`; Modify: `install.sh` (wheel download), `stamp/tools.py` (`view_image` fallback flag).

**Interfaces:**
- Produces: `recon.probe(session, task) -> Briefing(kind: TaskKind, python: str, packages: dict[str,str], has_pip: bool, tree: list[(path,size,kind)], deliverables: list[str], deliverable_roots: list[str], mcp_index: dict|None, total_mb: float, vision_ok: bool, discipline_hint: str)` + `Briefing.markdown()`; deliverable extraction = regex over the instruction for absolute paths and `output/…` relative paths plus any path mentioned with "deliverable", "save", "write", "submit"; always include paths with extensions `.zip .xlsx .docx .md .py .ifc .csv .json .pdf .dxf`.
- **[rev] `TaskKind = "blind" | "world" | "geometry"`** decided deterministically: `world` when `mcp_servers` is non-empty or a listed deliverable is a directory root (`/filesystem/`, `/app/output/`, `.apps_data`); `geometry` when a deliverable ends in `.ifc` or is a `solution.py` whose instruction mentions IFC/routing/clash; else `blind`. `discipline_hint` from keyword counts in the instruction (structural/civil/electrical/mechanical) selects the playbook shortlist. Kind drives time shares (A5), acceptance mode (A7) and whether MCP tools are exposed.
- Produces: `class Workspace(session, workdir, root="$HOME/ws")` with `mirror(max_mb) -> bool`, `push(rel) -> None`, `pull(rel) -> None`. **[rev] Transport:** task side `tar cf - <paths> | split -b 8M - /tmp/stamp/chunks/c.` via `exec`; each chunk is fetched with `read_file` (≤ 10 MB), appended to the extraction stream, and deleted in the task container and harness side as soon as it is consumed; `sha256sum` of the whole stream verified both sides. Push is the reverse with `write_file(append=True)` chunks. Never hold archive + extracted tree together.
- **[rev] Concurrency:** recon runs `mirror`, `inject.ship`, the vision probe and the document graph (A6b) with `asyncio.gather`, bounded by a semaphore of 6 so the 8 in-flight protocol limit is never hit.
- Produces: `inject.ship(session, briefing) -> str` returns site dir; chooses `toolkit/payload-pure.tar` always and `toolkit/wheels/cp3XY/` if the tag matches; sets `/tmp/stamp/site`.
- `install.sh` additions: `for v in 3.10 3.11 3.12 3.13: uv pip download --python-version $v --platform manylinux2014_x86_64 --only-binary=:all: -d /opt/harness/src/toolkit/wheels/cp$v numpy openpyxl ezdxf pypdf pdfplumber python-docx lxml pillow shapely` (skip ifcopenshell/scipy: too large per tag; harness-side only) and build `payload-pure.tar` from pure wheels unzipped.
- Vision probe: one tiny 64×64 PNG sent as `image_url`; 400 → `vision_ok=False`.

- [ ] **Step 1: Tests** — `test_briefing_parses_deliverable_paths` (instruction with `/filesystem/x__blind/output/submission.zip` and "save solution.py under output/" → both listed); `test_mirror_skips_when_too_large`; `test_push_roundtrip_sha_verified` (fake session storing files in a dict); `test_vision_probe_failure_disables_images`; `test_inject_picks_matching_wheel_dir`; **[rev]** `test_task_kind_world_from_mcp_or_roots`; `test_task_kind_geometry_from_ifc_deliverable`; `test_mirror_never_holds_chunk_and_tree` (fake session counts bytes resident; peak < 1.2 × tree size); `test_recon_branches_run_concurrently` (fake session with latency; wall time < sum of branches).
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `feat: recon briefing, task kind, workspace mirror/push, toolkit injection`.

### Task A6b **[rev]**: Document graph (deterministic semantic layer over the input set)

**Files:**
- Create: `stamp/docgraph.py`, `toolkit/engcalc/docgraph_extract.py` (pure extraction helpers, reusable task-side), `tests/test_docgraph.py` (fixtures: 3 tiny PDFs built with pymupdf containing "see S-201", "Detail 3/S-501", "ASCE 7-22 §12.10", a DXF with a text callout, an xlsx with an equipment schedule).

**Interfaces:**
- Produces: `docgraph.build(ws: Workspace, briefing) -> DocGraph` run harness-side on the mirror (no LLM, budget ≤ 90 s, skipped if the mirror failed). Nodes: `file`, `page` (pdf), `sheet` (xlsx), `table`, `dxf_layer`, `dxf_text`, `ifc_storey`, `spec_section`; each node `{id, kind, file, page|sheet, title, bbox?, text_snippet}`. Edges from regex only: sheet refs (`[A-Z]{1,2}-\d{3}`, `detail \d+/[A-Z]-\d{3}`), spec section ids (`\d{2} \d{2} \d{2}`, `§\s*[\d.]+`, `ASCE 7|NEC|ACI 318|AISC 360|ASHRAE` + number), grid labels, equipment tags (`[A-Z]{1,4}-\d{1,4}`) shared between drawings and schedules.
- Produces: `DocGraph.index_md(max_chars=4000)` appended to `briefing.md` (file list with titles, sheet index, spec-section table of contents, top cross-referenced tags); `DocGraph.find(query) -> list[Hit(node_id, file, page, bbox, snippet)]` = substring + token-overlap ranking, top 10.
- Tool `doc_find(query)` (A3 registry, both roles) returns hits formatted so the model can call `view_image(file, page, zoom_box=bbox)` directly.
- Stored at `/tmp/stamp/docgraph.json`; `STAMP_DOCGRAPH=0` disables (ablation E2b).

- [ ] **Step 1: Tests** — `test_sheet_refs_become_edges`; `test_spec_sections_indexed`; `test_equipment_tags_link_schedule_to_drawing`; `test_find_returns_bbox_for_zoom`; `test_index_md_under_4000_chars`; `test_build_respects_time_budget` (fake slow extractor → returns partial graph, no exception).
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `feat: deterministic document graph and doc_find tool`.

### Task A7: Verification (acceptance gate + fresh-context verifier) and Finalize

**Files:**
- Create: `stamp/verify.py`, `tests/test_verify.py`; Modify: `stamp/orchestrator.py` (wire phases 4–6).

**Interfaces:**
- Produces: `async acceptance(session, ws, deliverables) -> Report(ok: bool, items: list[(path, status, detail)])` checking, in the task container via `exec`: exists & size>0; `.zip` → `python3 -c "import zipfile; zipfile.ZipFile(p).testzip()"` + member list; `.xlsx` → harness-side openpyxl open after `pull`, no `#REF!`, sheet names; `.docx` → opens; `.ifc` → ifcopenshell opens, counts `IfcBuildingStorey`; `.py` → `python3 -m py_compile`; `.md/.csv/.json` → parse/non-empty.
- **[rev] World mode:** `async world_acceptance(session, briefing, snapshot_before) -> Report`: at recon, `snapshot(session, roots)` records `{path: (size, mtime)}` under each listed root (via one `find -printf` exec) plus the MCP write count from `Toolbox`; acceptance passes when at least one root changed or an MCP write happened, and `session.final_message` is non-empty and mentions each deliverable root touched. Report lists changed paths (≤ 50) for the final message.
- Produces: `async verifier(agent, briefing, ledger, deliverables, deadline) -> Gaps(passed: bool, items: list[str])` using `VERIFIER` prompt, role `ro`, fresh History. **[rev]** Verifier input is `ledger.open_hard()` + the docgraph index, not the full ledger. The verifier ends by calling a `report_verdict(passed: bool, gaps: list[{requirement_id, file, line, problem}])` tool (schema-forced on the last turn), so parsing is JSON, not regex.
- Finalize: acceptance for the task kind → if a zip deliverable is missing but its intended members exist in `output/`, zip them; refresh final_message; `done`.

- [ ] **Step 1: Tests** — `test_acceptance_checks_every_listed_path`; `test_zip_integrity_failure_reported`; `test_verifier_reads_verdict_tool_call`; `test_verifier_input_is_open_hard_slice`; `test_finalize_builds_missing_zip_from_output_dir`; **[rev]** `test_world_acceptance_uses_snapshot_diff` (no change under roots and no MCP write → fails; one changed file → passes).
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `feat: acceptance gate, fresh-context verifier, finalize`.

### Task A8: Local kit check (build, smoke, mcp, cancel) against the real kit

**Files:** Modify as needed. Create: `docs/runbook.md` (how to run everything locally), `tools/kit.sh` (wrapper: `cd upstream/ple && uv run python -m kit check ../../ --cancel-test`).

- [ ] **Step 1:** Start OrbStack (`open -a OrbStack`; wait for `docker info`). Set `MODEL_PROXY` per `upstream/ple/docs/local-models.md` with a local provider (needs a key: see PROGRESS.md blockers) or `openai-compatible/` pointing at Ollama `gemma-4-26b` if no key.
- [ ] **Step 2:** Run `tools/kit.sh`; fix until stages `submission.yaml, model, files, build, model, listen, smoke, mcp, cancel` all pass (artifacts stage will fail until Phase C).
- [ ] **Step 3:** Record build time and bundle size in `docs/runbook.md` (must be < 30 min, < 2 GiB; expect ~300 MB).
- [ ] **Step 4: Commit** `chore: pass kit check build/smoke/mcp/cancel`.

## Phase B — engineering toolkit (`toolkit/engcalc`, playbooks)

Each module is pure Python unless noted; every public function has a docstring with units **and the standard + clause or textbook it implements** (B9 generates the clause index from these); every task has pytest tests with hand-checked numbers. Spec §3.3.1 lists scope. Implementers: use sonnet-class agents for B1–B3 and B8; opus-class for B4–B7 and B9 (domain correctness matters). **[rev2] Implementer models are Opus 5.5, Sonnet 5.5 and Haiku 5.5 only; Fable is not used.** **[rev] Effort weighting follows the hidden mix (23 Mech / 18 Elec / 9 Civil / 6 Struct): B6, B7a, B7b get the deepest coverage and the most tests; B4 stays at the helper list below and is not extended.**

**[rev] State on disk (2026-12-03):** B1, B2, B3, B5, B6 done and committed; B7 files (`mechanical.py`, `lcc.py`, tests) exist but are untracked and unreviewed; 10 of 18 playbooks exist, untracked. Layout differs from the original plan text: `cad.py` is a facade over `cad_clash.py`, `cad_dxf.py`, `cad_ifc.py`, `cad_route.py`; spillway/Manning live in `hydraulics.py`. Task texts below reflect the real layout.

### Task B1: `units.py`, `register.py`, `selfcheck.py`
- Files: `toolkit/engcalc/{__init__,units,register,selfcheck}.py`, `tests/engcalc/test_units.py`, `test_register.py`, `test_selfcheck.py`.
- Interfaces: `Q(value, unit)` with `+ - * /` enforcing dimension strings (`"kN"`, `"kN/m"`, `"psf"`, `"m"`, `"ft"`…) and `.to("kip")`; conversion table for force, length, area, pressure, moment, mass, flow, power, temperature(delta); `Register` with `to_xlsx(path)`, `to_md()`, `from_ledger(json)`; `selfcheck.check(path) -> (ok, detail)` per extension.
- **[rev] B1 follow-up (new sub-task B1b, after A5 lands):** `register.py` becomes the canonical home of `@dataclass Requirement` with the A5 field set (`id, requirement, kind, hard, source{file,page,clause}, required, provided, unit, check{mode,code,last_run}, status, evidence, deliverable`); `Row` is kept as a thin view for the 7 grader-facing columns `ID, Requirement, Source, Required, Provided, Status, Evidence` (`Source` renders as `file p.N §clause`). `to_xlsx`/`to_md` unchanged in output; `from_ledger` becomes a no-op alias. Test: `test_requirement_roundtrip_json_xlsx`. Commit `refactor(engcalc): single Requirement schema shared with the harness ledger`.
- Tests: `Q(1,"kip").to("kN") == pytest.approx(4.448222)`; adding `kN + m` raises; register xlsx has header row `ID, Requirement, Source, Required, Provided, Status, Evidence`; selfcheck on a corrupt zip returns ok=False.
- Commit `feat(engcalc): units, constraint register, deliverable selfcheck`.

### Task B2: `docs_io.py` (PDF/XLSX/DOCX/CSV/zip)
- Interfaces: `pdf_text(path, pages=None) -> list[(page, text)]` (pymupdf, pypdf fallback), `pdf_tables(path, page) -> list[list[list[str]]]` (pdfplumber), `pdf_render(path, page, dpi=150, box=None) -> bytes PNG`, `pdf_find(path, pattern) -> list[(page, snippet)]`, `xlsx_dump(path) -> dict[sheet -> rows with formulas]`, `xlsx_write(path, sheets: dict, formulas=True)`, `docx_write(path, blocks: list[("h1"|"p"|"table"|"bullets", payload)])`, `docx_text(path)`, `zip_build(path, files: dict[arcname -> src], validate=True)`.
- Tests with tiny generated fixtures (reportlab-free: build PDF via pymupdf, xlsx via openpyxl).
- Commit `feat(engcalc): document I/O helpers`.

### Task B3: `cad.py` (DXF, IFC4 authoring/reading, clash, router)
- Interfaces: `dxf_summary(path) -> dict(layers, counts, extents, texts: list[(layer, text, x, y)])`, `dxf_grid_lines(path) -> list[(label, x0,y0,x1,y1)]`; `IfcBuilder(project_name, units="mm")` with `.storey(name, elevation)`, `.wall(storey, p0, p1, height, thickness)`, `.slab(storey, polygon, thickness)`, `.column(storey, xy, w, d, h)`, `.beam(storey, p0, p1, w, h, z)`, `.duct(storey, path: list[xyz], w, h)`, `.pipe(storey, path, diameter)`, `.tray(storey, path, w, h)`, `.proxy(storey, name, box)`, `.property_set(elem, name, props)`, `.save(path)`; `ifc_summary(path) -> dict`; `clash(path_or_model, pairs=None, tol=0.0) -> list[(guid_a, guid_b, overlap_mm)]` with `ifcopenshell.geom` world coords + trimesh/fcl, AABB fallback; `route_orthogonal(start, end, keepouts: list[box], grid=250, level_z=None) -> list[xyz]` A* on a voxel grid.
- Tests: builder produces a file that `ifcopenshell.validate` passes with 0 issues; two overlapping boxes clash, separated ones don't (world coords regression from research §4); router avoids a keep-out box.
- Commit `feat(engcalc): DXF/IFC authoring, clash check, orthogonal router`. **(done; implemented as `cad.py` facade + `cad_clash.py`, `cad_dxf.py`, `cad_ifc.py`, `cad_route.py`)**

### Task B3b **[rev]**: Scene spec → IFC/DXF compiler, IFC graph, plan-view render, DXF ops
- Files: `toolkit/engcalc/scene.py` (spec schema + compiler), `toolkit/engcalc/cad_graph.py`, `toolkit/engcalc/cad_render.py`, `toolkit/engcalc/dxf_ops.py`, `toolkit/schemas/scene.schema.json`, `tests/engcalc/test_scene.py`, `test_cad_graph.py`, `test_cad_render.py`, `test_dxf_ops.py`.
- Rationale: LLMs writing raw `ifcopenshell.api` code produce plausible-but-invalid models and silent failures (BIM-Edit, "Done Is Not Correct", research 02 §D). A 40-line declarative spec is far easier to get right than 300 lines of API calls, and the compiler owns validation.
- Interfaces:
  - `scene.schema.json`: `{project, units: "mm"|"m", storeys: [{name, elevation}], elements: [{id, type: wall|slab|column|beam|duct|pipe|tray|busway|equipment|proxy, storey, geometry: box{xy,w,d,h}|path{points,w,h|diameter}|polygon{pts,thickness}, system?, props?: {pset: {k: v}}, satisfies?: [requirement_id]}], keepouts: [{box, reason}]}`. Exposed to the model as the parameters schema of an `hpython`-side helper and as a JSON file it writes; prose never.
  - `scene.compile(spec: dict, out_ifc: str, *, validate=True, clash=True) -> CompileReport(ok, ifc_issues: list, clashes: list, element_count, warnings)`; builds through `cad_ifc.IfcBuilder`, runs `ifcopenshell.validate`, `cad_clash.clash`, and writes `satisfies` ids into a `Pset_STAMP_Requirements` property set so the verifier can trace elements to ledger rows.
  - `scene.to_solution_py(spec, path, imports_available: list[str])`: emits a `solution.py` = embedded spec + minimal compiler, importing only what the recon inventory says the task image provides (the grader runs it there; abort with a clear error if `ifcopenshell` is absent and route to `.ifc` deliverable instead).
  - `cad_graph.ifc_graph(path) -> Graph(nodes: {guid: {type, storey, system, bbox}}, edges: containment | system | connectivity)` from `ifcopenshell.util.element` and `util.system`; used by routing (start/end on system nodes) and by the verifier ("every tray segment belongs to a system and a storey").
  - `cad_render.plan_view(ifc_path, storey, out_png, *, highlight: list[guid]=[])` and `cad_render.section(...)`: shapely projection → matplotlib → PNG ≤ 1568 px for `view_image`; `cad_render.dxf_png(dxf_path, out_png, layers=None)` via ezdxf's matplotlib backend.
  - `dxf_ops.apply(dxf_path, ops: list[dict], out_path) -> OpsReport` with ops `add_text{layer,x,y,text,height}`, `move{handle,dx,dy}`, `cloud{bbox,layer}`, `renumber{pattern,start}`, `set_layer{handle,layer}`, `delete{handle}`; re-opens and diffs entity counts per layer after writing.
- Tests: a 2-storey spec with one tray crossing a keep-out compiles, validates with 0 issues, and reports 1 clash; `satisfies` ids appear in the pset; `to_solution_py` output runs in a subprocess and writes an IFC; `ifc_graph` on the builder's test file has storey containment for every element; `plan_view` writes a non-empty PNG with the highlighted element in a distinct colour (pixel check); `dxf_ops.apply` with `add_text` increases TEXT count on the target layer by 1.
- Commit `feat(engcalc): scene spec compiler, ifc graph, plan-view render, dxf ops`.

### Task B3c **[rev2]**: Sculta geometry kernel for all 3D modeling
- Decision (2026-12-09): every 3D solid-modeling step (equipment and part bodies, enclosures, fittings, 3D previews, mesh export, clearance and section queries, dimensioned SVG blueprints) goes through Sculta (`wrong-nebula/sculta`, repo renamed `sculta`, pinned **v0.4.6**): a static musl Rust binary that evaluates the declarative Sculta-Pipe language into watertight solids. Skill reference: `.agents/skills/sculta/SKILL.md`. IFC stays the graded format and is still written by `ifcopenshell` (Sculta has no IFC writer); Sculta owns the geometry, ifcopenshell owns the semantics. 2D plan views (`cad_render.render_plan`) and DXF stay on matplotlib/ezdxf.
- Verified 2026-12-09 in `python:3.12-slim` (linux/amd64): `sculta eval --strict --critique --scene --out scene.obj --render quad.png --draw bp.svg` on a 2-part mm scene took 21 ms and reported `WT=ok NM=0`, volumes, bboxes, `clearance(a,b)` (CONTACT, min_dist 0) and `section(part,z)` (area and perimeter). `.step`, `.glb` and `.obj` export also worked. `sculta lint --json` returns a contact graph. Caveat: `load()` of a multi-part `.obj` with touching parts fails the strict invariant, so pass `union=true` or load the parts separately.
- Licence: Sculta is **GPL-3.0** and the submission must be Apache-2.0. Never commit the binary or its source. `install.sh` downloads it at build time (the network is available then), checks a pinned sha256, and the harness calls it only as a separate process (aggregation, the same pattern as calling any CLI). The README credits Sculta and states its licence.
- Files: `install.sh` (download step), `toolkit/bin/` (gitignored), `stamp/inject.py` (ship the binary), `stamp/recon.py` (record `uname -m`), `toolkit/engcalc/sculta.py`, `toolkit/engcalc/scene.py` (Sculta bridge), `toolkit/engcalc/cad_render.py` (`render_3d`), `toolkit/playbooks/3d-modeling-sculta.md` + `INDEX.md`, `mep-routing-ifc.md`, `site-model-ifc.md`, `tests/engcalc/test_sculta.py`.
- Interfaces:
  - `install.sh`: fetch the v0.4.6 linux musl archives for x86_64 and aarch64 from the `wrong-nebula/sculta` release (upstream kept a legacy asset prefix; the exact names live only in `install.sh`) into `toolkit/bin/<arch>/sculta` and verify sha256 `28716daf052b2cbb61773b75af420fb7f5ccf04e3617fb230baa583d2966fcd4` (x86_64) and `834b47f404d839d8c5e87c5c0948fba8868d5cf6e2d9c7588976b7ae2a8a8e51` (aarch64). This is best effort: a failure warns and does not fail the install.
  - `inject.ship`: when `toolkit/bin/<task arch>/sculta` exists, add it to the payload as `bin/sculta` with mode 0755. The `bash` and `python` tools prepend `/tmp/stamp/site/bin` to `PATH` and set `SCULTA_BIN`.
  - `sculta.find_binary() -> str | None`, which tries `$SCULTA_BIN`, then `<site>/bin/sculta`, then `toolkit/bin/<host arch>/sculta`, then `sculta` on `PATH`. `sculta.run(script, *, out=(), render=None, view="quad", draw=None, scene=True, strict=True, unit=None, timeout=60) -> ScultaReport(ok, ms, unit, parts: {name: {wt, nm, genus, vol, bbox, size}}, queries: list[str], errors: list[str], files: list[str], raw)`, which parses the `OK [..ms] parts=N unit=..` header, the per-part lines, the `query:` lines and `ERR:` lines. `sculta.lint(script) -> dict` (the JSON). `ScultaUnavailable` is raised when no binary is found.
  - `scene.to_sculta(spec) -> str`: compile a scene spec to Sculta-Pipe. Boxes become `box(...)` with `at=` and `z0=`. Each straight run of a path element becomes a box segment (rectangular sections) or a `cyl` segment (pipes), with the elements of one spec id joined by `add` with 0.02-unit overlaps. Slabs become `extrude2d`, and keep-outs become `_keepout_*` helpers. Part names are the spec ids, sanitised to identifiers.
  - `scene.sculta_check(spec, out_dir) -> ScultaReport`: run `to_sculta`, render `quad.png`, export `scene.glb`, and add `clearance(a,b)` queries for every element/keep-out pair whose AABBs are within `tol`. This is a cross-check of `cad_clash`, and the verifier reads both results.
  - Element geometry `{"kind": "sculta", "script": "<Sculta-Pipe>", "part": name}` is for equipment whose body is not a box. The compiler evaluates it, exports `.obj`, and writes it into IFC as an `IfcTriangulatedFaceSet` body on the element. Validation rejects scripts that fail `--strict`.
  - `cad_render.render_3d(spec_or_ifc, out_png, view="quad"|"iso"|..., size=1024)`: Sculta render for `view_image`. For an IFC input, meshes come from `ifcopenshell.geom` and are written as one `.obj` per element, then loaded separately. If Sculta is unavailable, fall back to `render_plan`.
  - Playbook `3d-modeling-sculta.md`: the condensed SKILL.md (language card, through-cut and overlap rules, `--scene`, `units("mm")`, strict verification, recipes for an AHU, a pump skid, a tray run and a transformer pad), plus when to use Sculta and when IFC. Inject `sculta spec` output (about 485 tokens) into the prompt only when the recon TaskKind is geometric (IFC/3D/mesh deliverables).
- Tests (skipped when `find_binary()` is None; `tests/engcalc/conftest.py` also accepts `SCULTA_BIN` pointing at a docker wrapper for macOS): `run` of the AHU+duct script reports 2 parts, `WT=ok`, the volume `4.32e9` mm^3 and the clearance `CONTACT`. `to_sculta` on the B3b 2-storey spec evaluates strict-clean, and the tray crossing the keep-out gives a negative or contact clearance. A `kind: sculta` equipment element produces an IFC that validates with 0 issues and has an `IfcTriangulatedFaceSet`. `render_3d` writes a non-empty PNG. `inject.build_payload` contains `bin/sculta` with mode 0755 when the binary exists.
- Commit `feat(engcalc): Sculta geometry kernel for 3D modeling (B3c)`.

### Task B4: `structural.py`
- Interfaces (US customary and SI variants via `Q`): `asce7_seismic_cs(SDS, SD1, T, R, Ie, TL)`, `asce7_vertical_distribution(V, w: list, h: list, T)`, `asce7_wind_pressure(qz, G, Cp, GCpi)`, `qz(V, Kz, Kzt, Kd, Ke)`, `diaphragm_shear(w_line, L, depth) -> v_unit`, `shear_wall_loads(diaphragm_reactions, wall_lengths)`, `load_combinations(D, L, Lr, S, W, E, method="LRFD"|"ASD")`, `aisc_shape(name) -> dict` (CSV `toolkit/data/aisc_shapes_v16.csv`, columns A, d, bf, tf, tw, Ix, Sx, Zx, Iy, …), `steel_beam_flexure(shape, Fy, Lb, Cb)`, `deck_diaphragm_capacity(gage, span, fastener_pattern, side_lap) -> q_allow` (table-driven with a documented SDI-style simplified table), `footing_bearing_check(P, M, B, L, q_allow)`, `concrete_one_way_shear(Vu, bw, d, fc)`.
- Tests: hand-computed numbers (e.g., Cs for SDS=1.0, SD1=0.6, R=6.5, Ie=1.0, T=0.3 s, TL=8 → 0.1538; **[rev]** state SD1 so the SD1/(T·R/Ie) cap, 0.3077 here, visibly does not govern; add a second case where it does), load-combination table values, AISC W12x26 `Zx == 37.2`.
- Commit `feat(engcalc): structural helpers (ASCE 7, AISC, diaphragm, footing)`.

### Task B5: `geotech.py`
- Interfaces: `terzaghi_qult(c, phi, gamma, B, Df, shape)`, `meyerhof_qult(...)`, `consolidation_settlement(layers: list[dict(H, e0, Cc, Cr, sigma0, sigma_p)], dsigma)`, `elastic_settlement(q, B, Es, nu, If)`, `stress_increase_2to1(q, B, L, z)`, `aggregate_pier_settlement(q, B, Es_matrix, Es_pier, area_ratio, depth)`, `proctor_acceptance(field_density, max_dry_density, spec_pct) -> bool`, `groundwater_uplift_check(...)`; **[rev]** `spillway_capacity`/`weir_discharge`, `manning_Q` live in `toolkit/engcalc/hydraulics.py`.
- Tests with textbook examples (Das) to 2% tolerance.
- Commit `feat(engcalc): geotech, earthwork and hydraulics helpers`. **(done)**

### Task B6: `electrical.py`
- Interfaces: data tables under `toolkit/data/nec_310_16.csv`, `nec_ch9_t9.csv`, `nec_250_122.csv`, `nec_250_66.csv`, `conduit_fill.csv`; functions `ampacity(size, material, insulation_temp, ambient_C, n_ccc)`, `voltage_drop(I, L_ft, size, material, pf, phases, V)`, `size_conductor_for_vd(I, L, V, max_pct, ...)`, `duct_bank_derating(n_ducts, rho_soil, ...)` (simplified Neher–McGrath factor table), `short_circuit_at_bus(V, Z_source, Z_cable)`, `transformer_fla(kVA, V, phases)`, `egc_size(ocpd_A)`, `conductor_cost(size, material, length, unit_costs)`, `one_line_dot(...)` (text one-line for memos).
- Tests: 500 kcmil Cu THHN 75°C → 380 A; voltage drop for 100 A, 200 ft, #2 Cu, 480 V 3φ, pf 1.0, R = 0.19 Ω/kft (Ch. 9 T9, PVC) → √3·100·0.200·0.19 = 6.58 V = **1.37 %** (**[rev]** the earlier "≈ 1.1 %" was wrong; the implemented test is right).
- Commit `feat(engcalc): electrical (NEC tables, VD, ampacity, SC)`. **(done)**
- **[rev] B6b (Electrical depth, 18 hidden tasks):** add `panel_schedule(loads: list[dict]) -> dict` (NEC 220 demand factors, phase balance), `feeder_ocpd(I_calc, continuous_frac)` (NEC 215/240.6 standard sizes), `mv_cable_select(kV, I, insulation, install)` using `mv_ampacity_15kv.csv`, `arc_flash_incident_energy(...)` (IEEE 1584-2018 simplified, flagged as estimate), `interconnection_checks(...)` (utility interconnection review: voltage flicker, fault contribution ratio, protection coordination table), `conduit_fill(conductors: list[(size, insulation)], conduit_type, trade_size) -> pct` from `nec_ch9_t4_t5.csv`. Tests with NEC worked examples. Commit `feat(engcalc): panel, feeder, MV, conduit-fill and interconnection helpers`.

### Task B7a **[rev]**: `mechanical.py` (hydronics, air side, heat rejection, psychrometrics) — 23 hidden tasks, deepest module
- Files: `toolkit/engcalc/mechanical.py` (exists, untracked: review first, then extend; split into `mech_hydronic.py`, `mech_air.py`, `mech_heat_rejection.py` if > 600 lines), tests under `tests/engcalc/test_mechanical*.py`.
- Interfaces: `water_flow_gpm(tons, dT_F)`, `pipe_size_for_flow(gpm, max_fps, max_ft_per_100ft)`, `pressure_drop(gpm, D_in, L_ft, fluid="water", T_F=60)` (Darcy–Weisbach + Colebrook, glycol via CoolProp when present), `pump_power(gpm, head_ft, eff)`, `pump_affinity(...)`, `fan_power(cfm, sp_inwg, eff)`, `fan_laws(...)`, `cooling_tower_range_approach(...)`, `cooling_tower_makeup(evap, drift, cycles)`, `psychro_state(Tdb, RH, P)`, `coil_load(cfm, state_in, state_out)`, `duct_size(cfm, friction)`, `duct_pressure_loss(...)`, `chiller_plant_balance(...)` (kW/ton, COP, part-load table), `expansion_tank(...)`, `flush_velocity_check(D_in, gpm, min_fps=3)` and `passivation_volumes(system_volume_gal, turnovers)` (flush/MOP tasks), `annual_energy(load_profile, eff_curve)`.
- Tests: 100 tons at 10°F ΔT → 240 gpm; psychrometric state against ASHRAE table values to 1 %; Colebrook friction factor vs Moody chart point; tower makeup for 3 cycles.
- Commit `feat(engcalc): mechanical hydronics, air side, heat rejection, psychrometrics`.

### Task B7b **[rev]**: `lcc.py` + `energy.py` (EnergyPlus I/O)
- Files: `toolkit/engcalc/lcc.py` (exists, untracked: review first), `toolkit/engcalc/energy.py`, tests.
- Interfaces: `lcc.npv(rate, cashflows)`, `lcc.annuity(...)`, `lcc.escalate(...)`, `lcc.table(alternatives: dict, years=25, rate, escalation) -> xlsx with formulas`, `lcc.simple_payback(...)`, `lcc.sensitivity(table, param, range)`; `energy.idf_read(path) -> dict[object_type -> list[dict]]` (pure text parser of `.idf`, no EnergyPlus), `energy.idf_summary(path)` (zones, schedules, HVAC loops, design days), `energy.eso_or_csv_totals(path)` (annual kWh/therm from E+ output CSV when present), `energy.bin_method(load_curve, weather_bins)`.
- Tests: NPV of a known series; `lcc.table` xlsx has live formulas (`=NPV(` present) that openpyxl re-reads; `idf_read` parses a 10-object fixture and round-trips object counts.
- Commit `feat(engcalc): life-cycle cost and EnergyPlus file helpers`.

### Task B8: Playbooks
- Files: `toolkit/playbooks/*.md` + `toolkit/playbooks/INDEX.md` (one line each: `name | discipline | deliverable type | input modality | when to load`; **[rev]** this is the taxonomy the planner filters by `briefing.kind` and `discipline_hint`). `stamp/prompts.py` planner gets the filtered INDEX and may `read_file` playbooks (served from the harness filesystem, not the task container, via a `playbook(name)` tool added to `stamp/tools.py`).
- **[rev] Reconcile with disk.** 10 exist (untracked): `device-takeoff, division-26-specs, earthwork-acceptance, footing-design-and-settlement, interconnection-review, lateral-load-path, lv-cable-sizing, mv-conveyance, shoring-and-groundwater, spillway-hydraulics` plus 4 more unlisted above; run `ls toolkit/playbooks` and diff against the spec list of 18. Write the missing ones in this priority (hidden mix): `hvac-lcc`, `piping-flush-mop`, `fire-cfd-review`, `mep-routing-ifc`, `heat-rejection-selection` (new), `chilled-water-plant` (new), `site-model-ifc`, `drawing-revision-package`, `constraint-register`, `memo-writing`. Each `Codes and clauses` section names clause ids in the same format B9 indexes.
- Test: `tests/test_playbooks.py::test_index_matches_files` (exists) and each playbook ≤ 1,200 words with sections `Workflow`, `Codes and clauses`, `Quantities to compute`, `Common agent errors`, `Verifier checklist`; **[rev]** `test_index_rows_have_taxonomy_columns`.
- Commit `feat: discipline playbooks and playbook tool`.

### Task B9 **[rev]**: Code-clause index and `clause_find`
- Files: `tools/build_clause_index.py` (dev-side generator), `toolkit/data/clauses.json` (generated, committed), `toolkit/engcalc/clauses.py`, `tests/engcalc/test_clauses.py`; Modify: `stamp/tools.py` (`clause_find(topic)` tool, both roles).
- Interfaces: the generator parses every public engcalc docstring for `Source:`/`Ref:` lines of the form `<standard> <edition>? §<clause>` (ASCE 7-22 §12.8.1.1, NEC 2023 310.16, ACI 318-19 22.5, AISC 360-22 F2, ASHRAE 90.1-2022 6.5, IEEE 1584-2018) and every playbook `Codes and clauses` section, and writes rows `{clause_id, standard, topic_keywords, functions: [module.fn], playbooks: [name]}`. `clauses.find(topic, k=8)` = token-overlap ranking; returns clause id, one-line topic, functions and playbooks.
- Prompting rule that goes with it (A5 `prompts.py`): when the builder must pick a clause, the planner asks for **one clause decision per turn** with `clause_find` evidence (research 02 trick 8).
- Tests: generator is deterministic (`clauses.json` unchanged when re-run on a clean tree, checked in CI); `find("diaphragm shear")` returns an ASCE 7 §12.10 row pointing at `structural.diaphragm_shear`; every clause id cited in a playbook resolves to at least one row.
- Commit `feat(engcalc): clause index generated from docstrings and playbooks`.

## Phase C — evaluation infrastructure

### Task C1: Local environment wizard and secrets
- Files: `tools/setup_env.sh` (checks OrbStack, `uv`, HF gate, writes `.env.example`), `docs/runbook.md` (update).
- Blockers to resolve with the user (recorded in `docs/PROGRESS.md`): accept the HF dataset gate and set `HF_TOKEN`; provide a Gemini API key (AI Studio) for neon/hydrogen/3.8-flash; optional Anthropic key for the Opus 5.5 judge; start OrbStack with ≥ 8 CPU / 20 GB.
- Steps: run `ollama pull gemma4:26b` (or the closest available tag) for the local model; configure `upstream/ple/kit/model_proxy` with `gemini/` entries; `kit check` → `model` stage passes.
- Commit `chore: local eval environment`.

### Task C2: Ablation runner, cost roll-up, inventory
- Files: `tools/ablate.py`, `tools/cost.py`, `tools/inventory.py`, `tests/test_cost.py`.
- Interfaces: `ablate.py --config NAME --tasks a,b --trials N --model google-cloud/x` reads `configs/NAME.env`, runs `eval/run.py` with `--env-file`, then `cost.py` parses `runs/<run>/results.json` and `trajectory.json` usage into `runs/ledger.csv` rows `{run, config, model, task, trial, score, in, cached, out, usd, seconds, status, failure_class}`; `inventory.py` runs recon only (`STAMP_RECON_ONLY=1`) across all tasks and writes `docs/research/06-task-inventory.md` (python version, pip list size, file types, MCP tool counts).
- `configs/`: `baseline.env` (all edge knobs off: single builder loop), `recon.env`, `docgraph.env` **[rev]**, `ledger.env`, `verify.env`, `full.env`, `full-effort-high.env`, `full-no-vision.env`, `full-1-fix-round.env` **[rev]**. Each file sets only `STAMP_*` edge knobs from A2/A5, nothing else.
- Test: `test_cost_rollup_matches_pricing` on a fixture results dir.
- Commit `feat(tools): ablation runner, cost ledger, task inventory`.

### Task C3: Failure classifier and figures
- Files: `tools/classify.py`, `tools/figures.py`, `writeup/figures/`.
- `classify.py`: per task run, label `no_deliverable | wrong_path | hard_constraint | wrong_clause | unit_error | early_stop | timeout | crash | judge_low | ok` from `grade.json`, trajectory, acceptance logs (heuristics + a manual override CSV `writeup/failure_labels.csv`).
- `figures.py`: (1) architecture SVG **[rev] generated from `orchestrator.GRAPH`** (nodes = phases, edges labelled with their guard and knob; dashed edges are the ones a config disables) so the figure cannot drift from the code, (2) score-vs-cost scatter per config×model with Pareto line and plateau annotation, (3) stacked bars of failure classes per discipline on the 29 dev tasks.
- Commit `feat(tools): failure classifier and figure generation`.

## Phase D — experiments (spec §8)

### Task D1: E0 inventory + first full run on 3 cheap tasks
- Run `tools/inventory.py`; fix recon on surprises. Run `tools/ablate.py --config full --tasks fire-test-validation-memo,lv-cable-sizing,wind-diaphragm-shear --model google-cloud/gemini-4-hydrogen`. Read trajectories; fix harness bugs; record first scores in `docs/PROGRESS.md`.
### Task D2: E1 baseline and E2–E4 ablations on the 12-task subset (neon)
- Subset: 3 structural, 3 civil, 3 electrical, 3 mechanical, mixed grader types. One trial each; commit `runs/ledger.csv`.
### Task D3: E5 effort, E6 vision (subset), decide defaults.
### Task D4: E7 full 29 × 3 trials on neon + hydrogen; 1 trial on 3.8-flash and local gemma-4.
- Choose final `model_api` by spec §9. Export `artifacts/` from the chosen model's best full run (`eval/run.py` default export), run `uv run python -m kit artifacts`.
### Task D5: Engineering-reasoning case study
- Pick one dev task (prefer `seismic-diaphragm-shear` or `lv-cable-sizing`); write `writeup/case-study.md` comparing the trajectory to a licensed engineer's workflow step by step (as SME): where it held, where it shortcut, what skill separated pass/fail.

## Phase E — writeup and submission

### Task E1: Writeup draft (≤ 2,000 words)
- `writeup/draft.md` sections in rubric order with headline finding first: 1 Insight & failure analysis (ablation table, failed ideas), 2 Engineering reasoning (case study), 3 Cross-model table, 4 Efficiency & scaling (figure 2, plateau, headroom), 5 Clarity (figures 1–3, cover image). State judge model and dev-artifact model. Word count check `wc -w ≤ 2000`.
### Task E2: Final repo and Kaggle submission
- Create GitHub repo `ple-stamp` (public or private + ple-submission app), copy `docs/research` summaries into `README.md`, squash history, commit `artifacts/` + `submission.yaml` (neon) in one commit, `uv run python -m kit check` → "ready to submit", `git rev-parse HEAD` into the writeup top, attach repo under Project Links, submit the Writeup on Kaggle (the user clicks Submit; the harness cannot).
- Update `docs/PROGRESS.md` to complete; delete the "PLE continue" scheduled task.

---

## Self-review notes
- Spec coverage: §3.1 → A5/A7; §3.2 → A3/A6/A6b; §3.3 → A6/B1–B9; §3.4 → A2/A4; §3.5 → A2; §4 → A7; §5 → A3 deny-list; §6 → A1; §7 → C1–C3; §8 → D1–D4; §9 → D4; §10 risks → A6 (vision/pip), B3 (router), A2 (rate limits), E2 (squash).
- Types: `Reply/ToolCall/Usage` (A2) used by A3/A4; `Briefing` (A6, with `kind`) consumed by A5 graph guards, prompts and A7; `Requirement` (B1b, canonical) used by `Ledger` (A5), A4 (`ledger_text`), A7 verifier slice, B3b `satisfies`; `DocGraph` (A6b) consumed by A3 `doc_find`, A5 prompts, A7 verifier; `Workspace` (A6) consumed by A3 tools, A6b, A7 acceptance.
- Review Focus items each map to a named test in A3, A4, A5, A6, A7 (items 6 and 7 added in the revision).
- **[rev] Order of execution from here:** **[rev2] B3c (Sculta) runs next, before D1 resumes.** A3 → A4 → A5 (incl. B1b) → A6 → A6b → A7 → A8, then B7a/B7b review → B6b → B3b → B8 → B9 → B4, then C/D/E. Experiments add `docgraph` as its own ablation point (E2b) between E2 and E3.
- **[rev] Deliberately not adopted:** RDF/OWL/rdflib, vector or embedding search, runtime LLM-built knowledge graphs, multi-agent debate or best-of-n, CadQuery/OpenSCAD/STEP, LangGraph-style frameworks. Reasons: 2 CPU / 4 GB / no network, Pareto cost axis, dev-set SD of 0.3–1.8 pts, and no grader reads those formats.
