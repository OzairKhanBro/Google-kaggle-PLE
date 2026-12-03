# 01 - PLE competition kit analysis (google-research/ple)

Compiled 2026-12-03 from a fresh clone of https://github.com/google-research/ple at commit
`5cf736f8b6e6f28eea71cae52de0c3bedaa88fa2` (2026-11-23, "Add Gemini 4 Carbon, Neon, and Hydrogen to the..."),
checked out read-only at `/Users/Apple/Documents/repo/personal/keggle-gcp-harnedd/upstream/ple`.
Nothing from the clone was executed. Sources: repo docs and code (primary), the Hugging Face dataset tree
API (public even though file contents are gated), ple-bench.com, the Kaggle overview/discussion pages
(rendered in Chrome), and the Google Cloud pricing pages. Kaggle-side detail lives in
`05-kaggle-page-intel.md`; this file is the kit contract.

Correction to the brief: there is **no `physical-engineerings-last-exam/` subtree and no
`submission-template/` folder** in the repo. The whole repo *is* the kit. The Kaggle page's link
`https://github.com/physical-engineerings-last-exam/submission-template` points at a separate GitHub
org/repo (not fetched; the ple-bench guide says it uses the `pi-opus` layout with `serve.py` +
`harness.py`). Samples live in `sample_submissions/`.

---

## 1. Repo layout

```
README.md                 quick start, model list, benchmark table
pyproject.toml            name "plebench"; deps pyyaml, websockets>=13, python-dotenv, huggingface-hub>=1.31,<2; requires-python >=3.10
docs/protocol.md          WebSocket serve protocol v1 (section 3 below)
docs/rules.md             entries, scoring formula, fair play
docs/models.md            the 11 models, env vars, tips
docs/artifacts.md         artifacts/ layout, limits, manifest.json, fallbacks
docs/local-models.md      running an openai-compatible model you serve (local only)
eval/run.py               dev-set runner (4072 lines); eval/README.md; eval/dev_set.yaml (29 tasks, deliverable paths)
kit/__main__.py           `python -m kit {check,validate,build,up,artifacts,models}`
kit/check.py              readiness check (smoke, mcp, cancel, model probe, key scan)
kit/build.py              builder image + bundle packing;  kit/builder/Dockerfile
kit/stack.py              serve + egress container stack (docker run flags)
kit/egress.py             the egress proxy (pure-asyncio Python, NOT gost)
kit/relay.py              evaluator-side protocol implementation (exec/read/write/http in task container)
kit/protocol.py           frame limits + validation;  kit/spec.py submission.yaml rules;  kit/models.py model env
kit/harbor_agent.py       Harbor agent wrapping relay;  kit/harbor_docker.py;  kit/replay_agent.py (artifact regrade)
kit/export.py, capture.py artifacts/ export and change detection
kit/model_proxy/          LiteLLM proxy for local runs: config.yaml, start.sh, effort_default.py, judge_fallback.py
kit/compose/*.yaml        gost readTimeout override for Harbor's verifier proxy
sample_submissions/       taskbridge.py (shared client lib) + 8 entries: minimal, plan-verify, node-protocol,
                          custom-openai, local-model, hermes-opus, pi-opus, agy-gemini
```

Dev tasks are NOT in the repo: `eval/run.py` downloads them from the gated HF dataset
`google/physical-engineerings-last-exam` (`tasks/<id>/`, pinned by `tasks_revision:
b3857a3fea39a695e18f845d4a88f29442e96e75` in `eval/dev_set.yaml`; dataset `main` was at
`9ca4de83...` on 2026-11-25) into `~/.cache/plebench/tasks/<commit>/`. Requires `HF_TOKEN` after
accepting the gate (no train/distill, no exposure to evaluated models, no redistribution).

---

## 2. What a submission must provide (the contract)

### 2.1 Files at repo root

| File | Requirement |
|---|---|
| `submission.yaml` | required, <= 16 KiB, keys only `name, model_api, model_base_url, install, serve, env` (unknown keys refused; `secrets:` and `egress:` explicitly "removed") |
| `serve.py` (any language really) | the `serve` command must start a WebSocket server on `0.0.0.0:$PORT` within 120 s |
| `artifacts/` | exported by `eval/run.py`; graded separately; stripped from the build |
| `LICENSE` | Kaggle requires Apache-2.0 or MIT (kit does not check) |
| `harness.py` | Kaggle page says "serve.py / harness.py"; kit only needs whatever `serve` names |

`submission.yaml` (`kit/spec.py`):
```yaml
name: my-harness            # regex [a-z0-9][a-z0-9-]{1,38}
model_api: google-cloud/claude-opus-5-5
install: >-                 # optional; runs ONCE at build time as root, with internet; {src} -> /opt/harness/src
  uv venv --python 3.12 /opt/harness/venv
  && uv pip install --python /opt/harness/venv/bin/python -r {src}/requirements.txt
serve: /opt/harness/venv/bin/python {src}/serve.py    # required; {src} and {port} filled; $PORT also set
env:                        # optional, quoted strings only, one line, no ${...}, never a key
  LOG_LEVEL: "info"
```
Reserved (cannot be set in `env`): `PORT, HOME, USER, HTTP_PROXY, HTTPS_PROXY, ALL_PROXY, NO_PROXY,
NODE_USE_ENV_PROXY` and all model vars (`MODEL_API, MODEL_NAME, MODEL_BASE_URL, MODEL_API_KEY,
OPENAI_BASE_URL, OPENAI_API_KEY, ANTHROPIC_BASE_URL, ANTHROPIC_API_KEY, GOOGLE_GEMINI_BASE_URL,
GEMINI_API_KEY`). `{src}`/`{port}` placeholders; `${src}` is left to the shell.

### 2.2 Build container (install step)

- Image `debian:bookworm` (`kit/builder/Dockerfile`) + `ca-certificates curl git xz-utils build-essential python3`.
  `uv 0.11.23` at `/opt/harness/bin/uv`, Node `v22.23.3` at `/opt/harness/node`. Env in the image:
  `PATH=/opt/harness/bin:/opt/harness/node/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin`,
  `UV_PYTHON_INSTALL_DIR=/opt/harness/python`, `UV_PYTHON_PREFERENCE=only-managed`,
  `UV_TOOL_DIR=/opt/harness/uv-tools`, `UV_TOOL_BIN_DIR=/opt/harness/bin`, `UV_LINK_MODE=copy`,
  `UV_CACHE_DIR=/tmp/uv-cache`, `npm_config_cache=/tmp/npm-cache`, `HOME=/tmp/build-home`.
- Repo cloned (with `.git` and public-https submodules, no LFS) to `/opt/harness/src`; `install` runs as
  root via `bash -eo pipefail`, cwd `/opt/harness/src`, **30 min wall clock** (`BUILD_TIMEOUT_SEC = 1800`),
  with internet. Local build limits: `--cpus min(8,ncpu) --memory min(16GiB) --pids-limit 4096 --ulimit fsize=8GiB`.
- After install: `.git` removed, `chmod -R u-s,g-s,a+rX`, `chown 0:0`, and ONLY `/opt/harness` is tarred
  into the bundle. **`apt-get` installs are discarded.** `python3 -m venv` is wrong (symlinks to Debian
  python outside `/opt/harness`); use `uv venv --python 3.12 /opt/harness/venv` so Python lands in
  `/opt/harness/python`.
- Bundle limits: 2 GiB packed, 8 GiB unpacked, no file > 8 GiB, filenames/symlink targets <= 1024 chars,
  200,000 members, symlinks must resolve inside `/opt/harness`. Repo with `.git` history <= 1 GiB.
