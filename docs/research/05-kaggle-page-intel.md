# 05 - Kaggle page intel (captured 2026-12-03, logged out, public pages only)

Base: https://www.kaggle.com/competitions/physical-engineerings-last-exam
Title: Google - Agent Harness on Physical-Engineering's Last Exam (Featured Hackathon, $400k). No login needed for Overview, Rules, Discussion. The Data tab (/data) returns "We can't find that page" (data is gated on Hugging Face, see below). Some threads hit Kaggle API rate limits ("Too many requests"), so a few replies were not captured.

## 1. Cost links (Overview > Evaluation)
Sentence: "...their average cost (cost calculations can be found here and here)."
- https://cloud.google.com/model-garden/pricing  (first-party Gemini/Gemma pricing)
- https://cloud.google.com/model-garden/partner-models/pricing  (partner models: Claude, GLM, OpenAI, Meta)

Both pages list per-1M-token Input, Output, Cache read, Cache write, with global vs non-global region uplift (+10%), a >200K-context tier, and batch/priority variants. Gemini 3.8 Flash has intro pricing $0.75/$3.75 until 2026-12-31, then $1.5/$7.5. The partner page lists Claude Fable 5.2 ($8/$40) but I did not find Opus 5.5 on it.

IMPORTANT: Kaggle staff override these pages with a FROZEN table (thread 761530, Addison Howard, Kaggle Staff): "Calculations will be made on the pricing below, even if promotional prices change"; table only gains new models, prices never change.

| model_api | Input | Output | Cached input |
|---|---|---|---|
| gemini-4-carbon | $4.00 | $20.00 | $0.20 |
| gemini-4-neon | $3.00 | $15.00 | $0.15 |
| gemini-4-hydrogen | $1.50 | $7.50 | $0.075 |
| gemini-4-argon | $4.00 | $20.00 | $0.20 |
| gemini-3.8-flash | $1.50 | $7.50 | $0.15 |
| gemini-3.1-pro-preview | $2.00 | $12.00 | $0.20 (>200K: $4/$18/$0.40) |
| gemma-4-26b | $0.15 | $0.60 | $0.015 |
| claude-opus-5-5 | $4.00 | $20.00 | $0.20 |
| gpt-oss-120b | $0.09 | $0.36 | N/A |
| glm-5.2 | $1.40 | $4.40 | $0.14 |
| llama-4-maverick | $0.35 | $1.15 | N/A |

Cost formula (inferred): cost = (uncached_in x P_in + cached_in x P_cache + out x P_out) / 1e6, USD. Overview says Stage 2 = mean score over 3 independent runs x 56 hidden tasks (168 task runs) and "their average cost", i.e. mean USD per task run, averaged over the 168 runs. Cache-write pricing is NOT in the frozen table (Google pages list cache write, e.g. Neon $3.75). A participant question (762002, unanswered) asks to confirm "mean USD per task over 3 runs at list prices, cache reads included". Treat per-task averaging as likely, unconfirmed. Prizes: top 3 by mean score among entries ON the score-cost Pareto frontier, with mean score >= 0.138.

## 2. Discussion threads (top ~22, as listed 2026-12-03)
Prefix: https://www.kaggle.com/competitions/physical-engineerings-last-exam/discussion/
- 757453 Welcome to the PLE Competition! (Rujun Han, host, pinned)
- 761330 Gemini Neon, Hydrogen, and Carbon added (staff, pinned)
- 761530 Model Pricing Clarification (staff, pinned) - frozen price table above
- 756603 How to Get Started + Official Discord (staff, pinned)
- 764097 Two possible inconsistencies in dev task data-hall-mep-routing
- 764206 Image/document inputs to model_api, and bringing Python packages into task containers (no reply yet)
- 764151 artifacts/ from a local model + Stage 2 reproducibility check
- 764058 Rule questions: trajectory.json in public repo, AI coding assistants reading dev tasks
- 763920 Gemini 4 Neon/Hydrogen: which thinking level does the gateway use? (no reply yet)
- 763782 May committed artifacts/ be generated with a local/personal model?
- 763461 Gemini API free tier or GCP free-trial credits for Stage 1 artifacts?
- 762996 Must committed artifacts/ come from the submitted google-cloud model?
- 762910 dev_set.yaml path quirks + pre-finish checks
- 762866 Can Kaggle AI quota (Benchmarks Model Proxy) be used for local dev runs?
- 762045 Sponsored Model Access, Compute Resources, Team Collaboration
- 762225 Clarification on development dataset access undertaking
- 761734 Build A Team
- 762002 Stage 2 prizes: which entries form the score-cost Pareto frontier? (no reply yet)
- 760917 Team Call Me Cipher submission
- 761786 Free compute credits for dev-set runs?

