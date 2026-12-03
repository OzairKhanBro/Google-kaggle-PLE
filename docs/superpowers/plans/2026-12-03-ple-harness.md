# STAMP harness for PLE — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship a Kaggle-ready PLE submission repo (`ple-stamp`): a phase-structured, self-verifying engineering agent harness on `google-cloud/gemini-4-neon`, with committed dev artifacts, ablation data, three figures and a ≤2,000-word writeup, by 2027-01-05.

**Architecture:** Single Python 3.12 process speaking the PLE WebSocket protocol through `taskbridge`; an orchestrator drives Recon → Plan → Skeleton → Build → Verify → Fix → Finalize with hard time gates; heavy engineering compute runs harness-side on a mirrored workspace with a full library stack and deliverables are pushed into the task container; a constraint ledger and a fresh-context verifier target the hard-constraint gate that dominates PLE scoring.

**Tech Stack:** Python 3.12 (uv), `openai` SDK (Chat Completions, streaming), `websockets`, `taskbridge.py` (Apache-2.0, from google-research/ple), numpy/scipy/pandas, ifcopenshell 0.9, trimesh+python-fcl, pymupdf, pdfplumber, openpyxl, python-docx, ezdxf, PyNite, fluids, CoolProp, psychrolib, pytest. Dev side: Docker (OrbStack), `eval/run.py`, LiteLLM proxy from the kit, matplotlib.

**Spec:** `docs/superpowers/specs/2026-12-03-ple-harness-design.md` (read it first). Research: `docs/research/01..05`.

## Global Constraints

- Repo root must contain `submission.yaml`, `serve.py`, `harness.py`, `LICENSE` (Apache-2.0), `artifacts/`; `name: stamp`; `model_api: google-cloud/gemini-4-neon` in the final commit.
- `install` ≤ 30 min, only `/opt/harness` survives, ≤ 2 GiB packed; use `uv venv --python 3.12 /opt/harness/venv`; no `apt` reliance at runtime.
- Serve container: 2 CPU, 4 GB RAM, read-only root, `/tmp` and `$HOME` writable (1 GiB each); listen on `0.0.0.0:$PORT` within 120 s; `ping_interval=None`, `max_size=16*2**20`.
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
- Produces: `class LLM: async def chat(self, messages: list[dict], tools: list[dict], *, effort: str, max_output_tokens: int, tool_choice: str = "auto") -> Reply` where `Reply(text: str, tool_calls: list[ToolCall(id, name, arguments: dict | str)], usage: Usage(input_tokens, cache_read_tokens, output_tokens), finish_reason: str, raw_message: dict)`; `LLM.cost_usd: float` accumulator; `pricing.price(model_name: str, usage: Usage) -> float` using the frozen table in `docs/research/05-kaggle-page-intel.md` §1; `config.Config` dataclass loaded from env with fields: `model_name, base_url, api_key, effort_plan="high", effort_build="medium", effort_verify="high", max_output_tokens=32000, compact_at_tokens=180000, hard_compact_at=400000, result_chars=20000, share_plan=0.08, share_skeleton_by=0.20, share_build_until=0.70, share_verify=0.12, min_fix_share=0.15, finish_margin_sec=300, vision="auto", mirror_max_mb=600, fake_llm=False`.
- Consumes: `session.usage(...)` from taskbridge.

- [ ] **Step 1: Tests** — `test_pricing_neon_example` (1,000,000 in / 200,000 cached / 50,000 out → `3.0*0.8 + 0.15*0.2 + 15*0.05 = 3.18`); `test_usage_reported_per_call` (fake stream with `usage` chunk → `session.usage` called once with the right ints); `test_retries_on_429_then_succeeds` (fake raises 429 twice; backoff patched to 0); `test_400_not_retried`; `test_effort_passed_as_reasoning_effort`; `test_claude_route_adds_cache_control` (when `model_name.startswith("claude")`, system and last user content carry `cache_control`).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `stamp/llm.py` using `AsyncOpenAI(base_url, api_key, max_retries=0, timeout=1800)`, streaming with `stream_options={"include_usage": True}`, assemble tool calls from deltas, backoff `(5,15,30,60,120)` on 408/409/429/5xx/connection/dropped streams, 400 remediation copied from `upstream/ple/sample_submissions/custom-openai/serve.py` (window size learn, `max_completion_tokens`→`max_tokens`, drop `reasoning_effort`), `FAKE_LLM` mode that replays a scripted list of replies from `STAMP_FAKE_SCRIPT` (JSON path). Log each call `{phase, effort, in, cached, out, usd, secs}` via `session.log`.
- [ ] **Step 4: Run tests** → PASS. **Step 5: Commit** `feat: llm adapter with usage, retries and frozen pricing`.