- Folders named `artifacts`, `artifact`, `dev-artifacts`, `dev_artifacts`, `devartifacts` (any case) at repo
  root and `runs/<x>/artifacts/` are stripped from the bundle (`ROOT_ALIAS_RE = (dev[-_]?)?artifacts?`).
- pip at install time: yes (internet). pip at runtime: **no** (egress proxy allows only the model host;
  "runtime package downloads are blocked"; DNS disabled per ple-bench guide).

### 2.3 Serve container (per task)

`docker run -d --network <internal,isolated-gateway> --network-alias serve --user 1000:1000 --read-only
--tmpfs /tmp:rw,exec,nosuid,size=1g,mode=1777 --tmpfs /home/harness:rw,exec,nosuid,size=1g,uid=1000,gid=1000
--cap-drop ALL --security-opt no-new-privileges --cpus 2 --memory 4g --pids-limit 512
-e PORT=8765 -e HOME=/home/harness -e USER=harness -e HTTP_PROXY=http://egress:3128 (also HTTPS_PROXY,
ALL_PROXY, lowercase variants) -e NO_PROXY="" -e NODE_USE_ENV_PROXY=1 --env-file <model vars> <image>
bash -c '<serve>'` with `WORKDIR /opt/harness/src`. Image = builder image + bundle, so uv and node are on
PATH at serve time, but `/opt/harness` is root-owned read-only. Only `/tmp` and `/home/harness` are
writable (1 GiB each, `exec` allowed). stdout/stderr -> `serve.log`. Python available = whatever you put in
`/opt/harness` (Debian `python3` 3.11 exists in the base image but has no packages).

### 2.4 Egress proxy (the only network path)

`kit/egress.py`, `python:3.12-slim`, `--memory 256m --pids-limit 256`, port 3128. Allowed: the declared
model host(s) only (`host:443`), DNS-resolved to public IPs; CONNECT requires TLS ClientHello SNI == host
(else TLS alert `unrecognized_name`). Plain `http://` only to allow-listed hosts (locally:
`host.docker.internal:4000` exception for the LiteLLM proxy). `MAX_CONNECTIONS = 256`, `IDLE_SEC = 1800`
(connection with no bytes either way for 30 min is closed), `CONNECT_TIMEOUT_SEC = 20`, head <= 64 KiB.
Exhausting its 256 MiB memory is YOUR fault (task ends as harness outcome).

### 2.5 Task container

The task's own image (per task `environment/Dockerfile`; many are 17 GB "world" images), **no network**,
2-4 CPUs / 4-12 GB per `task.toml`, pids 4096 locally. Your `exec` runs `bash -c` as the task user in
`workdir` (`/app` or `/filesystem`), wrapped in `timeout -k 5 <t>` under a Python cutter that keeps a
66,666-byte head + 33,189-byte tail of combined stdout+stderr (100 KB cap) and inserts
`... [the middle of this output was cut] ...`. Each exec is tagged `PLEBENCH_EXEC_ID=<uuid>`; on cancel
and before export the evaluator kills every process with that marker (so `env -i` background processes
survive and can corrupt deliverables during export; stop them yourself).

### 2.6 Hard limits summary

| What | Limit |
|---|---|
| Startup | WS accepted on `0.0.0.0:$PORT` within 120 s (clock for the 6 h starts at connect attempt) |
| Task time | `agent_timeout_sec` 21600 (6 h) for every task; then `cancel`, 10 s grace |
| Frame | <= 16 MiB UTF-8 text, one JSON object; > 20 malformed frames ends session |
| In-flight requests | 8 (semaphore evaluator-side; 9th blocks reading, including a trailing `done`) |
| exec | default 120 s, max 600 s (`exec_timeout_sec`), clamped to time-left minus 2 s; output 100 KB; cmd > 100 KB goes via temp file |
| read_file | 10 MB (`truncated: true` beyond) |
| write_file | 10 MB per call; `append: true` for more; mkdir -p automatic |
| http | only task `mcp_servers` URLs; 10 MB body each way; no redirects followed |
| log | 20,000 chars |
| usage | ints 0..2^53-1; <= 16 distinct model names |
| final_message | 1 MiB (truncated) |
| deliverables exported | <= 95 MiB/file, 2,000 files + 256 MiB per task, 512 MiB + 10,000 files total; trajectory.json <= 32 MiB |

---

## 3. WebSocket protocol v1 (verbatim schemas, `docs/protocol.md` + `kit/protocol.py`)

Evaluator connects to your server (one connection per task) and sends first:
```json
{
  "type": "task", "protocol": 1, "session": "3f2c9a1e0b7d4c55",
  "instruction": "<the task, verbatim>",
  "workdir": "/app",
  "limits": {"agent_timeout_sec": 21600, "exec_timeout_sec": 600,
             "max_output_bytes": 100000, "max_write_bytes": 10000000},
  "mcp_servers": [{"name": "apps", "url": "http://127.0.0.1:8000/mcp/", "transport": "streamable-http"}]
}
```
`agent_timeout_sec` = time remaining when sent (ceil, min 1) or `null`. `mcp_servers` usually `[]`.

Requests (harness -> evaluator), each with your `id` (non-empty string <= 128 chars, valid UTF-8), each
answered by exactly one `{"type":"result","id":...}`:

| Request | Result fields |
|---|---|
| `{"type":"exec","id":"1","command":"ls -la","timeout_sec":120}` | `exit_code, output, truncated, timed_out` (`timed_out` -> `exit_code` 124) |
| `{"type":"read_file","id":"2","path":"/app/data.csv"}` | `ok, content_b64, size, truncated` |
| `{"type":"write_file","id":"3","path":"/app/out/report.md","content_b64":"...","append":false}` | `ok, size` |
| `{"type":"http","id":"4","method":"POST","url":"http://127.0.0.1:8000/mcp/","headers":{...},"body_b64":"..."}` | `ok, status, headers, body_b64, truncated` |

Failure to carry out a request -> `{"type":"result","id":..,"ok":false,"error":"..."}` (task continues).
Malformed frame (bad JSON, unknown type, missing/null `id|command|path|url|content_b64`, empty strings,
NUL/invalid UTF-8, write > 10 MB, http URL not under an MCP server, bad `usage` numbers) -> `ok:false`
if `id` answerable, and counts toward the 20. Optional fields may be omitted or `null`. `http` methods:
GET POST DELETE PUT PATCH HEAD OPTIONS; hop headers (`host, content-length, transfer-encoding, connection,
keep-alive, upgrade, te, trailer, proxy-*`) dropped. URL rules: exact server URL, `url?query` (only if
server URL has no query), or sub-path; `.`/`..` segments, `\`, `%2F`, `%5C`, `;` refused.

One-way (no reply, no slot):

| Message | Meaning |
|---|---|
| `{"type":"log","text":"..."}` | appended to run log |
| `{"type":"usage","model":"...","input_tokens":1200,"output_tokens":300,"cache_read_tokens":0}` | token usage for one model call |
| `{"type":"done","final_message":"..."}` | normal end; `final_message` goes to the grader |
| `{"type":"error","message":"..."}` | early end; deliverables already written are still graded |

Evaluator -> harness at deadline: `{"type":"cancel","reason":"timeout"}`; in-flight requests are answered
`ok:false, "cancelled: the time is up"`; socket kept open 10 s for a `done` (a `done` in that window counts,
`done_after_cancel`). Closing the socket or crashing before `done`/`error` = harness outcome (graded as is).
Run `websockets.serve(..., max_size=16*2**20, ping_interval=None)` (or `ping_timeout` > longest command).

MCP over `http`: Streamable HTTP JSON-RPC POSTs (`initialize`, `notifications/initialized`, `tools/list`,
`tools/call`) with `Accept: application/json, text/event-stream`, reuse `Mcp-Session-Id`, send back
`MCP-Protocol-Version` from `initialize` (`taskbridge.MCPClient` uses `2025-06-18`), handle JSON or SSE
replies. Tool catalogs can be ~500 KB (hundreds of tools). GET (server-initiated SSE) cannot be relayed.

Minimal server (from docs):
```python
async def session(ws):
    task = json.loads(await ws.recv()); n = 0
    async def call(request):
        nonlocal n; n += 1
        await ws.send(json.dumps({**request, "id": str(n)}))
        while True:
            m = json.loads(await ws.recv())
            if m.get("type") == "cancel": raise TimeoutError
            if m.get("type") == "result" and m.get("id") == str(n): return m
    ...
    await ws.send(json.dumps({"type": "done", "final_message": summary}))
