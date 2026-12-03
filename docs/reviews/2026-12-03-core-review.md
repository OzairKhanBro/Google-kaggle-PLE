# Core review of `stamp/` against the PLE contracts (2026-12-03)

Scope: `stamp/{llm,tools,tools_docs,agent,context,budget,ledger,orchestrator,prompts,recon,workspace,inject,config,paths}.py`,
`serve.py`, `install.sh`, `submission.yaml`. Contracts: `upstream/ple/docs/{protocol,models,rules}.md`,
`upstream/ple/kit/spec.py`, `docs/research/01-ple-kit-analysis.md` (sections 2-4, 9), intent from
`docs/superpowers/specs/2026-12-03-ple-harness-design.md`. `stamp/verify.py` did not exist at review time and
`stamp/agent.py` was being edited concurrently; line numbers are from the committed versions read today.
Every finding below was traced through the actual code path; pattern-only suspicions were dropped.

Severity: **blocker** = can end a task as a harness fault or lose the entry; **major** = loses score, money
or a phase on a realistic path; **minor** = robustness / spec drift.

---

## Blockers

### B1. Mirror buffers the whole archive in RAM and extracts into tmpfs (OOM in the 4 GB container)
`stamp/workspace.py:103-122`, `stamp/config.py:40` (`mirror_max_mb = 600`).

`mirror()` concatenates every base64 part into one `io.BytesIO` (`buf.write`, line 110), then
`buf.getvalue()` (a second full copy), `base64.b64decode(...)` (third buffer, ~0.75x), then wraps the raw
tar in another `io.BytesIO` and extracts under `/tmp/ws`. For a tree at the 600 MB cap that is roughly
800 + 800 + 600 MB of heap at once, plus the extracted tree on `/tmp`, which is a 1 GiB **tmpfs** whose pages
are charged to the same 4 GB memory cgroup (research 01 section 2.3). The spec (3.3) requires 400 MB max and
"each chunk ... deleted on both sides as it is streamed into extraction, so archive and tree never coexist";
the implementation does neither. An OOM kill of the serve process closes the WebSocket before `done`; if it
happens during recon (before any model output) the task is retried up to three times and then scores 0
(rules.md, Scoring). There is also no deadline on the mirror step (`orchestrator.py:243-262` is outside the
180 s recon `wait_for`).

Fix: (1) lower `mirror_max_mb` to 250 (both tmpfs volumes are RAM); (2) stream: parts are 8,000,000 bytes,
a multiple of 4, so each part decodes independently -- `b64decode` each part and append it to one
`/tmp/stamp/mirror.tgz` file as it arrives (delete the part container-side immediately), then
`tarfile.open(path, "r:gz")` (streams from disk) and unlink the archive; peak extra = one part; (3) put
`_mirror_and_inject` under its own `asyncio.wait_for` (e.g. 10 min) so a slow transfer cannot eat the
build budget.

---

## Major

### M1. Model-visible subprocess inherits the gateway API key (public-repo leak + fair play)
`stamp/tools.py:256-258` (`env = dict(os.environ)`), used by `hpython` and by `ledger.recompute`
(`stamp/ledger.py:155`, model-written `check_code`).

`hpython` runs model-written code harness-side with `OPENAI_API_KEY`, `MODEL_API_KEY`,
`ANTHROPIC_API_KEY`, `GEMINI_API_KEY` and `OPENAI_BASE_URL` in its environment. A model debugging an import
failure with `print(os.environ)` (common) puts the key into the tool result, hence into the history, the
`log` frames, `serve.log` and `artifacts/<task>/trajectory.json`, which is committed to the public entry;
`kit check` refuses entries containing key-like strings (research 01 section 9), and the key is leaked. The
same env also lets model code call the model endpoint directly, bypassing `usage` reporting (rules.md, Fair
play: "usage reported honestly").

Fix: build the subprocess env from a whitelist (`PATH`, `HOME`, `LANG`, `MPLBACKEND`, `PYTHONPATH`,
`TMPDIR`) and explicitly drop any name ending in `_KEY`, `_API_KEY`, `_BASE_URL` and the `*_PROXY` variables.

### M2. Image blocks are never shrunk or evicted; request bodies grow without bound
`stamp/agent.py:114-119` (images appended as `image_url` data URIs in a `user` message),
`stamp/context.py:106-116` (`_stage1` only shrinks `role == "tool"` string content),
`stamp/context.py:85-86` (an image is counted as a flat 1,000 tokens).

Every `view_image` result (PNG up to 1568 px, typically 0.5-3 MB, ~0.7-4 MB base64) stays verbatim in the
append-only history until stage-2 compaction, which triggers only at an *estimated* 400k tokens, i.e. after
hundreds of images. Thirty drawing views (normal for the MEP-routing and device-takeoff tasks) mean
30-100 MB of JSON re-sent on **every** model call for the rest of the build: harness heap (json dumps +
SDK copy), egress proxy throughput, latency, and a real risk of the gateway's request-size limit (a 400,
which counts against the harness). Stage 1 never helps because images live in `user` messages.