### Task A3: Tool registry and agent loop

**Files:**
- Create: `stamp/tools.py`, `stamp/agent.py`, `stamp/paths.py` (deny-list + workdir resolution), `tests/test_tools.py`, `tests/test_agent.py`.

**Interfaces:**
- Produces: `class Toolbox(session, cfg, ws: Workspace | None)` with `schemas(roles: set[str]) -> list[dict]` and `async call(name, args: dict, deadline: float) -> ToolResult(text: str, images: list[bytes] = [])`; tools per spec §3.2: `bash, python, hpython, read_file, write_file, edit_file, view_image, push, pull, mcp_find, mcp_call, ledger, note`. Roles: `"ro"` (read-only subset: `bash` with a read-only guard is NOT included; `read_file, view_image, hpython(readonly=True), mcp_find, ledger(read), note`), `"rw"` (all).
- Produces: `class Agent(llm, toolbox, cfg, session)`, `async run(system: str, user: str, *, role: str, effort: str, deadline: float, stop_when: Callable[[Reply], bool] | None) -> str` returning the final text reply; appends `[time left: Nm]` to every tool result; emits `tool_choice="none"` + wrap-up message when `deadline - now < 240`.
- `paths.deny(path) -> bool` true for segments `tests`, `reference`, `ground_truth*`, `grader*`, `.plebench`.

- [ ] **Step 1: Tests** — `test_bash_cwd_and_truncation` (fake session returns 50 KB output → result middle-cut to 20k chars and spilled file path mentioned); `test_bad_tool_args_returns_error_result` (arguments `"{not json"` → ToolResult text starts with `error:`); `test_denied_path_refused` (`read_file("/app/tests/x")` → refusal, no session call); `test_agent_appends_time_left`; `test_agent_wrap_up_when_near_deadline` (fake LLM asked with `tool_choice="none"` on the last call); `test_ro_role_has_no_write_tools`.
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
- Produces: `class Budget(total_sec, start)` with `elapsed_frac()`, `left_sec()`, `phase_deadline(share_end: float) -> float`, `can_start_fix_round() -> bool`.
- Produces: `class Ledger(path="/tmp/stamp/ledger.json")` rows `{id, text, source, hard: bool, check: "python"|"manual"|"n/a", check_code: str|None, status: "open"|"met"|"violated"|"n/a", evidence: str}`; `apply(action, **kw)`; `summary_md() -> str`; `recompute(toolbox) -> list[str]` runs `check_code` via `hpython` and flips statuses.
- Produces: `orchestrator.run(session)`: implements spec §3.1 table and hard rules; `session.final_message` refreshed after each phase from `Ledger.summary_md()` + deliverable listing; Finalize calls `verify.acceptance` (Task A7), kills stray processes (`pkill -f /tmp/stamp || true`), sends `done`.
- `prompts.py`: `SYSTEM_BASE` (< 900 tokens: role, container facts, "compute with code, not by hand", exact deliverable paths, time awareness, no provider tools), `PLANNER`, `BUILDER`, `VERIFIER`, `SKELETON_DIRECTIVE`, `WRAP_UP`; prompts take `{briefing}`, `{playbooks}`, `{deliverables}`, `{ledger}` placeholders.

- [ ] **Step 1: Tests** — `test_phase_deadlines_from_shares` (21600 s → plan ends 1728, skeleton by 4320, build until 15120, verify 2592 long); `test_skeleton_directive_injected_when_missing_at_25pct` (fake acceptance says missing; the next builder user message equals `SKELETON_DIRECTIVE`); `test_early_done_rejected_until_verify_pass`; `test_cancel_mid_exec_sends_done` (fake session raises `Cancelled` inside exec; `done` frame with non-empty final_message observed); `test_ledger_recompute_flips_status`; `test_final_message_updated_each_phase`.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `feat: phase orchestrator with budget and constraint ledger`.