async with websockets.serve(session, "0.0.0.0", int(os.environ["PORT"]), max_size=16*2**20, ping_interval=None): ...
```

`sample_submissions/taskbridge.py` (1528 lines, copied into every Python sample) implements all of this:
`run(solve)`, `Session.exec/read_file/write_file/http/log/usage/time_left()`, `Session.final_message`
(sent automatically on cancel or exception; `done` is sent even after an exception if `final_message` is
non-empty, else `error`), `Cancelled`, `TaskError`, `Relay(session)` (loopback HTTP bridge
`http://127.0.0.1:<port>/<token>/{exec,read_file,write_file,mcp/<name>/...}` for subprocess agents;
`relay.env()` adds `TASK_RELAY_URL` and `NO_PROXY=127.0.0.1,localhost`), `MCPClient`, `run_process(argv,
session, stop_before_sec=60)` (own process group, SIGTERM then SIGKILL; `time_share(left, reserve,
fraction=0.25)`). Writes are chunked at 4 MiB. It does NOT enforce the 8-in-flight limit; all samples run
tools sequentially.

---

## 4. Model proxy: base URLs, auth, API flavors

Env injected into the serve container (`kit/models.py::environment`):

| Variable | Value for `google-cloud/<id>` |
|---|---|
| `MODEL_API` | `google-cloud/<id>` as written |
| `MODEL_NAME` | `<id>` (e.g. `claude-opus-5-5`), the name to send in requests |
| `MODEL_BASE_URL`, `MODEL_API_KEY` | gateway URL ending `/v1` + the entry's key |
| `OPENAI_BASE_URL`, `OPENAI_API_KEY` | identical to the two above (OpenAI SDK needs no args) |
| `ANTHROPIC_BASE_URL`, `ANTHROPIC_API_KEY` | gateway origin without `/v1` + same key (Claude only) |
| `GOOGLE_GEMINI_BASE_URL`, `GEMINI_API_KEY` | gateway origin without `/v1` + same key (Gemini only) |

Auth: `Authorization: Bearer $MODEL_API_KEY` on the OpenAI route; the Anthropic/Gemini SDKs use their native
headers from the env vars above (the gateway is LiteLLM-compatible; locally it IS LiteLLM 1.90.0 via
`kit/model_proxy/start.sh`: `uv run --no-project --python 3.11 --with 'litellm[proxy,google]==1.90.0'
litellm --config config.yaml --host 0.0.0.0 --port 4000`, `master_key = MODEL_PROXY_KEY`). In evaluation the
key works for the declared model only; other models -> 403. Served routes only: Chat Completions,
Anthropic Messages (`/v1/messages`), Responses API, Gemini `generateContent`/`streamGenerateContent`;
anything else (pass-through, realtime, embeddings...) -> 400.

| `model_api` | Model | APIs | LiteLLM upstream (local proxy) |
|---|---|---|---|
| `google-cloud/gemini-4-argon` | Gemini 4 Argon | OpenAI Chat, Gemini API | `vertex_ai/gemini-4-argon` (global) |
| `google-cloud/gemini-4-carbon` | Gemini 4 Carbon | OpenAI Chat, Gemini API | `vertex_ai/gemini-4-carbon` |
| `google-cloud/gemini-4-neon` | Gemini 4 Neon | OpenAI Chat, Gemini API | `vertex_ai/gemini-4-neon` |
| `google-cloud/gemini-4-hydrogen` | Gemini 4 Hydrogen | OpenAI Chat, Gemini API | `vertex_ai/gemini-4-hydrogen` |
| `google-cloud/gemini-3.8-flash` | Gemini 3.8 Flash | OpenAI Chat, Gemini API | `vertex_ai/gemini-3.8-flash` |
| `google-cloud/gemini-3.1-pro-preview` | Gemini 3.1 Pro (preview) | OpenAI Chat, Gemini API | `vertex_ai/gemini-3.1-pro-preview` |
| `google-cloud/claude-opus-5-5` | Claude Opus 5.5 | OpenAI Chat, Anthropic Messages | `vertex_ai/claude-opus-5-5`, `drop_params: false` (params passed through unchanged, as on the server) |
| `google-cloud/gpt-oss-120b` | gpt-oss 120B | OpenAI Chat | `vertex_ai/openai/gpt-oss-120b-maas` |
| `google-cloud/glm-5.2` | GLM 5.2 | OpenAI Chat | `vertex_ai/zai-org/glm-5.2-maas` |
| `google-cloud/gemma-4-26b` | Gemma 4 26B A4B | OpenAI Chat | `vertex_ai/google/gemma-4-26b-a4b-it-maas` |
| `google-cloud/llama-4-maverick` | Llama 4 Maverick 17B 128E | OpenAI Chat | `vertex_ai/meta/llama-4-maverick-17b-128e-instruct-maas` (us-east5) |

All 11 support tool calling, streamed and not. Non-Claude models get `drop_params: true` (unsupported
params silently dropped). Proxy `request_timeout: 1800`, `num_retries: 3`.

Reasoning defaults (`effort_default.py`, mirrored on the gateway): a request with none of
`reasoning_effort, thinking, output_config, reasoning, chat_template_kwargs` gets the model's highest:
`max` for claude/glm, `high` for gemini/gpt-oss; Llama/Gemma untouched. Gemini-API-route requests to
Gemini 3+ without `thinkingLevel`/`thinkingBudget` get `thinkingLevel: HIGH`. On Gemini 4,
`reasoning_effort` `max`/`xhigh` are mapped DOWN to `high`, `medium` stays medium (Argon reasons less at MAX
than HIGH). Open question on Kaggle (thread 763920, unanswered): leaderboard reference runs used XHIGH for
Neon/Hydrogen, but the kit proxy caps at HIGH. Judge calls (`<model>-judge`) get no effort injection.

Known model constraints (`docs/models.md`):
- Claude Opus 5.5: 400 on `temperature`, `top_p`, `top_k`, `budget_tokens`, `thinking: {"type":"disabled"}`,
  forced tool choice (`required`/named; `any`/`tool` on Messages). Use `auto`/`none`; `max_tokens` ~32000.
  Prompt caching needs explicit `cache_control: {"type":"ephemeral"}` on system prompt + newest message
  (<= 4 breakpoints); otherwise every turn re-processes the full prompt (and is billed as uncached input).
- Gemini 4 Argon: `reasoning_effort` low/medium/high (Gemini API `thinkingConfig.thinkingLevel`); 400 on any
  `thinkingBudget` (even 0); in Chat Completions a `thinking` budget is ignored -> `medium`. Context
  1,048,576 tokens shared across input+thinking+output; max output 65,536.
- gpt-oss 120B context 131,072 (custom-openai sets `COMPACT_AT_TOKENS: "90000"`).
- Reasoning models can be silent for minutes before first token: stream, and keep client idle timeouts
  >= 30 min (egress closes at 30 min idle). If wrapping Claude Code CLI set `API_FORCE_IDLE_TIMEOUT=0`.
