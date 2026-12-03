# Shared brief for implementation agents (read fully before starting)

Repo: /Users/Apple/Documents/repo/personal/keggle-gcp-harnedd (git, main branch). This is the future public
submission repo for the PLE Kaggle competition. Spec: docs/superpowers/specs/2026-12-03-ple-harness-design.md.
Plan: docs/superpowers/plans/2026-12-03-ple-harness.md. Kit facts: docs/research/01-ple-kit-analysis.md.
Library facts and tested snippets: docs/research/03-engineering-tooling.md. Upstream kit (read-only, do not
modify, do not execute scripts from it except via `uv run python -m kit ...`): upstream/ple.

Rules:
- Python 3.12 venv is at .venv (already installed from requirements.txt). Run tests with
  `.venv/bin/python -m pytest <path> -q`. Add dependencies only if essential, and if so append to
  requirements.txt and run `uv pip install --python .venv/bin/python -r requirements.txt`.
- Do NOT run `git commit` or `git add`; the orchestrator commits. Only touch the files listed in your task
  (plus new test fixtures under tests/). Never edit files owned by other tasks.
- TDD: write the failing test first, run it, implement, run again. Hand-check numbers in tests.
- Fair play: no task ids, dev-task prompts, grader logic, or references to reference/ground-truth files in
  code or playbooks. No API keys anywhere. No network calls at runtime in harness code.
- Engineering functions take plain floats with units in the parameter names or docstrings
  (e.g. `V_kN`, `L_ft`); `toolkit/engcalc/units.py` is a separate conversion helper. Every public function
  has a docstring stating formula source (code/standard + clause or textbook) and units.
- Keep files focused and under ~600 lines; split if larger.
- When done, reply with: files created/modified, test command and its output summary (pass/fail counts),
  and any deviation from the plan with the reason.

## Revision note (2026-12-03, later)
The plan and spec were revised after a cross-check; revised items are marked **[rev]**. The "state on disk"
remarks inside the plan are stale: A1–A6, B1–B8, C2, C3 are all committed on main. Follow the [rev] text
where it conflicts with the original. Other agents are working concurrently on other [rev] tasks; touch only
the files your task names, and prefer the Edit tool (exact match) over whole-file rewrites on shared files
such as stamp/config.py, stamp/tools.py and stamp/orchestrator.py.
