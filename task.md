https://www.kaggle.com/competitions/physical-engineerings-last-exam

Overview

In this competition, you will build an open-source autonomous agent harness, pair it with one of 11 Google-sponsored foundation models, and tackle Physical-Engineering's Last Exam (PLE)—a benchmark of 85 expert-reviewed, long-horizon tasks across structural, civil, electrical, and mechanical engineering.


Physics doesn't care if your code compiles. It is relatively easy for a language model to ace a textbook thermodynamics quiz or write a self-contained Python script. Designing a real building is a different sport. Try routing chilled-water piping across seven drawing sheets around an offset structural grid and 104 sprinkler heads without putting a steel beam through an air duct.

Four Engineering Disciplines in Physical-Engineering's Last Exam

Most AI benchmarks treat engineering like a trivia night. Models score above 90% on isolated question-answering sets, yet stall out when handed a real project folder. Actual physical engineering isn't a single formula look-up; it is a multi-hour investigation across dozens of messy, interdependent files. Before a school, hospital, semiconductor fab, or data center breaks ground, practicing engineers spend months cross-checking 3D computer-aided design (CAD) geometries, geotechnical soil borings, municipal utility rules, and 50-file specification packages to issue deliverables a licensed reviewer will stamp. Current agents often misread drawing callouts, apply the wrong code clause, drop unit conversions, or quit early—leaving top frontier models scoring below 50%.

Google Cloud AI Research, in partnership with Mercor and alongside academic partners from Stanford, NYU, the University of Washington, UNC Chapel Hill, Harvard, and Columbia, is opening the vault with Physical-Engineering's Last Exam (PLE). For the first time, this release introduces a benchmark of 85 expert-reviewed, long-horizon engineering tasks across four core disciplines: structural, civil, electrical, and mechanical engineering.

In this competition, your task is to build an open-source agent harness, pair it with a Google-sponsored foundation model, and document your engineering findings in a Kaggle Writeup. Instead of wrapping a single prompt around a chatbot, you will engineer the verification loops, CAD and spreadsheet tool integrations, context-management strategies, and self-checks needed to turn raw project folders into graded engineering artifacts—from seismic shear-wall calculations and clay footing settlement memos to clash-free 3D building models in Industry Foundation Classes (IFC4) format and 25-year cooling-tower cost studies.

If successful, your work will help take months of tedious planning overhead off the plates of human engineers and compress infrastructure design cycles down to days.

Submission Requirements
Submit one Kaggle Writeup (not to exceed 2,000 words) before the deadline. You can un-submit, edit, and re-submit until the deadline; un-submitted drafts are not judged.

Your Writeup must include:

