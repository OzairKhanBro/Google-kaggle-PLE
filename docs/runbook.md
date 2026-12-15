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

Dev tasks give the agent a 6-hour timeout. STAMP scales its phase deadlines to that budget, so a full-length trial runs for hours. For local dev runs, pass `--max-total-sec 3600` to `tools/ablate.py`. It sets `STAMP_MAX_TOTAL_SEC`, which caps the STAMP budget below the task timeout. Leave it unset in the committed `submission.yaml`.

The inventory skips harness model calls. The upstream evaluator still requires a judge for rubric tasks. The ablation runner writes each independent repeat to its own directory under `~/.cache/plebench/stamp-experiments`, uses one attempt per task, and preserves any existing entry artifacts. Review `runs/ledger.csv` and sample trajectories before expanding the task set.

Export the selected full run after reviewing its results and artifacts. The entry must pass the kit checks with the final model and contain the exported artifacts at the commit cited in the Kaggle writeup.

```sh
cd upstream/ple
uv run python -m kit artifacts ../.. --from /absolute/path/to/selected-run
uv run python -m kit check ../.. --cancel-test
```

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
