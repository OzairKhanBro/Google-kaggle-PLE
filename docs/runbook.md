# Run STAMP locally

Run these commands from the repository root.

```sh
bash tools/setup_env.sh
.venv/bin/python -m pytest
.venv/bin/python tools/build_clause_index.py --check
KIT_LOCAL_MODEL=gemma4:26b bash tools/kit.sh
```

Start OrbStack and Ollama first. The local check uses the installed `gemma4:26b` model and a temporary copy of the entry. The submission manifest in the repository selects `google-cloud/gemini-4-neon`. See `docs/PROGRESS.md` for the latest kit stage results.

The corrected local check passed build, model, listen, smoke, MCP, and cancellation. The bundle took 278 seconds to build and measured 641 MiB compressed. The build log records 209 MiB of task-container wheels across CPython 3.10–3.13. The kit limit is 30 minutes and 2 GiB.

## Dev tasks

Install the evaluator with `uv tool install harbor==0.20.0 --with websockets`.
On Apple Silicon, set `DOCKER_DEFAULT_PLATFORM=linux/amd64` for the dev run. If Harbor cached an ARM64 egress sidecar, use the tag and Dockerfile path shown in its job log to rebuild that helper with `docker build --platform linux/amd64` before retrying.

Accept the dataset gate and set a read token as `HF_TOKEN` in the ignored `.env`. [PLE dev dataset](https://huggingface.co/datasets/google/physical-engineerings-last-exam)

Hosted Gemma (used for D1, 2026-12-09): set `MODEL_API_KEY`, `JUDGE_API_KEY`, `JUDGE_BASE_URL=https://ollama.com/v1` and `JUDGE_MODEL=gemma4:31b` in `.env`. Then pass `--model openai-compatible/gemma4:31b --model-base-url https://ollama.com/v1` to `tools/ablate.py`. Hosted `gemma4:*` gets a 262,144-token window and local hosts keep 32,768; `STAMP_CONTEXT_WINDOW` overrides either. Never commit `.env`.

Use a local judge for rubric tasks by setting `JUDGE_BASE_URL=http://localhost:11434/v1`, a nonempty local `JUDGE_API_KEY`, and `JUDGE_MODEL=gemma4:26b` in `.env`. Record the model and judge settings in the writeup.

```sh
.venv/bin/python tools/inventory.py --model openai-compatible/gemma4:26b \
  --model-base-url http://localhost:11434/v1
.venv/bin/python tools/ablate.py --config full --tasks lv-cable-sizing \
  --model openai-compatible/gemma4:26b --model-base-url http://localhost:11434/v1
```

Dev tasks give the agent a 6-hour timeout, but STAMP plans on a 1-hour soft limit and extends it once, by at most 10 minutes, when a deliverable is unfinished. `--max-total-sec N` on `tools/ablate.py` changes the soft limit for one run. Variables set in the shell win over `.env`.

The inventory skips harness model calls. The upstream evaluator still requires a judge for rubric tasks. The ablation runner writes each independent repeat to its own directory under `~/.cache/plebench/stamp-experiments`, uses one attempt per task, and preserves any existing entry artifacts. Review `runs/ledger.csv` and sample trajectories before expanding the task set.

Export the selected full run after reviewing its results and artifacts. The entry must pass the kit checks with the final model and contain the exported artifacts at the commit cited in the Kaggle writeup.

```sh
cd upstream/ple
uv run python -m kit artifacts ../.. --from /absolute/path/to/selected-run
uv run python -m kit check ../.. --cancel-test
```

## Evaluation with the model on Colab

### From the terminal (Google's `colab` CLI, no tunnel account needed)

```sh
uv tool install google-colab-cli && colab sessions        # once: install and log in
.venv/bin/python tools/colab_session.py build --tasks roof-deck-design   # no GPU yet: harness and task images
.venv/bin/python tools/colab_session.py up                 # T4, model, tests, connection (releases the GPU on failure)
.venv/bin/python tools/colab_session.py eval --tasks roof-deck-design > runs/local/colab/eval.log 2>&1   # run, save the server logs, release the GPU
.venv/bin/python tools/colab_client.py status              # at any time
.venv/bin/python tools/colab_watch.py runs/local/colab/eval.log   # events: phases, errors, stalls, end
.venv/bin/python tools/colab_session.py down               # release by hand; `eval` does it itself
```

The server stays on the VM's loopback; a supervised SSH forward over the CLI's bridge makes it `http://localhost:18080`, which the evaluator accepts. `build` freezes the current commit in `~/.cache/plebench/stamp-entry` and `run` evaluates that copy; after a harness change, commit and `build` again. The free quota is about 4 hours of T4 a day and one run takes about 75 minutes; `up` prints what is left and refuses when a run would not fit (`--minutes N` for a shorter session). During a run the harness writes every tool call to `/tmp/stamp/out/*/trace.log` in the `plebench-serve-*` container. The server releases the GPU after 12 idle minutes. Logs: `runs/local/colab/`; `eval` saves the full server logs there in `server-<time>/`. `colab_client.py logs` shows at most 500 lines.

### On a Kaggle GPU

Kaggle gives 30 GPU hours a week and sessions of up to 12 hours. `up` starts an interactive session with the Kaggle CLI's own library and gets its Jupyter address from the reply; no browser, no SSH and no public tunnel. Use your one Kaggle account: its terms allow one per person, and its acceptable use policy bans "server farming" and work that is not data science.

Once: `kaggle auth login` (CLI 2.2.6 or later), and verify your phone number at kaggle.com > Settings. Without that, Kaggle still starts the session but silently gives it neither GPU nor internet; `up` notices and ends it.

```sh
.venv/bin/python tools/colab_session.py build --tasks roof-deck-design   # the same images serve both
.venv/bin/python tools/kaggle_session.py up                              # GPU session, model, tests, connection
.venv/bin/python tools/kaggle_session.py eval --tasks roof-deck-design > runs/local/kaggle/eval.log 2>&1   # run, save the logs, end the session
.venv/bin/python tools/kaggle_session.py down                            # ends the session by hand; `eval` does it itself
```

`up` uses the private notebook `stamp-eval` in your account. For a session you started in the browser, pass `up --url-file FILE` with its *VS Code Compatible URL* (it holds a token); such a session you must stop there yourself.

`colab_client.py status` and `colab_watch.py runs/local/kaggle/eval.log` work as with Colab. Logs: `runs/local/kaggle/`; the connection's own log is `runs/local/colab/link.log`.

### Colab's rules

Checked 2026-12-24 in Colab's FAQ: several accounts to get around usage limits are banned for everybody. Remote control such as SSH is not allowed on free sessions without a positive compute unit balance, and `colab_session.py` connects over `colab ssh`. So use it with paid units on one account.

### From the notebook

`tools/colab_ollama_server.ipynb` serves the model from a Colab GPU; Docker, the harness and the grader run on the Mac. The notebook is generated: edit `tools/colab_server.py` or `tools/build_colab_notebook.py`, then run `python tools/build_colab_notebook.py`.

1. **Before using any GPU time**, on the Mac: `.venv/bin/python tools/colab_client.py prep --tasks roof-deck-design`. It checks Docker, the tools, `HF_TOKEN`, disk space and that the tasks are already downloaded.
2. In Colab, choose a GPU, add the secret `NGROK_AUTHTOKEN` (key icon) and *Run all*. Each step tests itself and stops with a reason. Step 3 picks the best model and the largest context that fit fully on the GPU.
3. On the Mac, run the two commands step 4 prints: `connect` (tests a tool call through the tunnel) and `run`. `run` passes the real context size to the harness and sends no other API key to the run. Extra options go to `tools/ablate.py`, for example `--config baseline`.
4. During the run: `tools/colab_client.py status` (add `--watch`), or `logs requests`. The notebook prints a line a minute, restarts Ollama or the tunnel when they die, and releases the GPU after 25 idle minutes.

- Start with one `checks` task (`roof-deck-design`, `seismic-diaphragm-shear`, `mv-conveyance-study`, `frame-extension-method`, `heat-rejection-life-cycle-cost`): code grades these, so a small model is not also the judge. `lv-cable-sizing` uses a judge for part of its score. `--keep-judge` uses the `JUDGE_*` settings of `.env` instead of the Colab model.
- With ngrok the address survives a tunnel restart. A Cloudflare quick tunnel gets a new address, which ends a running eval.
- One GPU slot serves one request at a time, so use `--parallel 1` (the default) and leave `STAMP_READERS` off.
- A run on a small Gemma model tests the harness. It does not predict the score on Neon.

## Queued experiments (not started; waiting on the user's go-ahead)

`configs/d2-subset.txt` lists the D2/D3 subset. It has three tasks per discipline across the checks, checks-judge and rubric graders, with three MCP tasks and one IFC routing task. Graders per task: structural seismic and roof-deck (checks), eor-review (checks-judge); civil frame-extension (checks), foundation-strategy (checks-judge), shoring (rubric, MCP); electrical mv-conveyance (checks), lv-cable (checks-judge), permission-to-operate (rubric, MCP); mechanical heat-rejection and data-hall-mep-routing (checks), fire-test memo (rubric). Run each config with the same model, judge and dataset revision:

```sh
TASKS=$(grep -v '^#' configs/d2-subset.txt | paste -sd, -)
for c in baseline recon docgraph ledger verify full; do
  .venv/bin/python tools/ablate.py --config $c --tasks "$TASKS" --model <model> [--model-base-url <url>]
done
```

The compaction ablation queues next to these: `configs/compact-150k.env` (full plus `STAMP_COMPACT_AT_TOKENS=150000`), same tasks, model and judge:

```sh
.venv/bin/python tools/ablate.py --config compact-150k --tasks "$TASKS" --model <model> [--model-base-url <url>]
```

Compare any two runs with `python -m tools.compare runs/<run_a> runs/<run_b> --model <model>` (paired bootstrap CI, honest denominator; refuses a judge mismatch). Keep the default compaction threshold unless compact-150k is no worse on score and cheaper.

D3 then reruns `full-effort-high` and `full-no-vision` on the same tasks. Compare the summary's measured `n` and `unmeas` columns before quoting any mean.