Organizer clarifications found (staff/host replies):
- Pricing basis: frozen table (761530). Prices will not change even if promos end.
- Artifacts model (761330, Addison Howard): dev artifacts/ may be generated with a cheaper or local model (e.g. gemma-4-26b) and submission.yaml switched to the Stage 2 model before commit; manifest.json warning will not disqualify. Document both models + judge in Writeup. No individual troubleshooting if switching breaks in Stage 2.
- Arijit Ray (host, in 757453): final scoring only on listed models (via Google Cloud); dev can use any provider/self-hosted; non-listed models are welcome in Writeup comparisons; scoring averages 3 runs "and sanity checks" for reproducibility differences.
- No free credits for dev-set runs; use own subscriptions or open-source models (Arijit Ray).
- Dataset terms ("won't expose data to any model while evaluated"): means turn off training/data-sharing toggles on model providers (Arijit Ray).
- Compute limit: "only support tools/models that fit 2 CPU, 4 GB RAM"; input file types listed in paper p.10 (Arijit Ray).
- 4xL4 Kaggle notebooks not available for this competition (staff, 756603).
- Allowed dependencies, install-time vs runtime network, WebSocket protocol, model rate limits: NOT answered on Kaggle. A participant (764206) notes task containers have no network and docs/rules.md bars tampering with eval containers; the answer lives in the repo docs (google-research/ple, docs/rules.md, docs/models.md), not on the forum. Overview itself states: install runs once in debian:bookworm (30 min timeout, /opt/harness <= 2 GiB compressed); Stage 2 proxy blocks custom API keys, external model servers and web search; Google supplies the key; sponsored-endpoint rate limits/outages are retried by organizers without penalty; HTTP 400 and unrecovered crashes/timeouts count against you.
- Prompt caching pricing: only the frozen "Cached input" column; nothing further stated. No thinking-level answer yet (763920: reference runs used XHIGH for Neon/Hydrogen, HIGH for others; kit proxy maps xhigh to high).

## 3. Timeline (Overview > Timeline; all 11:59 PM UTC)
- 2026-11-09 Start
- 2027-01-05 Final submission deadline (Writeup + GitHub repo with artifacts/)
- 2027-01-19 Stage 1 judging complete (Top 100 advance)
- 2027-01-26 Stage 2 complete, winners announced
Organizers may change dates. Rules: 1 submission per team, max team size 5, winners license Apache-2.0/MIT (code) and CC BY 4.0 (writeup); no private code sharing outside teams.

## 4. Data tab
/data 404s. Overview/threads: dev data (29 public tasks) via Hugging Face with an access request and terms; repo google-research/ple (submission-template, sample_submissions pi-opus, hermes-opus, agy-gemini); ple-bench.com/competition; paper arXiv 2610.30537. Direct ple-bench.com submission is closed.

## Other Overview facts
Stage 2: per task container 2 CPUs, 4 GB RAM, read-only /opt/harness, 1 GB writable /tmp and $HOME, 6 h limit, WebSocket protocol, smoke test (serve binds 0.0.0.0:$PORT within 120 s, writes a file, sends done). Judge: Claude Opus 5.5 for open-ended deliverables. 56 hidden tasks (6 structural, 9 civil, 18 electrical, 23 mechanical). Writeup max 2000 words, 3 figures.