Fix: in `_stage1`, for messages older than `KEEP_RECENT`, replace each `image_url` part with
`{"type": "text", "text": "[image dropped at compaction: <where>]"}`; encode renders as JPEG q=80 (3-5x
smaller) except for line drawings; count images by actual byte length / 4 in `estimate_tokens`; cap
images per tool batch (e.g. 4).

### M3. Harness-side reads are unbounded in RAM (`hpython` output, structural fallback, workbook/IFC loads)
`stamp/tools.py:265` (`proc.communicate()`), `stamp/tools.py:268-269` (`proc.kill()` only kills the direct
child), `stamp/tools.py:298-302` (raw-file fallback), `toolkit/engcalc/docs_io.py:78`
(`load_workbook` without `read_only`), `toolkit/engcalc/cad_ifc.py:247` (`ifcopenshell.open` of the whole
file), `stamp/tools.py:201-206` (spill files with no cap).

`proc.communicate()` accumulates all stdout in memory; a model loop that prints inside a 600 s window can
produce gigabytes before the timeout fires and kill the serve process (B1 consequences). On timeout only the
direct child is killed, so a `multiprocessing`/`subprocess` fan-out keeps running against the 2 CPUs. The
structural fallback reads the entire file (`fh.read()` then `.decode`, then `splitlines`, then the
line-numbered join in `read_file`) -- for a mirrored 300 MB IFC that is 4-5 copies in RAM; `_truncate`
then writes the whole text to `/tmp/stamp/out/<n>.txt` (tmpfs = RAM) before cutting.

Fix: read the subprocess stream incrementally and kill at a byte cap (e.g. 8 MB) with
`start_new_session=True` + `os.killpg`; in `read_file` refuse structured/raw files over ~50 MB with a hint to
use `hpython`; use `load_workbook(read_only=True)` in `xlsx_dump`; cap the spill file at the same 8 MB.

### M4. Vision probe deliberately provokes a 400 on text-only models; `vision_ok` defaults on
`stamp/recon.py:291-319`, `stamp/config.py:50`, `stamp/orchestrator.py:231-232`.

rules.md counts "an invalid request to the model (such as one answered with `400`)" as a harness failure,
and research 01 (section 4) records that 400s count against the entry in Stage 2. For a model without image
input the probe guarantees exactly one such 400 per task, and with `STAMP_PHASES` excluding `recon` (the
ablation configs) `vision_ok` stays `True` and the first `view_image` produces the 400 mid-build instead.
Harmless on `gemini-4-neon` (the declared model), costly on the cross-model table in spec section 8.

Fix: a static capability map keyed on `MODEL_NAME` (vision: `gemini*`, `claude*`, `llama-4-maverick`,
`gemma-4-26b`; text-only: `gpt-oss-120b`; unknown: probe); never send image parts when the map says
text-only; keep the probe only for unknown names.

### M5. Compaction thresholds are not model-aware: guaranteed context-full 400s on 131k-window models
`stamp/config.py:30-31` (`compact_at_tokens = 180000`, `hard_compact_at = 400000`),
`stamp/llm.py:364-366` (the 400 becomes `ContextFull`).

`gpt-oss-120b` has a 131,072-token window (research 01 section 4; `custom-openai` compacts at 90k); Gemma
and Llama are also well under 400k. The harness only learns the window from the 400's error text
(`_learn_context`), so each such model is driven into at least one 400 per long task before compaction
ever runs. The remedy path works (force compaction, one retry), but the 400 has already been counted.

Fix: a per-model window table (`gemini-4-*`: 1,048,576; `claude-opus-5-5`: 200k/1M per gateway; `gpt-oss`:
131,072; defaults for the rest) and derive `compact_at = 0.55 x window`, `hard_compact_at = 0.75 x window`
minus `max_output_tokens`, overridable by the env knobs.

### M6. Tool timeouts are clamped to `deadline - 30 s`, but the wrap-up turn needs 240 s
`stamp/tools.py:37,192-195` (`DEADLINE_MARGIN = 30`), `stamp/agent.py:28,66-74` (`WRAP_UP_SEC = 240`).

A `bash`/`python`/`hpython` call issued with 630 s left is allowed 600 s and returns with 30 s to the phase
deadline; `Agent.run` then appends the wrap-up message and calls the model with `deadline` 30 s away, which
is cut off (`CutOff`, `_chat` returns `None`) and the phase returns `last_text` -- empty if the builder never
spoke before. Consequences: `state.build_text` empty, so the `final_message` carries no summary (rubric
tasks read it); for the verifier, no verdict, so no fix round. The same shortfall exists for every call
longer than 240 s started inside the last 270 s.

