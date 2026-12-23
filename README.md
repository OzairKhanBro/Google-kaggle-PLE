# STAMP — a self-verifying engineering agent harness for PLE

Entry for the Google "Agent Harness on Physical-Engineering's Last Exam" Kaggle
competition. One Python process speaks the PLE serve protocol (WebSocket, v1)
through `stamp/taskbridge.py`, drives a model through OpenAI Chat Completions,
and runs engineering work in phases (Recon, Plan, Skeleton, Build, Verify, Fix,
Finalize) with a constraint ledger and a deterministic acceptance gate before
`done`. "STAMP" is what a licensed engineer puts on a deliverable after checking
it; the harness is built around that act.

Design: `docs/superpowers/specs/2026-12-03-ple-harness-design.md`.
Plan: `docs/superpowers/plans/2026-12-03-ple-harness.md`.

## Layout

```
submission.yaml   entry metadata (name, model_api, install, serve, env)
serve.py          WebSocket entry point: taskbridge.run(solve)
harness.py        alias of serve.py (re-exports serve.main)
install.sh        builds /opt/harness/venv from requirements.txt
requirements.txt  runtime + engineering stack (pinned where it matters)
stamp/            the harness package
  taskbridge.py   protocol plumbing, verbatim from google-research/ple (Apache-2.0)
  orchestrator.py phase state machine (entry: `async run(session)`)
  llm.py          model adapter: streaming, usage, retries, 400 remediation
  pricing.py      frozen Kaggle price table, USD per call
  config.py       every knob as an env var (STAMP_*)
toolkit/          engineering helpers and playbooks shipped into task containers
tests/            pytest unit tests (no network, fake model and fake evaluator)
docs/             research notes, spec, plan
artifacts/        exported dev runs (committed in the final submission only)
```

## Running the tests

```
.venv/bin/python -m pytest tests -q
```

The suite needs no network: `tests/fakes.py` provides a fake OpenAI stream and
a fake `Session`; `tests/test_serve_smoke.py` starts `serve.py` in a subprocess
with `STAMP_FAKE_LLM=1` and plays evaluator over a real WebSocket.

## Running locally against the kit

See the [local runbook](docs/runbook.md) for the Ollama kit check, dev-set evaluation, and artifact export.

## License

Apache-2.0 (see `LICENSE`). `stamp/taskbridge.py` and parts of `stamp/llm.py`
derive from `google-research/ple` sample submissions, Copyright 2026 Google LLC,
Apache-2.0.

3D geometry uses [Sculta](https://github.com/wrong-nebula/sculta) v0.4.7
(Copyright its authors, GPL-3.0). Photoreal renders and animation use
[Bob](https://github.com/bndrwe/bob) v1.2.1 (Copyright its authors, MIT).
Neither is part of this repository or linked: `install.sh` downloads the release
binaries (sha256-pinned) into the gitignored `toolkit/bin/`, and the harness
runs them only as separate processes. `toolkit/playbooks/3d-rendering-bob.md`
says which one to use when.