- Retry 429/timeouts/5xx/dropped streams/streams without finish_reason with backoff; never retry 400
  unchanged; discard partial responses. 400s count against you in Stage 2; 429/5xx on the sponsored endpoint
  are retried by organizers "without penalty" (Kaggle overview).
- Provider-hosted tools are rejected with 400: Gemini `googleSearch`, `urlContext`, `codeExecution`,
  `googleMaps`, `fileSearch`, `computerUse`, `retrieval`; Claude `web_search`, `web_fetch`, `code_execution`;
  OpenAI `web_search_options`, hosted `web_search/file_search/code_interpreter/computer_use/mcp`;
  `mcp_servers` param. On `/v1/messages` to a non-Claude model, a function tool merely *named* `web_search`
  is also refused (LiteLLM treats it as its web search).
- Rate limits: not documented anywhere in the kit. Only a Kaggle statement that endpoint rate limits/outages
  are retried without penalty. Multimodal input (image_url / inline_data / PDF) support is undocumented
  (open question in Kaggle thread 764206); `agy-gemini` returns images as MCP image blocks to Gemini, which
  suggests it works for Gemini on the native route at least.

Local-only alternatives (`openai/`, `anthropic/`, `gemini/`, `openai-compatible/<model>` + public-https
`model_base_url`, or `--model-base-url http://host:port/v1`) work with `kit check` and `eval/run.py` but
never produce "ready to submit".

---

## 5. The 29 dev tasks

Sources: `eval/dev_set.yaml` (id, domain, grading, deliverables, final_message), `eval/README.md`
descriptions, and the HF tree API listing of `tasks/<id>/` (file names/sizes; contents are gated, so
prompts, rubrics and grader code were NOT read). Every task: `time_limit_min: 360`. Every task folder has
`instruction.md`, `task.toml`, `environment/` (Dockerfile + files), `tests/` (grader).

Three task families are visible from the trees:

1. **"blind" package tasks (12)**: inputs under `environment/filesystem/<slug>__blind/`, deliverable is a
   single `submission.zip` at `/filesystem/<slug>__blind/output/submission.zip` (some also list a
   `/filesystem/filesystem/...` alias path). Graded by `tests/paper_score.py` + `tests/grading/` (checks;
   several also ship `judge.py` + `runtime/judgeclient` for checks-judge). These are the constraint/objective
   tasks scored `s = 0.4 p + 0.6 G O'`. Inputs are PDF drawings/specs, DXF, XLSX, CSV, DOCX, XML, IFC.
2. **"world" rubric tasks (12)**: a full office environment (`environment/tools/mcp_servers/`, ~2,000-3,000
   files of Python/TS MCP apps: documents, spreadsheets, email, CAD) plus `environment/files/`. Deliverables
   `[/filesystem/, /app/output/, /app/tools/.apps_data/]` (i.e. anything written to the filesystem, the output
   folder, or app state via MCP) + `final_message`. Graded by `tests/grader/criteria.json` + `grade.py`
   (LLM rubric, pypdf vendored) with `verifiers/helpers/{snapshot_diff,snapshot_zip,final_answer}.py`.
   `mcp_servers` in the task message is populated for these. 17 GB images; `eval/run.py` pre-builds them.
3. **frontier/geometry tasks (5)**: `data-hall-mep-routing(-offset)` (deliverable `output/solution.py`,
   graded by `dcgen`/`dcgrade` against `reference/ground_truth.ifc`), `data-center-site-model` (deliverable
   `submission/model.ifc`, graded by `geobench` with ifcopenshell/shapely wheels), plus two filesystem-only
   rubric tasks (`fire-test-validation-memo`, `landscape-sheet-revision`: deliverables `/app/files/`).

| # | id | Discipline | One-line | Input files (from tree) | Deliverable | Grader | Difficulty (est.) |
|---|---|---|---|---|---|---|---|
| 1 | data-hall-mep-routing | Mech | Reconstruct a data hall from 7 drawing sheets; clash-free IFC4 routing of cable tray, busway, CHW piping | 7 PNG sheets, 1 py, 1 txt (2.5 MB) | `/app/files/dc_model__hall_seed000_d000__mep_routing/output/solution.py` (script that emits IFC) | checks (dcgrade vs ground_truth.ifc) | very hard (vision from PNG + geometry) |
| 2 | fire-test-validation-memo | Mech | Compare fire-resistance simulation vs furnace test data; Word validation memo | 16 pdf, 6 xlsx, 6 csv, 5 docx, 5 eml, 2 FCStd, txt | `/app/files/` + final_message (docx memo) | rubric | medium |
| 3 | data-hall-mep-routing-offset | Mech | Same as 1 with offset structural grid, cross-aisle, 104 sprinklers | 7 PNG, py, txt | `.../hall_seed005_d100__mep_routing/output/solution.py` | checks | very hard |
| 4 | eor-review-corrections | Struct | Turn EOR markups into an issued drawing revision across two bid packages: dispositions, sheet index, change docs | 69 pdf, 7 csv, 4 xml, 4 xlsx, 4 json, docx, md (18.6 MB) | `submission.zip` | checks-judge (paper_score, register/basis/package checks, judge) | hard |
| 5 | foundation-strategy | Civil | Spread footings vs aggregate piers for six pads from geotech records; design basis, schedule, constraint register | 33 pdf, 5 xlsx, 3 docx, xls, dxf, csv, json (108 MB) | `submission.zip` | checks-judge (fdn_model/fdn_wall/fdn_check, judge) | hard |
| 6 | landscape-sheet-revision | Civil | Incorporate a street-tree comment into a landscape set; verify resubmittal package | 74 pdf, 22 xlsx, 10 eml, 6 docx | `/app/files/` + final_message | rubric | medium |
| 7 | data-center-site-model | Civil | Two-phase data-center campus layout meeting an approval document, as IFC | 2 md, 2 ifc, json, py (64 MB) | `/app/files/frontier__DCBim__p6_002/submission/model.ifc` | checks (geobench constraints/optimize) | very hard (constraint optimization) |
| 8 | engineers-estimate-check | Civil | Audit an engineer's estimate section against plans before surety broker | world: 74 pdf, 28 xlsx + MCP apps | `/filesystem/, /app/output/, /app/tools/.apps_data/` + final_message | rubric | medium |
| 9 | footing-settlement-verification | Civil | Long-term settlement of Block C spread footings on clay; verification memo | world (Birchwood): 37 pdf, 20 xlsx | same world paths | rubric | medium-hard (calc) |
| 10 | solar-supplemental-review | Elec | Supplemental interconnection review memo for a solar app on a feeder | world (ee-w014): 94 csv, 28 pdf, Standards/Queue/Applications | world paths | rubric | medium |
| 11 | solar-witness-test-package | Elec | Witness-test scope + schedule for municipal arrays; list exemptions | same world as 10 | world paths | rubric (site says checks+judge) | medium |
| 12 | frame-extension-method | Civil | Construction method package for a steel frame extension over an occupied floor, vs safety regs | 21 csv, 11 md, 2 ifc (64 MB) | `submission.zip` | checks (paper_score, gradelib) | hard |
| 13 | fire-solve-convergence | Mech | Signed disposition on a non-converging steady-state fire solve | world (Projects/Firm): 16 pdf, 25 txt | world paths | rubric | medium |
| 14 | les-mesh-resolution | Mech | Mesh-resolution basis for an LES fire case to close peer review | same world as 13 | world paths | rubric | medium |
| 15 | mv-conveyance-study | Elec | Conveyance study + cost workbook for seven 13.8 kV circuits | 31 pdf, 14 csv, 11 xlsx, 2 dxf, 2 xml, json (28 MB) | `submission.zip` (xlsx workbook) | checks (paper_score; grading has judge.py) | hard |
| 16 | data-hall-device-takeoff | Elec | Device takeoff from drawing set; priced BOM | 17 png, 13 md, 7 pdf (38 MB) | `submission.zip` | checks (equipment_counts grader) | hard (drawing symbol counting) |
| 17 | division-26-specifications | Elec | Division 26 specs for an Army facility from coordinated design package | 45 .sec (SpecsIntact), 40 pdf, 9 docx, 9 xml, 7 xlsx, 7 ies, dxf, ifc (22 MB) | `submission.zip` (docx specs; grader has docx_io, format/sim checks) | checks | hard (long-form writing + checks) |
| 18 | heat-rejection-life-cycle-cost | Mech | Condenser-water heat rejection replacement + 25-yr LCC | 14 pdf, 10 docx, 6 xlsx, 5 csv, 4 dxf, 4 .cc/.hh, 2 .idf (EnergyPlus) (79 MB) | `submission.zip` | checks (ctphys/econ/register) | hard |
| 19 | cooling-water-flush-plan | Mech | Cleaning/flushing/passivation MOP for a PCW system | 20 pdf, 11 dxf, 10 docx, 7 xlsx | `submission.zip` | checks (pcwphys/register) | medium-hard |
| 20 | wind-diaphragm-shear | Struct | Wind roof-diaphragm shears + shear-wall loads, single-story data hall | 12 pdf, 7 dxf, 6 xlsx, 2 xml, 2 csv, ifc, ply, docx | `submission.zip` | checks (checks/cost/diaphragm, clause_index) | medium-hard |
| 21 | seismic-diaphragm-shear | Struct | Seismic diaphragm shears + shear-wall loads along lateral load path | 15 pdf, 6 dxf, 5 xlsx, 4 json, 2 docx, ply | `submission.zip` | checks (femodel/analysis/bound) | hard |
| 22 | roof-deck-design | Struct | Steel roof deck for gravity + lateral: gage, fastener pattern, diaphragm capacity | 9 pdf, 6 xlsx, 5 dxf, 2 xml, 2 json, ifc, docx | `submission.zip` | checks (deck/diaphragm/loads; judge.py present) | medium-hard |
| 23 | fill-compaction-acceptance | Civil | Do fill compaction tests/records meet the earthwork spec; materials acceptance record | world (Birchwood): 38 pdf, 21 xlsx | world paths | rubric | medium |
| 24 | shoring-design-verification | Civil | Verify revised shoring vs logged groundwater/subsurface before excavation | same world as 23 | world paths | rubric | medium-hard |
| 25 | emergency-spillway-check | Civil | Can the spillway as drawn answer plan-check comment G-4; memo of revisions | world: 37 pdf, 17 xlsx | world paths | rubric | medium |
| 26 | pre-application-capacity-response | Elec | Utility response to pre-application feeder-capacity request; close the case in tracking | world (ee-w014 big): 56 pdf, 35 xlsx, 94 csv | world paths | rubric | medium |
| 27 | permission-to-operate-memo | Elec | Can PTO issue for a PV site on the requested date; open a work package | same world as 26 | world paths | rubric | medium |
| 28 | backfeed-energization-reply | Elec | Reply on backfeed energization date for a community solar site; open work package | same world as 26 | world paths | rubric | medium |
| 29 | lv-cable-sizing | Elec | LV cable schedule for voltage drop, duct-bank ampacity, cost; constraint register + design basis | 14 pdf, 10 dxf, 4 xlsx, 2 csv | `submission.zip` (grader: cable_check, dxf_check, nm_model, judge) | checks-judge | hard |