Fix: clamp tool timeouts to `deadline - WRAP_UP_SEC - DEADLINE_MARGIN` once `left < WRAP_UP_SEC +
MAX_TIMEOUT`, or let the wrap-up call run against `deadline + min(120, margin)` (the finish margin is 300 s
and Finalize needs well under 60 s of it).

### M7. Dangling `tool_calls` left in the builder history after a wrap-up or `stop_when`
`stamp/agent.py:78-84`.

The assistant reply is appended to the history (line 78) *before* the loop decides to return. On the
wrap-up turn (`wrap` true) or when `stop_when(reply)` fires, a reply that still carries `tool_calls` is
returned unexecuted, leaving `assistant(tool_calls)` with no matching `tool` messages. The builder history
is reused across build -> NOT_DONE -> fix rounds (`orchestrator.py:341-349`), so the next turn sends
`assistant(tool_calls)` directly followed by `user`, which Gemini (via LiteLLM) and strict OpenAI-compatible
gateways reject with a 400 ("function call turn must be followed by a function response"); that 400 is not
remediable, so `_complete` raises, the run ends via `Orchestrator.run`'s error path and the remaining fix
rounds are lost. `tool_choice: "none"` makes the wrap-up case uncommon but not impossible, and
`stop_when` makes it the normal path for any forced-verdict tool.

Fix: before returning with unexecuted calls, append one `{"role": "tool", "tool_call_id": id, "name":
name, "content": "not executed: wrap-up / stop"}` per call (and for `stop_when`, execute or stub them).

### M8. `taskbridge.Cancelled` is swallowed in the tool loop
`stamp/agent.py:105-108` (`except Exception` around `toolbox.call`), `stamp/taskbridge.py:75`
(`class Cancelled(Exception)`), `stamp/orchestrator.py:136-139` (`_GatedLLM` raises only for build phases).

`Toolbox.call` re-raises `Cancelled` (tools.py:185) but `Agent._execute` converts it into an
`error: ... Cancelled` tool result and continues. After a `cancel` frame or a socket close during the plan
or verify phase, the loop issues another model call (money, up to 1,800 s idle) until taskbridge's 2 s
grace + `work.cancel()` forces it; the orchestrator's `_refresh("cancelled")` is never reached, so the
`done` sent by taskbridge carries a stale "run still in progress at phase 'plan'" caveat instead of the
cancel summary. On the timeout path the damage is limited (the phase deadline has passed, so the loop
exits on the next iteration), but protocol.md section 4 asks to "catch `cancel` and immediately send `done`".

Fix: add `except (taskbridge.Cancelled, asyncio.CancelledError): raise` before the broad `except` in
`_execute`, and make `_GatedLLM.chat` check `session.cancelled` for every phase, not only `BUILD_PHASES`.

---

## Minor

### m1. `share_build_until` is still 0.70; the spec revision (0.60) was made precisely so a second fix round fits
`stamp/config.py:35`. With `total = 21,600 s`, margin 300, verify 12 %, `min_fix_share` 15 %: build ends at
15,120 s, verify at 17,712 s, fix 1 until 18,708 s, verify 2 ends at `final_deadline` (21,300 s), and
`can_start_fix_round()` then sees 300 s < 3,240 s, so `max_fix_rounds = 2` is unreachable. Set the default
to 0.60 (spec 3.1 rev) or compute it from the other shares.

### m2. `_finalize` can raise `TaskError` out of `Orchestrator.run`'s own error handler
`stamp/orchestrator.py:191-199, 428-442`. `_exists` calls `session.exec` unguarded; an `ok: false` result
(container out of PIDs/memory, exactly the finalize-time scenario) raises `TaskError`, which escapes
`run()`'s `except Exception` block (the call to `_finalize()` is inside it). taskbridge still sends
`done` with the previous `final_message`, but that message was last refreshed before Finalize and says
"run still in progress". Wrap `_exists` in `try/except Exception -> None` and call `_refresh("error")`
before `_finalize()` as well as after.

### m3. `pkill -f /tmp/stamp` matches the evaluator's own `bash -c` / `timeout` wrapper
`stamp/orchestrator.py:461`. The wrapper's argv contains the command text, so `pkill -f` kills its own
parent shell; the result comes back as a non-zero/`timed_out` exec (ignored, so harmless) and the intended
stray processes (whose cmdline may not mention `/tmp/stamp` at all) are not what gets killed. Use
`pkill -f '^python3? .*/tmp/stamp/' ; pkill -f '/tmp/stamp/site'` guarded with `-x`/anchors, or better,
record the PIDs the `python` tool spawns (`echo $$ > /tmp/stamp/pids/...`) and kill those.