### Task A6: Recon, mirror, vision probe, toolkit injection, wheel download

**Files:**
- Create: `stamp/recon.py`, `stamp/workspace.py`, `stamp/inject.py`, `toolkit/__init__.py`, `tests/test_recon.py`, `tests/test_workspace.py`, `tests/test_inject.py`; Modify: `install.sh` (wheel download), `stamp/tools.py` (`view_image` fallback flag).

**Interfaces:**
- Produces: `recon.probe(session, task) -> Briefing(python: str, packages: dict[str,str], has_pip: bool, tree: list[(path,size,kind)], deliverables: list[str], mcp_index: dict|None, total_mb: float, vision_ok: bool)` + `Briefing.markdown()`; deliverable extraction = regex over the instruction for absolute paths and `output/…` relative paths plus any path mentioned with "deliverable", "save", "write", "submit"; always include paths with extensions `.zip .xlsx .docx .md .py .ifc .csv .json .pdf .dxf`.
- Produces: `class Workspace(session, workdir, root="/tmp/ws")` with `mirror(max_mb) -> bool`, `push(rel) -> None`, `pull(rel) -> None` (tar+base64 over `exec`, 8 MB chunks, verified by `sha256sum` both sides).
- Produces: `inject.ship(session, briefing) -> str` returns site dir; chooses `toolkit/payload-pure.tar` always and `toolkit/wheels/cp3XY/` if the tag matches; sets `/tmp/stamp/site`.
- `install.sh` additions: `for v in 3.10 3.11 3.12 3.13: uv pip download --python-version $v --platform manylinux2014_x86_64 --only-binary=:all: -d /opt/harness/src/toolkit/wheels/cp$v numpy openpyxl ezdxf pypdf pdfplumber python-docx lxml pillow shapely` (skip ifcopenshell/scipy: too large per tag; harness-side only) and build `payload-pure.tar` from pure wheels unzipped.
- Vision probe: one tiny 64×64 PNG sent as `image_url`; 400 → `vision_ok=False`.

- [ ] **Step 1: Tests** — `test_briefing_parses_deliverable_paths` (instruction with `/filesystem/x__blind/output/submission.zip` and "save solution.py under output/" → both listed); `test_mirror_skips_when_too_large`; `test_push_roundtrip_sha_verified` (fake session storing files in a dict); `test_vision_probe_failure_disables_images`; `test_inject_picks_matching_wheel_dir`.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `feat: recon briefing, workspace mirror/push, toolkit injection`.

### Task A7: Verification (acceptance gate + fresh-context verifier) and Finalize

**Files:**
- Create: `stamp/verify.py`, `tests/test_verify.py`; Modify: `stamp/orchestrator.py` (wire phases 4–6).

**Interfaces:**
- Produces: `async acceptance(session, ws, deliverables) -> Report(ok: bool, items: list[(path, status, detail)])` checking, in the task container via `exec`: exists & size>0; `.zip` → `python3 -c "import zipfile; zipfile.ZipFile(p).testzip()"` + member list; `.xlsx` → harness-side openpyxl open after `pull`, no `#REF!`, sheet names; `.docx` → opens; `.ifc` → ifcopenshell opens, counts `IfcBuildingStorey`; `.py` → `python3 -m py_compile`; `.md/.csv/.json` → parse/non-empty.
- Produces: `async verifier(agent, briefing, ledger, deliverables, deadline) -> Gaps(passed: bool, items: list[str])` using `VERIFIER` prompt, role `ro`, fresh History; parses `PASS` or numbered list.
- Finalize: acceptance → if a zip deliverable is missing but its intended members exist in `output/`, zip them; refresh final_message; `done`.

- [ ] **Step 1: Tests** — `test_acceptance_checks_every_listed_path`; `test_zip_integrity_failure_reported`; `test_verifier_parses_pass_and_gaps`; `test_finalize_builds_missing_zip_from_output_dir`.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `feat: acceptance gate, fresh-context verifier, finalize`.

### Task A8: Local kit check (build, smoke, mcp, cancel) against the real kit

**Files:** Modify as needed. Create: `docs/runbook.md` (how to run everything locally), `tools/kit.sh` (wrapper: `cd upstream/ple && uv run python -m kit check ../../ --cancel-test`).