Totals: 12 `checks`, 14 `rubric`, 3 `checks-judge` (dev_set.yaml); `paper_score.py` present in 12 tasks
(4,5,12,15-22,29). Difficulty column is my estimate from grader type/input modality; no per-task baseline
scores are published. The `-offset`/pair tasks (1/3, 10/11, 13/14, 23/24, 26/27/28) share environments,
so a harness that solves one of a pair has learned the world for the other.

Deliverable-path gotcha: `dev_set.yaml` lists both `/filesystem/<slug>/output/submission.zip` and
`/filesystem/filesystem/<slug>/output/submission.zip` for 4 tasks (eor, foundation, frame-extension,
lv-cable); Kaggle thread 762910 ("dev_set.yaml path quirks", not retrieved due to rate limiting) discusses
this. Write exactly where the instruction says. Judges read `final_message` only for the 14 rubric tasks
(`final_message: true`); for checks tasks it is ignored, and an artifact folder with only
`final_message.md` scores 0 there.

---

## 6. How `eval/run.py` works

- Prereqs: Docker (local daemon only; remote `DOCKER_HOST` refused; `DOCKER_DEFAULT_PLATFORM=linux/amd64`
  forced), `uv`, `harbor==0.20.0 --with websockets`, `HF_TOKEN`, model settings in env or `--env-file`.
- Flags: `submission` | `--url ws://...` (debug a running server; `--name`, `--model`), `--tasks a,b`,
  `--trials N`, `--attempts N` (default 3), `--env-file`, `--model-base-url`, `--out DIR`, `--rebuild`,
  `--tasks-dir DIR`, `--regrade RUN_DIR`, `--no-export`, `--artifacts ENTRY`.
- Concurrency: `trials = max(1, min(len(tasks), ncpu // (task_cpus + 2), mem // (task_mem + 4.25 GiB)))`
  with task cpus/mem = max over selected tasks' `task.toml [environment]` (defaults 2 / 4096 MB; full dev
  set needs 6 CPUs + 16.25 GB per slot, so an 8-CPU box runs 1 at a time). Docker Desktop: give >= 6 CPUs,
  16.25 GB.
- Per-attempt Harbor job (`attempt1..N/job.yaml`): agent `kit.harbor_agent:ServeAgent`, environment
  `kit.harbor_docker:KitDockerEnvironment`, `task-limits.yaml` (fsize 8 GiB, pids `max(4096, 8*cpu)`), every
  task's `[agent] timeout_sec` forced to 21600, image build timeout raised to >= 3600 s. World images
  pre-built as `plebench-task-<id>:<sha>`; build failure -> task unmeasured (`kind="image"`), not fatal.
- Judge: first of `JUDGE_BASE_URL`+`JUDGE_API_KEY` | `MODEL_PROXY_URL`+`MODEL_PROXY_KEY` | the entry's own
  model (local-only entries). `JUDGE_MODEL` default `claude-opus-5-5`; when the judge is the kit proxy the
  runner requests `<model>-judge` (standard effort; a refused Opus 5.5 judge call is re-sent once to Opus 5).
  Verifier containers get `network_mode = "allowlist"`, `allowed_hosts = [judge host]`; localhost judge is
  rewritten to `host.docker.internal` (macOS) / bridge IP (Linux, must bind 0.0.0.0). Verifier gost
  `readTimeout` raised to 3600 s.
- Scoring: `score = clip(reward / reward_scale, 0, 1)` with `reward_scale` from `task.toml [metadata]`
  (default 1). Run score = mean over all 29; unmeasured = 0 and exit code 1.
- Outcome classes: measured (`done`/`error`/AgentTimeout/NonZeroExit with a reward); "not started" (non-zero
  exit AND zero output tokens or no tool/model activity in trajectory, unless context-overflow or
  "Maximum tools limit reached") -> rerun up to `--attempts`; judge grader failed / verifier timeout ->
  regrade by replay up to 3x without re-running the harness; checks grader failure, missing reward, Docker/
  network faults -> full rerun.