### m4. Extra request per `write_file`
`stamp/tools.py:309-311`. protocol.md: "`write_file` creates missing parent directories automatically";
the `mkdir -p` exec is an unnecessary round trip (and a second 30 s timeout) on every write.

### m5. `estimate_tokens` is O(history) JSON serialisation before every model call
`stamp/context.py:78-93`, called from `agent.py:73`. At 400k estimated tokens that is ~1.4 MB of
`json.dumps` per step; fine today, but it will become noticeable once M2's image accounting counts bytes.
Cache per-message sizes on append.

### m6. `install.sh` wheel step is unverified
`install.sh:24-33` uses `uv pip download`; the failure is swallowed (`|| echo`), so if the subcommand or
flags differ in uv 0.11.23 the `python` tool silently ships no compiled wheels. Confirm in the `kit check`
build log that `toolkit/wheels/cp3xx` is populated, or fall back to `python -m pip download`.

### m7. `WRAP_UP` template in `prompts.py:118` is dead code; `agent.py` uses its own `WRAP_UP_MESSAGE`.

---

## Verified as correct (no finding)

- Protocol frames: `taskbridge.serve_forever` uses `max_size = 16 MiB`, `ping_interval=None`
  (`taskbridge.py:662`); every request has an `id`; tool calls run sequentially (`agent.py:104-113`), so
  the 8-in-flight limit cannot be hit; `done` or `error` is always sent by `_session`
  (`taskbridge.py:580-636`), including after an unhandled exception (`done` if `final_message` is set,
  which `Orchestrator.run` sets first thing at line 179).
- Cancel handling: `_session` gives the handler 2 s, cancels it, waits 6 s, and sends `done` -- within the
  10 s window even in the M8 case.
- Exec timeouts: `Toolbox._timeout` clamps to `1..600` and to the phase deadline; `taskbridge._seconds`
  clamps again (`taskbridge.py:486-508`). Phase deadlines all go through `Budget.phase_deadline` /
  `deadline_in`, capped at `final_deadline = start + total - margin`, `margin = clamp(300, 60, 15 % of total)`.
- No HTTP-400 bait in the request: no `temperature`/`top_p`/`top_k`, `tool_choice` only `auto`/`none`
  (`llm.py:430`), `reasoning_effort` only `low|medium|high` (config defaults; valid for Gemini 4, Claude and
  gpt-oss; the upstream sample sends `max`/`high` the same way), `max_completion_tokens` with the
  `max_tokens` fallback copied from `custom-openai`, output ceiling learned from the error text and never
  below 1,024, no provider-hosted tools in any schema (`tools.py:130-168`), Claude `cache_control` on the
  system prompt and newest message only (2 breakpoints).
- 400 handling is bounded: each remedy flips a one-shot flag or strictly halves the output limit (floor
  1,024), so `_complete` cannot loop; a 400 is never resent unchanged (models.md).
- Usage reporting: `input_tokens = prompt_tokens` (cached included), `cache_read_tokens =
  prompt_tokens_details.cached_tokens`, `output_tokens = completion_tokens` (`llm.py:462-471`), sent as
  non-negative ints via `positive_int` (`taskbridge.py:393-416`). Local pricing (`pricing.py`) subtracts
  cached from input before charging.
- Streaming with `stream_options.include_usage`; client `timeout=1800` matches the egress idle limit;
  partial streams are discarded on retry (`_stream` returns a fresh accumulator each attempt).
- Fair play: `paths.deny` blocks `tests`, `reference`, `.plebench`, `ground_truth*`, `grader*` in every file
  tool, the mirror (`workspace.py:80-83`) and the tree probe (`recon.py:173-176`); no task ids or dev-task
  text in `prompts.py`; the only outbound path is the OpenAI client to `OPENAI_BASE_URL`; no key-like
  strings in `stamp/`, `toolkit/`, `serve.py`, `install.sh`, `submission.yaml` (regex scan).
- `submission.yaml` validates against `kit/spec.py`: name matches `NAME_RE`, keys are a subset of `KEYS`,
  `{src}` only where allowed, `env.STAMP_EFFORT_BUILD` is a quoted one-line string not in `RESERVED`,
  `serve` is a real command line.
- Serve start-up: `serve.py` imports only `stamp.orchestrator` and its pure-Python dependencies
  (`openai`, `websockets`); `pymupdf`, `PIL`, `ezdxf`, `ifcopenshell`, `openpyxl` are imported lazily inside
  tool calls (`tools_docs.py`), so the port is bound within seconds; `install.sh` byte-compiles so the
  read-only `/opt/harness` needs no `.pyc` writes.
- Edit of files over 10 MB cannot truncate them: `Session.read_file` raises `TaskError` on `truncated`
  (`taskbridge.py:262-266`) before `edit_file` writes anything back.