- [ ] **Step 1:** Start OrbStack (`open -a OrbStack`; wait for `docker info`). Set `MODEL_PROXY` per `upstream/ple/docs/local-models.md` with a local provider (needs a key: see PROGRESS.md blockers) or `openai-compatible/` pointing at Ollama `gemma-4-26b` if no key.
- [ ] **Step 2:** Run `tools/kit.sh`; fix until stages `submission.yaml, model, files, build, model, listen, smoke, mcp, cancel` all pass (artifacts stage will fail until Phase C).
- [ ] **Step 3:** Record build time and bundle size in `docs/runbook.md` (must be < 30 min, < 2 GiB; expect ~300 MB).
- [ ] **Step 4: Commit** `chore: pass kit check build/smoke/mcp/cancel`.

## Phase B — engineering toolkit (`toolkit/engcalc`, playbooks)

Each module is pure Python unless noted; every public function has a docstring with units; every task has pytest tests with hand-checked numbers. Spec §3.3.1 lists scope. Implementers: use sonnet-class agents for B1–B3 and B8; opus/fable-class for B4–B7 (domain correctness matters).

### Task B1: `units.py`, `register.py`, `selfcheck.py`
- Files: `toolkit/engcalc/{__init__,units,register,selfcheck}.py`, `tests/engcalc/test_units.py`, `test_register.py`, `test_selfcheck.py`.
- Interfaces: `Q(value, unit)` with `+ - * /` enforcing dimension strings (`"kN"`, `"kN/m"`, `"psf"`, `"m"`, `"ft"`…) and `.to("kip")`; conversion table for force, length, area, pressure, moment, mass, flow, power, temperature(delta); `Register` (rows per spec §3.3.1) with `to_xlsx(path)`, `to_md()`, `from_ledger(json)`; `selfcheck.check(path) -> (ok, detail)` per extension.
- Tests: `Q(1,"kip").to("kN") == pytest.approx(4.448222)`; adding `kN + m` raises; register xlsx has header row `ID, Requirement, Source, Required, Provided, Status, Evidence`; selfcheck on a corrupt zip returns ok=False.
- Commit `feat(engcalc): units, constraint register, deliverable selfcheck`.

### Task B2: `docs_io.py` (PDF/XLSX/DOCX/CSV/zip)
- Interfaces: `pdf_text(path, pages=None) -> list[(page, text)]` (pymupdf, pypdf fallback), `pdf_tables(path, page) -> list[list[list[str]]]` (pdfplumber), `pdf_render(path, page, dpi=150, box=None) -> bytes PNG`, `pdf_find(path, pattern) -> list[(page, snippet)]`, `xlsx_dump(path) -> dict[sheet -> rows with formulas]`, `xlsx_write(path, sheets: dict, formulas=True)`, `docx_write(path, blocks: list[("h1"|"p"|"table"|"bullets", payload)])`, `docx_text(path)`, `zip_build(path, files: dict[arcname -> src], validate=True)`.
- Tests with tiny generated fixtures (reportlab-free: build PDF via pymupdf, xlsx via openpyxl).
- Commit `feat(engcalc): document I/O helpers`.

### Task B3: `cad.py` (DXF, IFC4 authoring/reading, clash, router)
- Interfaces: `dxf_summary(path) -> dict(layers, counts, extents, texts: list[(layer, text, x, y)])`, `dxf_grid_lines(path) -> list[(label, x0,y0,x1,y1)]`; `IfcBuilder(project_name, units="mm")` with `.storey(name, elevation)`, `.wall(storey, p0, p1, height, thickness)`, `.slab(storey, polygon, thickness)`, `.column(storey, xy, w, d, h)`, `.beam(storey, p0, p1, w, h, z)`, `.duct(storey, path: list[xyz], w, h)`, `.pipe(storey, path, diameter)`, `.tray(storey, path, w, h)`, `.proxy(storey, name, box)`, `.property_set(elem, name, props)`, `.save(path)`; `ifc_summary(path) -> dict`; `clash(path_or_model, pairs=None, tol=0.0) -> list[(guid_a, guid_b, overlap_mm)]` with `ifcopenshell.geom` world coords + trimesh/fcl, AABB fallback; `route_orthogonal(start, end, keepouts: list[box], grid=250, level_z=None) -> list[xyz]` A* on a voxel grid.
- Tests: builder produces a file that `ifcopenshell.validate` passes with 0 issues; two overlapping boxes clash, separated ones don't (world coords regression from research §4); router avoids a keep-out box.
- Commit `feat(engcalc): DXF/IFC authoring, clash check, orthogonal router`.