- Output: `runs/<name>-<time>/{results.json, export.json, artifacts/, tasks/, attempt1/{harbor.log,
  job.yaml, task-limits.yaml, jobs/dev/<task>__<id>/{result.json, agent/{<name>.txt, serve.log, egress.log,
  trajectory.json}, artifacts/, deliverables/, verifier/{test-stdout.txt, grade.json, grade.log|GRADER_FAILED.txt}}}}`.
  `results.json` rows: `{id, score, reward, measured, status, kind, seconds, trial, tokens:{input,cache,output},
  graded_by, artifact, claimed}`. Token counts are purely what the harness self-reported via `usage`.
- Export to `<entry>/artifacts/`: change detection by comparing a root-run `lstat` listing (size, mode,
  mtime, ctime, inode) before/after, restricted to the task's `deliverables` paths; copies changed regular
  files to `artifacts/<id>/files/<container path without leading />`, `final_message.md`, `deleted.txt`,
  `trajectory.json`, and `manifest.json` (harness tree digest + git blob ids of every exported file). Kills
  `PLEBENCH_EXEC_ID`-tagged processes and runs `[[verifier.collect]]` hooks first.
- `--artifacts <entry>`: regrades committed artifacts in fresh task containers without the harness (what the
  organizers do for the dev score). `--regrade <run>`: re-runs only judge-failed graders with the recorded
  dataset revision.
- `kit check <entry>` stages (stop at first failure): `submission.yaml` -> model settings -> `files` (LF
  endings, no API-key-looking strings via `KEY_RE` for `sk-|sk-ant-|sk-proj-|AIza|gh[pousr]_|hf_|xox[baprs]-`
  + PEM blocks, no LFS, symlinks ok, committed) -> `build` -> `model` (POSTs `{"model":MODEL_NAME,"messages":
  [{"role":"user","content":"Reply with the word OK."}],"max_completion_tokens":512}` through the egress
  proxy from a serve-image container) -> `listen` (120 s) -> `smoke` (task: write `/app/hello.txt` containing
  `HELLO`, 600 s) -> `mcp` (stub server `apps` at `http://127.0.0.1:8000/mcp/` with tool `secret_word`; must
  write `/app/mcp.txt` AND have used at least one `http` request, else warning) -> `cancel` (`--cancel-test`:
  cancel at 45 s, requires `done` after cancel) -> `artifacts`. Smoke/MCP task container is
  `python:3.12-slim --network none --cpus 2 --memory 4g`, `/app` tmpfs 1 GiB. Logs in
  `~/.cache/plebench/<name>/`. "ready to submit" requires all stages ok, artifacts valid+committed, root of
  its own git repo, and a `google-cloud/` model.

---

## 7. Sample submissions (architecture summaries)

Common facts: every Python sample is `taskbridge.run(solve)`; every sample asks for the model's highest
reasoning (`max` claude/glm, `high` others); none sends `temperature`; all keep `session.final_message`
fresh so a cancel still yields a summary; none parallelizes tool calls; no README reports a dev score, cost
or runtime.

### minimal (`google-cloud/gemini-3.8-flash`, 373 lines, openai==3.26.1 + websockets==15.0.1)
Single non-streaming Chat Completions loop. Tools `bash(command)` (120 s), `read_file(path)`,
`write_file(path, content)`. System prompt: "You are an expert engineer working on a task in a Linux
container with no internet access. Your tools act inside it, and bash starts in {workdir}. Read the task and
the files it points to before you start. Compute with code, not by hand. Write each deliverable exactly where
and in the format the task asks, then open it again to check it. When you are done, reply without calling a
tool: a short summary of each deliverable, where it is, and the key results." Claude cache marks on system
+ newest message. `WRAP_UP_SEC = 240` (then `tool_choice: "none"` + "Time is almost up. Stop and reply with
your summary."), `RESULT_CHARS = 20_000` middle truncation, retries `(5,15,30,60,120)` on 408/409/429/5xx,
context-full 400 -> shorten old tool results to 1000 chars, `MAX_NUDGES = 3` for empty/cut replies,
`MAX_OUTPUT_TOKENS` 32000, `[N minutes left]` appended to the last tool result. No MCP support.

### plan-verify (`google-cloud/claude-opus-5-5`, 518 lines)
minimal's loop split into roles with time shares of the total: planner (read-only tools, wraps up when 10%
elapsed) -> worker (all tools, until 25% remains) -> verifier (read-only, fresh conversation, replies `PASS`
or a numbered gap list, until 12.5% remains) -> up to 2 fix rounds (`MIN_STEP_SEC = 120` gate, 240 s final
wrap-up). Prompts quoted in the agent report; worker gets `{task}\n\n## Plan\n{plan}`.

### node-protocol (`google-cloud/claude-opus-5-5`, JavaScript, undici + ws)
Speaks the protocol directly (`WebSocketServer({host:"0.0.0.0", port, maxPayload: 16<<20})`), streams
Chat Completions via `fetch` + `EnvHttpProxyAgent({headersTimeout, bodyTimeout} = MODEL_IDLE_SEC 1800)`,
hand-parsed SSE, keeps signed `thinking_blocks` only, retries non-400 errors, same prompt/tools/wrap-up as
minimal. `install: cd {src} && npm ci --omit=dev`, `serve: node {src}/serve.mjs`.

### custom-openai (`google-cloud/gpt-oss-120b`, 1800 lines) — the full reference harness
`AsyncOpenAI(max_retries=0, timeout=900)`, streaming with `stream_options.include_usage`. Tools `bash
(command, timeout_sec)`, `read_file`, `write_file(append)`, `edit_file(old_text,new_text,replace_all)`, and
MCP: connects to every `mcp_servers` entry, exposes tools as `<server>__<tool>` directly if the catalog
JSON <= 40,000 chars and <= 128 tools, else `mcp_find(query)` + `mcp_call(tool, arguments)` with a
per-server name list in the system prompt. Context: `COMPACT_AT_TOKENS` (default 150000; 90000 for
gpt-oss) -> step 1 truncate older read results (>600 chars -> 400, keep last 12), step 2 notes-based
compaction (summary prompt, keeps system + task + notes + last 6 messages). Auto-remediation on 400s:
learn window size from error text, switch `max_completion_tokens`->`max_tokens`, drop `reasoning_effort`,
shrink output, fall back to Responses API for `gpt-6*`. `FINISH_MARGIN_SEC = 180` (or 1/4 of a short task),
bash timeouts capped so no command overruns the summary window. Env knobs: `MAX_OUTPUT_TOKENS` (32000),
`COMPACT_AT_TOKENS`, `REASONING_EFFORT`. `local-model` is the same file with `model_api:
openai-compatible/gpt-oss-120b`, `model_base_url: https://llm.example.org/v1`, `MAX_OUTPUT_TOKENS: "16000"`.