Coverage of all 5 Stage 1 rubric criteria, a Media Gallery cover image, and 3 figures: (1) an architecture diagram, (2) a score-vs-cost plot, and (3) a failure breakdown on the 29 dev tasks.
Your GitHub repo URL under Project Links and 40-character commit SHA (git rev-parse HEAD) at the top of the Writeup. That commit must include submission.yaml (set to one of the 11 google-cloud/* models), serve.py, harness.py, an Apache-2.0 or MIT LICENSE, and the unpacked artifacts/ from uv run python eval/run.py, and pass uv run python -m kit check and uv run python -m kit artifacts. If your repo is private during the competition, install the ple-submission GitHub App and make it public at competition close.
If you use an open-weight or custom local judge (JUDGE_MODEL) instead of a frontier model when generating dev scores, you should state which judge model you used in your Writeup.
Tracks and Awards
Main Track · $400,000
First Place
$250,000
Second Place
$100,000
Third Place
$50,000
Evaluation
Submissions are evaluated in two stages: a 100-point Kaggle Writeup and pre-screening qualification gate (Stage 1) and live execution on 56 hidden test tasks (Stage 2).

Minimum Requirements
Your entry must pass all four checks to be considered for Stage 1:

Submit a Kaggle Writeup (up to 2,000 words) covering all 5 rubric criteria with 3 required figures: (1) an architecture diagram, (2) a score-vs-cost plot, and (3) a dev-set failure breakdown. Un-submitted drafts are not judged.
Link your GitHub repository and 40-character commit SHA (git rev-parse HEAD) under Project Links. The repository root must include submission.yaml, serve.py / harness.py, an Apache-2.0 or MIT license, and the unpacked artifacts/ directory. If your repo is private during the competition, install the ple-submission GitHub App and make the repo public at competition close.
Set model_api in submission.yaml to one of the 8 official google-cloud/<id> models when submitting for Stage 2 evaluation (no Google Cloud or Vertex AI billing account is required during local dev; you can run local experiments and generate artifacts/ with any self-hosted open-weight model or personal LLM subscription/API key). In Stage 2, the evaluation proxy blocks custom API keys (.env), external model servers, and web search, and Google supplies the evaluation key at no cost to you.
Pass uv run python -m kit check and uv run python -m kit artifacts via the PLE Competition Kit. Committed artifacts/ must be an unpacked directory (at most 512 MiB and 10,000 files, with no Git LFS or symlinks) generated by uv run python eval/run.py. Switching model_api in submission.yaml to your target google-cloud/<id> model before committing (after generating artifacts/ on a local or personal API model) will not disqualify you, and paid LLM-judge API calls are not required for local dev runs, as long as you document which local model and judge setup you used in your Writeup. Organizers will re-score artifacts/ using the official judge.
Stage 1 Writeup Rubric
Judges score eligible Writeups on a 100-point scale:

Criterion	Points	What Judges Look For
1. Insight & Failure Analysis	25	Teach something non-obvious about engineering agents. Show real dev-set failures (misreading a drawing callout, picking the wrong code clause, unit errors, stopping early), controlled ablations ("We added X, and the dev score went from A to B"), and ideas that failed.
2. Engineering Reasoning	25	Walk through a concrete dev-set task and compare your agent's trajectory against a licensed engineer's workflow. Show where its reasoning held up, where it took shortcuts, and which domain skills (reading CAD/PDF drawings, checking code tables, running solvers) separated passes from failures.
3. Cross-Model Generalizability	15	Test on the 29 public dev tasks with at least two models (including any local open-weight or personal API models), ideally across model families. Report which changes help every model, which help only one, and how model choice shifts accuracy and token cost. Put the comparison table in your Writeup and commit your single target google-cloud/<id> model_api in submission.yaml for Stage 2.
4. Efficiency & Scaling	20	Plot dev-set score against compute budget (calls, tokens, runtime, or parallel verification attempts). Mark where accuracy plateaus and estimate remaining headroom.
5. Clarity & Visuals	15	Write for an ML researcher without a civil, mechanical, or electrical background, and put your headline finding near the top. Include the 3 required figures and keep the writeup under 2,000 words (not a 6,000-word dump).
Total	100	
The Top 100 submissions from Stage 1 advance to Stage 2. Entries must pass automated kit check / artifacts/ verification before being scored on the Stage 1 Writeup Rubric and may be pre-screened on a small hidden-task subset.

Stage 2 Hidden Test Evaluation
The Top 100 finalist entries are evaluated across all 56 hidden test tasks (6 Structural, 9 Civil, 18 Electrical, and 23 Mechanical):

The evaluator clones your commit, runs install once in a debian:bookworm build container (30-minute timeout, /opt/harness capped at 2 GiB compressed), and runs the smoke test (serve binds to 0.0.0.0:$PORT within 120 seconds, writes a test file, and sends done).
Next, it grades your committed artifacts/ on the 29 public dev tasks and re-runs a random dev sample live. Entries that fail reproducibility checks or hard-code outputs are disqualified.
For each of the 56 hidden tasks, your agent runs in an isolated container (2 CPUs, 4 GB RAM, read-only /opt/harness, writable 1 GB /tmp and $HOME, 6-hour limit per task) over WebSocket. Verification scripts check quantitative calculations, CAD/IFC geometries, and constraints, while an LLM judge (Claude Opus 5.5) grades open-ended deliverables on a 0.0 to 1.0 scale (ungraded or timed-out tasks without a done or error frame score 0.0).
Each finalist runs 3 independent times across all 56 hidden tasks. Stage 2 results are based on the performance-cost pareto of the mean score across all 3 runs and 56 tasks (168 task runs total, scored from 0.0 to 1.0) and their average cost (cost calculations can be found here and here).

Prizes will be awarded to the top 3 systems (ranked by mean score) that lie on the Stage 2 performance-cost Pareto frontier. Finalists must achieve a mean Stage 2 test score of at least 0.138 to qualify for the performance-cost Pareto frontier and prizes.

Organizers will publish all systems' scores and costs, and retry evaluator faults and sponsored-endpoint rate limits or outages automatically without penalty. Invalid requests (HTTP 400) or unrecovered agent crashes and timeouts count against your score.

Final Prize Ranking
Stage 1 is strictly a qualification gate. Among finalists on the Stage 2 performance-cost Pareto frontier, your Stage 2 mean test score determines the final 1st, 2nd, and 3rd prize ranking. Ties break on Stage 1 Writeup score first, then earlier Kaggle submission timestamp.

Sponsored Models
Entries run only on Google-sponsored models injected by the evaluator proxy (MODEL_BASE_URL / OPENAI_BASE_URL, ANTHROPIC_BASE_URL, GOOGLE_GEMINI_BASE_URL). Update: Since competition launch, Gemini 4 Carbon, Gemini 4 Neon, and Gemini 4 Hydrogen have been added, bringing the total to 11 supported models. Note, this list may continue to be updated as newer models are released.

model_api Identifier	Model Name	Family
google-cloud/gemini-4-carbon	Gemini 4 Carbon (Added post-launch)	Gemini
google-cloud/gemini-4-neon	Gemini 4 Neon (Added post-launch)	Gemini
google-cloud/gemini-4-hydrogen	Gemini 4 Hydrogen (Added post-launch)	Gemini
google-cloud/gemini-4-argon	Gemini 4 Argon	Gemini
google-cloud/gemini-3.8-flash	Gemini 3.8 Flash	Gemini
google-cloud/gemini-3.1-pro-preview	Gemini 3.1 Pro (Preview)	Gemini
google-cloud/gemma-4-26b	Gemma 4 26B A4B	Gemma (Open-Weight)
google-cloud/claude-opus-5-5	Claude Opus 5.5	Claude
google-cloud/gpt-oss-120b	gpt-oss 120B	Open-Weight
google-cloud/glm-5.2	GLM 5.2	GLM (Open-Weight)
google-cloud/llama-4-maverick	Llama 4 Maverick 17B 128E	Llama (Open-Weight)

How to Submit
Clone google-research/ple and start from physical-engineerings-last-exam/submission-template (or sample_submissions/pi-opus, hermes-opus, or agy-gemini).
Validate with uv run python -m kit check ../my-harness, generate dev outputs with uv run python eval/run.py ../my-harness, and check them with uv run python -m kit artifacts ../my-harness.
Commit your code, submission.yaml, and artifacts/ in one commit (git add -A && git commit -m "PLE harness submission") and push to GitHub.
On Kaggle, open the Writeups tab, click New Writeup, attach your GitHub repo link under Project Links, put your 40-character commit SHA at the top, and click Submit.
Note: Direct registration/submission on ple-bench.com is closed and all official entries must be submitted via Kaggle Writeups.