### Task B4: `structural.py`
- Interfaces (US customary and SI variants via `Q`): `asce7_seismic_cs(SDS, SD1, T, R, Ie, TL)`, `asce7_vertical_distribution(V, w: list, h: list, T)`, `asce7_wind_pressure(qz, G, Cp, GCpi)`, `qz(V, Kz, Kzt, Kd, Ke)`, `diaphragm_shear(w_line, L, depth) -> v_unit`, `shear_wall_loads(diaphragm_reactions, wall_lengths)`, `load_combinations(D, L, Lr, S, W, E, method="LRFD"|"ASD")`, `aisc_shape(name) -> dict` (CSV `toolkit/data/aisc_shapes_v16.csv`, columns A, d, bf, tf, tw, Ix, Sx, Zx, Iy, …), `steel_beam_flexure(shape, Fy, Lb, Cb)`, `deck_diaphragm_capacity(gage, span, fastener_pattern, side_lap) -> q_allow` (table-driven with a documented SDI-style simplified table), `footing_bearing_check(P, M, B, L, q_allow)`, `concrete_one_way_shear(Vu, bw, d, fc)`.
- Tests: hand-computed numbers (e.g., Cs for SDS=1.0, R=6.5, Ie=1.0, T=0.3 s → 0.1538), load-combination table values, AISC W12x26 `Zx == 37.2`.
- Commit `feat(engcalc): structural helpers (ASCE 7, AISC, diaphragm, footing)`.

### Task B5: `geotech.py`
- Interfaces: `terzaghi_qult(c, phi, gamma, B, Df, shape)`, `meyerhof_qult(...)`, `consolidation_settlement(layers: list[dict(H, e0, Cc, Cr, sigma0, sigma_p)], dsigma)`, `elastic_settlement(q, B, Es, nu, If)`, `stress_increase_2to1(q, B, L, z)`, `aggregate_pier_settlement(q, B, Es_matrix, Es_pier, area_ratio, depth)`, `proctor_acceptance(field_density, max_dry_density, spec_pct) -> bool`, `groundwater_uplift_check(...)`, `spillway_capacity(weir_type, L, H, C)`, `manning_Q(n, A, R, S)`.
- Tests with textbook examples (Das) to 2% tolerance.
- Commit `feat(engcalc): geotech, earthwork and hydraulics helpers`.

### Task B6: `electrical.py`
- Interfaces: data tables under `toolkit/data/nec_310_16.csv`, `nec_ch9_t9.csv`, `nec_250_122.csv`, `nec_250_66.csv`, `conduit_fill.csv`; functions `ampacity(size, material, insulation_temp, ambient_C, n_ccc)`, `voltage_drop(I, L_ft, size, material, pf, phases, V)`, `size_conductor_for_vd(I, L, V, max_pct, ...)`, `duct_bank_derating(n_ducts, rho_soil, ...)` (simplified Neher–McGrath factor table), `short_circuit_at_bus(V, Z_source, Z_cable)`, `transformer_fla(kVA, V, phases)`, `egc_size(ocpd_A)`, `conductor_cost(size, material, length, unit_costs)`, `one_line_dot(...)` (text one-line for memos).
- Tests: 500 kcmil Cu THHN 75°C → 380 A; voltage drop for 100 A, 200 ft, #2 Cu, 480 V 3φ → ≈ 1.1%.
- Commit `feat(engcalc): electrical (NEC tables, VD, ampacity, SC)`.

### Task B7: `mechanical.py` + `lcc.py`
- Interfaces: `water_flow_gpm(tons, dT_F)`, `pipe_size_for_flow(gpm, max_fps, max_ft_per_100ft)`, `pressure_drop(gpm, D_in, L_ft, fluid="water", T_F=60)`, `pump_power(gpm, head_ft, eff)`, `fan_power(cfm, sp_inwg, eff)`, `cooling_tower_range_approach(...)`, `psychro_state(Tdb, RH, P)`, `duct_size(cfm, friction)`, `annual_energy(load_profile, eff_curve)`; `lcc.npv(rate, cashflows)`, `lcc.annuity(...)`, `lcc.escalate(...)`, `lcc.table(alternatives: dict, years=25, rate, escalation) -> xlsx with formulas`.
- Tests: 100 tons at 10°F ΔT → 240 gpm; NPV of a known series.
- Commit `feat(engcalc): mechanical/HVAC and life-cycle cost`.