### pi-opus (Pi coding agent 1.1.0 on Claude Opus 5.5)
`install: npm ci --prefix {src} && uv venv --python 3.12 /opt/harness/venv && uv pip install -r
requirements.txt` (only `websockets==15.0.1`). `harness.py` runs `pi --print --mode json --no-session -nc
-ns -np -na -e task-tools.ts --provider <p> --model <m> --thinking max --append-system-prompt <note>` as a
subprocess, instruction on stdin, `stop_before_sec=90`. `task-tools.ts` re-registers Pi's `read/write/edit/
bash` to call the taskbridge `Relay` (`bash` -> `cd '<cwd>' || exit 1\n<cmd>`, 600 s cap); grep/find/ls
disabled. Provider picked by env: `ANTHROPIC_BASE_URL` -> `api: anthropic-messages` with `COMPAT =
{supportsStrictTools, supportsMidConvoEffort, supportsMidConvoSystemMessages, supportsMidConvoToolChanges:
false}`; `GOOGLE_GEMINI_BASE_URL` -> `google-generative-ai` at `<base>/v1beta`; else `openai-completions`.
Settings: `retry {maxRetries 8, baseDelayMs 2000, maxAgentDelayMs 60000}`, `httpIdleTimeoutMs 3_600_000`,
`cacheWarming: "streaming"`. Unknown models get `{contextWindow:128000, maxTokens:16384}` (README: set
1,048,576/65,536 for Argon and leave `reasoning` unset). Task MCP servers passed to Pi via `mcp.json` as
relay URLs. Usage: `input_tokens = input + cacheRead + cacheWrite`, `cache_read_tokens = cacheRead`.
Appended system note: "You are working on an engineering task. Your tools act on the task's Linux
container, whose working directory is {workdir}; it has no internet access. Read the whole instruction and
the files it points to, put every deliverable exactly where and in the format the instruction asks, and
check what you wrote. When you are done, reply with a short summary of what you delivered and where. You
have about {minutes} minutes in all; leave time to finish the deliverables."

### hermes-opus (Hermes Agent v0.22.2 on Claude Opus 5.5)
`install` clones the pinned tag, verifies commit `d923a5eb...`, `uv sync --locked --no-dev --extra anthropic
--extra mcp --python 3.14` into `/opt/harness/venv`, applies `thinking_patch.py` (so signed thinking blocks
are replayed against the non-official base URL; build fails if the anchor is not found exactly once),
precompiles bytecode. Runs `hermes --yolo chat --query-file task.md --format stream-json --model
$MODEL_NAME --provider anthropic|task-model --ignore-rules --source tool --run-budget N`. A `task_env` plugin
registers a terminal backend that posts to the relay; Hermes's file tools go through the terminal, so they
land in the task container with no rewrite. Output path: <= 33,000 bytes inline else spilled to a temp file
and fetched via `read_file` (10 MB). Config: `max_turns 500`, web/browser/memory/etc. toolsets disabled,
`compression {enabled, threshold 0.85}` with the compaction side-channel rerouted over the OpenAI-compat
URL (Hermes refuses auxiliary Anthropic calls to non-api.anthropic.com hosts), request timeout 3600 s,
stale 1800 s. `run_budget` places Hermes's wrap-up notice ~600 s before deadline; `STOP_BEFORE_SEC = 60`.
`OPENAI_*`/`MODEL_*` are stripped from the subprocess env; key passed as `TASK_MODEL_API_KEY`.

### agy-gemini (Antigravity CLI 1.4.10 on Gemini 3.8 Flash; Gemini only)
`install.sh` downloads the CLI tarball (sha512 verified) to `/opt/harness/bin/agy`. Built-in tools disabled
(`agents/task-agent.md` with `tools: []`); the task container is exposed through `task_mcp.py`, a stdio MCP
server with `shell`, `read_file` (line-numbered, images returned as native MCP image blocks <= 5 MB),
`write_file`, `edit_file`. Task MCP servers added as `serverUrl` with every tool `eager: true` (README: 264
tools ~ +75k input tokens per prompt). Model slug `<MODEL_NAME>-<AGY_EFFORT>` (e.g. `gemini-3.8-flash-high`;
`env: AGY_EFFORT: "high"`); unknown models registered as `gemini-api://models/<name>` with
`maxTokens = max(W-70000, W//2+70000)`, `W = AGY_CONTEXT_WINDOW or 1_048_576`. Watchdog: stall > 2400 s ->
kill; up to 4 resumed runs on the same `--conversation` after stalls/transport errors/429s (backoff
`60*(n+1)` s). ~300-400 MB RAM per session. Prompt text quoted in the agent report (asks for small verified
steps, python3 for calculations, write deliverables early, end with summary).

Cross-cutting lessons: for Claude use the Messages route with cache breakpoints, no strict tools, replay
signed thinking, 30-60 min idle timeouts, widened retries; always report usage with `input_tokens`
including cache reads/writes and `cache_read_tokens` separately; keep `final_message` updated; budget
60-240 s before the deadline.

---

## 8. Scoring and cost

Per-task score in [0,1] = grader reward / `reward_scale`. Constraint/objective tasks (`paper_score.py`):
per deliverable item `s = 0.4 p + 0.6 G O'`, mean over items; `p` = fraction of constraints met, `G` = 1 iff
every hard (safety/feasibility) constraint met (else item capped at 0.4), `O' = clip((O - O_naive)/(1 -
O_naive), 0, 1)` with `O` = 1 at the certified bound (cost minimization: certified lower bound / design
cost), `O_naive` = unoptimized compliant baseline (0 if none). Rubric/checks-judge tasks: LLM judge
(leaderboard uses Claude Opus 5.5 at standard effort). Run score = mean over tasks; no result = 0. Harness
failures (crash, protocol violation, 6 h, a 400 from the model) are the task's outcome but files already
written are graded; "never produced model output" -> rerun up to 3 times.

Stage 2 (Kaggle overview): Top-100 finalists run 3x over 56 hidden tasks (168 runs); ranking by mean score
among entries on the score-vs-cost Pareto frontier; floor 0.138 mean; ties by Stage 1 writeup score then
submission time. HTTP 400s and unrecovered crashes/timeouts count against you; evaluator faults and sponsored
endpoint 429/outages are retried free.

Cost: the overview's "cost calculations can be found here and here" links are
https://cloud.google.com/model-garden/pricing and https://cloud.google.com/model-garden/partner-models/pricing.
Kaggle staff froze the rates for the competition (thread 761530, USD per 1M tokens; "Cached input" = cache
read):

| model_api | Input | Output | Cached input |
|---|---|---|---|
| gemini-4-carbon | 4.00 | 20.00 | 0.20 |
| gemini-4-neon | 3.00 | 15.00 | 0.15 |
| gemini-4-hydrogen | 1.50 | 7.50 | 0.075 |
| gemini-4-argon | 4.00 | 20.00 | 0.20 |
| gemini-3.8-flash | 1.50 | 7.50 | 0.15 |
| gemini-3.1-pro-preview | 2.00 | 12.00 | 0.20 (>200K context: 4 / 18 / 0.40) |
| gemma-4-26b | 0.15 | 0.60 | 0.015 |
| claude-opus-5-5 | 4.00 | 20.00 | 0.20 |
| gpt-oss-120b | 0.09 | 0.36 | n/a |
| glm-5.2 | 1.40 | 4.40 | 0.14 |
| llama-4-maverick | 0.35 | 1.15 | n/a |

ple-bench.com methodology: "Cost per task is calculated from token usage at list prices, including cached
reads." So, per model call: `cost = (uncached_input * P_in + cache_read * P_cached + output * P_out) / 1e6`
where output includes reasoning/thinking tokens (Google bills "response and reasoning" as output; Anthropic
likewise). Averaged per task run over the 168 Stage-2 runs (participant question 762002 asking exactly
this is unanswered). Not in the frozen table: Claude cache *writes* (list $5.00/1M for 5-minute cache on
Vertex) and Gemini 4 explicit cache writes (list = input price * 1.25 from 2027-01-12); assume cache writes
are billed as ordinary input. Whether Stage-2 cost uses gateway-side metering or the harness's `usage`
frames is not stated; the kit only stores self-reported tokens. Reference points from the dev leaderboard
(best harness per model, cost/task): Neon+hermes 0.599 @ $13.01/61 min; Carbon+claude-code 0.553 @
$17.71/121 min; Opus 5.5+claude-code 0.551 @ $17.30/63 min; Hydrogen+pi 0.502 @ $3.82/42 min; Argon+
claude-code 0.473 @ $7.62/62 min; 3.8 Flash+claude-code 0.303 @ $2.43/32 min; GLM 5.2+codex 0.260 @
$14.14; Gemma 4 26B 0.053 @ $0.84; gpt-oss 120B 0.045 @ $0.17; Llama 4 Maverick 0.007. Hidden-set native
harness scores: Neon/agy 0.507, Opus 5.5/claude-code 0.483, Carbon/agy 0.468, Argon/agy 0.406,
Hydrogen/agy 0.401, 3.8 Flash/agy 0.275. Paper: strongest config ~27M tokens and 63 min per task.

