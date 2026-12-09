# STAMP — Verify the engineering deliverable before stopping

**Project commit and dev-set measurements pending.** Local kit checks and unit tests establish that the harness runs. The results sections below require scored public development tasks.

## Insight and failure analysis

STAMP maintains a constraint ledger that ties each requirement to its source, check, evidence and deliverable. A Python check can be rerun after a deliverable changes. A fresh-context verifier reads the requirement and the delivered files and identifies specific gaps. The orchestrator uses those gaps to decide whether time remains for a repair.

An integration test exposed a failure in the ledger's update path. The builder replaced a stale check after a violation, but the ledger kept the old code. The recompute phase carried forward a failure that the revised check would clear. The test now exercises that update through the agent's tool call and confirms that the second recompute runs the replacement code.

The first scored dev trajectory (wind-diaphragm-shear, hosted `gemma4:31b` as agent and judge) scored 0.0, and the cause was in the harness, not the model. The harness gave the hosted model the 32k window of a local Ollama default, so compaction triggered at about 16k tokens and summarized the history after nearly every turn. Over 897 requests and two fix rounds, the verifier correctly flagged header-only workbooks, a contents-only calculation PDF and an empty register, but every repair started from a summary without the data it had just read. Compaction thresholds now come from the window the model reports (262,144 tokens). The recon parser also listed an input file and a relative alias as deliverables, which produced stray files outside the task directory. Lesson: a verifier that finds gaps cannot help when the builder cannot retain enough context to close them.

**Add dev evidence.** Compare baseline, recon, document graph, ledger and full verification on the same tasks with the same model, judge and dataset revision. Include one failed design choice supported by a trajectory and the measured failure classes across the 29 tasks.

## Engineering reasoning

For the LV cable-sizing case, reconstruct the model's path from source values to conductor selection. Compare each decision with the order a practicing engineer would check it. Tie the walkthrough to the project-specific criteria, voltage-drop chain, duct-bank mutual heating, and reconciliation of the deliverables. [Case-study checklist](case-study.md)

## Cross-model performance

**Add measured results.** For each model report the task set, number of independent runs, mean score, unmeasured tasks, and judge. Document local model settings and distinguish API charges from compute costs.

## Efficiency and scaling

Verification uses a fresh context and the harness reserves time for final delivery. A second repair starts only when the remaining budget can cover a round estimated from the previous repair and verification. Report paired score and usage per task for each ablation. Use figure 2 to show where additional effort stops improving results within the measured uncertainty.

## Architecture and reproducibility

Figure 1 is generated from the runtime state graph and includes the switches used in ablations. The harness runs engineering calculations and document extraction in its workspace. It moves deliverables back into the evaluation container and checks the required paths or application-state changes before finalizing.

- Figure 1. [Orchestrator state graph](figures/fig1_architecture.svg)
- Figure 2. Score against compute cost, pending measured runs.
- Figure 3. Development-set failure breakdown, pending measured runs.