### Task B8: Playbooks
- Files: `toolkit/playbooks/*.md` per spec §3.3.1 list + `toolkit/playbooks/INDEX.md` (one line each: when to load). `stamp/prompts.py` planner gets INDEX and may `read_file` playbooks (served from the harness filesystem, not the task container, via a `playbook(name)` tool added to `stamp/tools.py`).
- Test: `tests/test_playbooks.py::test_index_matches_files` and each playbook ≤ 1,200 words with sections `Workflow`, `Codes and clauses`, `Quantities to compute`, `Common agent errors`, `Verifier checklist`.
- Commit `feat: discipline playbooks and playbook tool`.

## Phase C — evaluation infrastructure

### Task C1: Local environment wizard and secrets
- Files: `tools/setup_env.sh` (checks OrbStack, `uv`, HF gate, writes `.env.example`), `docs/runbook.md` (update).
- Blockers to resolve with the user (recorded in `docs/PROGRESS.md`): accept the HF dataset gate and set `HF_TOKEN`; provide a Gemini API key (AI Studio) for neon/hydrogen/3.8-flash; optional Anthropic key for the Opus 5.5 judge; start OrbStack with ≥ 8 CPU / 20 GB.
- Steps: run `ollama pull gemma4:26b` (or the closest available tag) for the local model; configure `upstream/ple/kit/model_proxy` with `gemini/` entries; `kit check` → `model` stage passes.
- Commit `chore: local eval environment`.

### Task C2: Ablation runner, cost roll-up, inventory
- Files: `tools/ablate.py`, `tools/cost.py`, `tools/inventory.py`, `tests/test_cost.py`.
- Interfaces: `ablate.py --config NAME --tasks a,b --trials N --model google-cloud/x` reads `configs/NAME.env`, runs `eval/run.py` with `--env-file`, then `cost.py` parses `runs/<run>/results.json` and `trajectory.json` usage into `runs/ledger.csv` rows `{run, config, model, task, trial, score, in, cached, out, usd, seconds, status, failure_class}`; `inventory.py` runs recon only (`STAMP_RECON_ONLY=1`) across all tasks and writes `docs/research/06-task-inventory.md` (python version, pip list size, file types, MCP tool counts).
- `configs/`: `baseline.env` (phases off: single builder loop, no recon/ledger/verify), `recon.env`, `ledger.env`, `verify.env`, `full.env`, `full-effort-high.env`, `full-no-vision.env`.
- Test: `test_cost_rollup_matches_pricing` on a fixture results dir.
- Commit `feat(tools): ablation runner, cost ledger, task inventory`.

### Task C3: Failure classifier and figures
- Files: `tools/classify.py`, `tools/figures.py`, `writeup/figures/`.
- `classify.py`: per task run, label `no_deliverable | wrong_path | hard_constraint | wrong_clause | unit_error | early_stop | timeout | crash | judge_low | ok` from `grade.json`, trajectory, acceptance logs (heuristics + a manual override CSV `writeup/failure_labels.csv`).
- `figures.py`: (1) architecture SVG (static, drawn with matplotlib patches or hand-written SVG), (2) score-vs-cost scatter per config×model with Pareto line and plateau annotation, (3) stacked bars of failure classes per discipline on the 29 dev tasks.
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
- Spec coverage: §3.1 → A5/A7; §3.2 → A3/A6; §3.3 → A6/B1–B7; §3.4 → A2/A4; §3.5 → A2; §4 → A7; §5 → A3 deny-list; §6 → A1; §7 → C1–C3; §8 → D1–D4; §9 → D4; §10 risks → A6 (vision/pip), B3 (router), A2 (rate limits), E2 (squash).
- Types: `Reply/ToolCall/Usage` (A2) used by A3/A4; `Briefing` (A6) consumed by A5 prompts and A7 verifier; `Ledger` (A5) consumed by A4 (`ledger_text`), A7; `Workspace` (A6) consumed by A3 tools and A7 acceptance.
- Review Focus items each map to a named test in A3, A4, A5, A6, A7.