---

## 9. Gotchas and surprises

- **No subtree, no template**: the kit is the repo root; `harness.py` is a Kaggle-page convention only.
- **Clock starts at connect**: the 6 h includes your server's startup (up to 120 s) and any time the
  harness spends before the first model call.
- **8 in-flight requests** is enforced evaluator-side with backpressure; a `done` queued behind a 9th request
  waits. taskbridge does not enforce it.
- **exec is a fresh `bash -c` every time**: no `cd`/exports persist; commands > 100 KB are shipped as a
  temp script; output cut is head+tail (66,666 / 33,189 bytes); use files for big outputs.
- **`read_file` > 10 MB fails** (`truncated`); many PDFs/IFCs in the world tasks exceed that -> use exec.
- **Deliverables are detected by listing diff (mtime/ctime/inode)**, not content: touching an unchanged file
  marks it changed; files outside the `deliverables` paths are never exported/graded; symlinks are skipped.
- **Processes you start with `env -i`** escape the evaluator's kill marker and can modify files during export.
- **Egress**: SNI must match host; idle 30 min; 256 MiB memory is your fault if exhausted; plain `http://`
  only to allow-listed hosts; DNS otherwise disabled; `NO_PROXY=""` (so relay/loopback traffic must set
  `NO_PROXY=127.0.0.1,localhost`, as `Relay.env()` does).
- **Provider tools and non-chat routes -> 400**, and 400s are harness faults in Stage 2.
- **Claude via OpenAI-compat route**: `cache_control` must be injected into content blocks (see
  `docs/models.md` `marked()`); forced `tool_choice` and sampling params -> 400.
- **Gemini 4 effort**: kit proxy maps `xhigh`/`max` -> `high`; gateway behaviour for XHIGH unconfirmed.
- **Artifacts fair play**: `artifacts/` and any `*artifact*`-named root folder are stripped from the bundle;
  the harness must never read graders/reference files; committed artifacts are regraded in fresh containers
  and a random dev sample is re-run live in Stage 2 ("entries that fail reproducibility checks or hard-code
  outputs are disqualified"). Kaggle staff allow generating `artifacts/` with a cheaper/local model and then
  switching `model_api` (document it; manifest warning tolerated) - contradicting `docs/rules.md`; see
  `05-kaggle-page-intel.md`.
- **Key scanning**: `kit check` fails on strings matching `sk-`, `sk-ant-`, `sk-proj-`, `AIza`, `gh[pousr]_`,
  `hf_`, `xox[baprs]-` + 20-4000 mixed chars, or PEM private keys, anywhere in the entry (warn under
  `test(s)/fixtures/testdata/vendor/node_modules/site-packages`).
- **Artifacts folder rules**: symlink/submodule/LFS pointer/file > 95 MiB/`..` segments/case-collisions ->
  task scores 0; archives instead of folder, LFS, > 512 MiB/10,000 files -> whole commit refused; every
  committed version of `artifacts/` stays in git history (1 GiB repo cap) -> squash.
- **`trajectory.json`** is written into `artifacts/<task>/` by the exporter and contains the task prompt;
  gated-data terms vs. public repo at competition close is an open question (thread 764058).
- **Judge variance**: LLM-judged scores vary a few points between calls; rubric graders read
  `final_message` + deliverables, and extract text only from `.txt .md .csv .json .yaml .py .html .xml .docx
  .xlsx .pptx .pdf` (other binaries listed by name/size only).
- **World tasks**: `mcp_servers` populated; `tools/list` can be ~500 KB; `agy-gemini` loads 264 tools eagerly
  (~75k tokens/turn) — a catalog/search layer (custom-openai's `mcp_find`) is the cheaper design.
- **Local judge on Linux** must bind `0.0.0.0` (verifier containers reach it via the Docker bridge IP).
- **Non-fatal but score-relevant**: timed verifiers (paper_score tasks) score lower under CPU contention or
  amd64 emulation on Apple silicon.
- **Rate limits / concurrency of the sponsored gateway: undocumented.** In evaluation "your harness may run on
  many tasks at once, each in its own container".
- **Multimodal input support is undocumented**; 4 dev tasks' primary data is PNG drawing sheets
  (mep-routing x2, device-takeoff) or scanned PDFs, so image understanding (or OCR/CAD parsing in the
  container) is a real design decision.

### Kaggle discussion findings relevant to the harness (2026-12-03)

- 762910 (participant): 15/29 dev tasks have `final_message: false`, so text-only answers score 0 unless the
  `.zip` / `solution.py` / `model.ifc` lands at the exact path; the four mirrored
  `/filesystem/...` + `/filesystem/filesystem/...` deliverable paths are real; run all acceptance checks
  atomically right before `done`. Links a stdlib verifier script:
  https://www.kaggle.com/code/monya1/pele-dev-set-audit-and-deterministic-verifiers
- 764097 (participant, no reply yet): `data-hall-mep-routing` grader appears inconsistent with the drawings:
  connectivity gate wants a service entry within 2,500 mm of `(200, 3360)` which is not on any sheet
  (sheets M-101/E-101 draw it 9,900 mm from the south wall); `clear_height` flags all 16 in-aisle sprinkler
  heads at +1890 (needs 2600) so a model built as drawn always carries 16 violations;
  `wide_obstruction_needs_sprinkler` checks 0 items, so omitting those heads scores higher. Treat the
  mep-routing graders as partially adversarial to the drawings; expect similar quirks on hidden tasks.
- 757453 (hosts Arijit Ray / Rujun Han): only tools/models that fit 2 CPU / 4 GB RAM are supported (local
  vision models such as YOLO must fit); "paper page 10 lists the possible input file types" and the dev set
  has representative examples of all of them; no free credits; dev runs may use any provider or open-source
  model, but the final submission and Stage-2 scoring use a listed model through Google Cloud, averaged over 3
  runs "with sanity checks"; the HF gate clause about model exposure means "turn off training/data-sharing
  toggles". A participant reports Harbor 0.20.0 refusing `network_mode = "no-network"` for
  `footing-settlement-verification` on macOS when run standalone (use `eval/run.py`, not raw `harbor run`).

## Sources

- Repo: https://github.com/google-research/ple (commit 5cf736f) — `README.md`, `docs/*.md`, `kit/*.py`,
  `kit/README.md`, `eval/README.md`, `eval/dev_set.yaml`, `eval/run.py`, `sample_submissions/*`.
- Dataset: https://huggingface.co/datasets/google/physical-engineerings-last-exam (README + tree API).
- Competition: https://www.kaggle.com/competitions/physical-engineerings-last-exam (overview, rules,
  discussion 761530/761330/762002/763920/764206/763782/764058); https://ple-bench.com (home, leaderboard
  dev/test, competition/guide, competition/agents, tasks).
- Pricing: https://cloud.google.com/model-garden/pricing, https://cloud.google.com/model-garden/partner-models/pricing.
- Paper: https://arxiv.org/abs/2610.30537; Google Cloud blog post (2026-11-03).
