# 04. Skills and plugins inventory for the engineering-agent harness

Date: 2026-12-03. Scope: find Claude Code skills and plugins for IFC/BIM, CAD, structural/civil/electrical/mechanical calcs, PDF drawing reading, xlsx, agent-harness design, and Kaggle writeups. Install only from marketplaces already configured.

Togal shared memory (organization instruction) was loaded first. It holds no entry on plugin or skill selection, so no decision here relies on it.

## Configured marketplaces

- `claude-plugins-official` (anthropics/claude-plugins-official)
- `ecc` (affaan-m/ECC)
- `anthropic-plugin-directory` (built in)

Third-party catalogs in the directory cache (e.g. `revit-bim`, `3D CAD Converter`, `nvidia-kaggle`, `Scientific-Coding-Skill`) are not configured and were not installed.

## Already installed or available

| Need | Existing skill |
|---|---|
| PDF read/extract/fill | `anthropic-skills:pdf` (also `anthropics/skills/pdf`) |
| xlsx | `anthropic-skills:xlsx` |
| docx / pptx | `anthropic-skills:docx`, `anthropic-skills:pptx` |
| LLM/agent code | `anthropic-skills:claude-api` |
| Skill authoring | `anthropic-skills:skill-creator` |
| Design/critique | `frontend-design`, `dataviz` |
| Research | `anthropic-skills:deep-research`, `research` |
| Plugins enabled | `superpowers`, `vercel`, `mattpocock-skills`, `ecc@ecc` (local to Hospital-branding, disabled) |

`anthropics/skills` also contains `academy-guide`, `algorithmic-art`, `brand-guidelines`, `canvas-design`, `discernment-nudge`, `doc-coauthoring`, `internal-comms`, `mcp-builder`, `slack-gif-creator`, `theme-factory`, `web-artifacts-builder`, `webapp-testing`. None is relevant here. The four document skills above are already available, so no copies were made from that repo.

## Installed in this step

| Item | Source | Scope | What it offers for this project |
|---|---|---|---|
| `agent-sdk-dev@claude-plugins-official` v1.0.1 | official marketplace | user | Agent SDK project scaffolding (`new-sdk-app`), TS and Python verifier agents. Useful when building the harness on the Agent SDK. |
| `agent-harness-construction` | ECC `skills/` (copied as SKILL.md) | project `.claude/skills/` | Design of agent action spaces, tool definitions, and observation formats for higher completion rates. Directly relevant to the engineering-agent tool set. |
| `eval-harness` | ECC `skills/` (copied as SKILL.md) | project `.claude/skills/` | Eval-driven development for Claude Code workflows: define evals before trusting a workflow. Useful for scoring the agent on engineering tasks. |
| `agent-eval` | ECC `skills/` (copied as SKILL.md) | project `.claude/skills/` | Head-to-head comparison of coding agents on custom tasks, with pass rate, cost, and time. Useful for choosing model and harness variants. |

Vetting: the three ECC skills are single Markdown files. They contain no scripts or hooks. Grep found only example commands (`npm test`, `pytest`) and a reference link. They are copies, so they will not update automatically. Re-copy from `/Users/Apple/.claude/plugins/marketplaces/ecc/skills/` if ECC changes.

Not installed: the ECC plugin as a whole. It has about 292 skills and hooks that would change behavior across projects, and `ecc@ecc` is already present but disabled for another project.

Candidates from the official marketplace not installed:
- `claude-for-manufacturing`: includes "quoting make-to-order jobs from drawings" and nonconformance writing. Relevant only if the project goes into manufacturing. Revisit if the scope widens.
- `math-proof`, `math-olympiad`: competition math with adversarial verifiers. Not relevant to the current engineering scope.
- `project-artifact`: status pages. Not needed for the harness.

## Candidates from the web (not installed: third-party, marketplace not configured)

The user should decide whether to add any of these marketplaces. Each would need its own `claude plugin marketplace add`, and the code should be reviewed first.

IFC / BIM
- Blender/Bonsai/IfcOpenShell package by Impertio Studio, with OpenAEC skills on skills.sh: 73 skills, MIT, roughly 33 stars. Covers IfcOpenShell file I/O and a code validator. Best fit for IFC work. Source: https://github.com/Impertio-Studio/Blender-Bonsai-ifcOpenShell-Sverchok-Claude-Skill-Package
- DDC `ifc-data-extraction` (datadrivenconstruction/ddc_skills_for_ai_agents_in_construction): IFC parsing and extraction via IfcOpenShell. Source: https://www.skills.sh/datadrivenconstruction/ddc_skills_for_ai_agents_in_construction/ifc-data-extraction
- `ifc-mcp` (npm): IfcOpenShell as an MCP server. Source: https://cdn.jsdelivr.net/npm/ifc-mcp@0.1.17/README.md

Structural / civil calcs
- Civil Engineer (MCPMarket): Eurocode, ACI, AISC, ASCE; limit-state checks and foundations. Source: https://mcpmarket.com/tools/skills/civil-engineer
- AISC steel design (Smithery): AISC 360-22, LRFD/ASD. Source: https://smithery.ai/skills/gogohkm/aisc-steel-design
- ACI 318-25 beam checker: checks only, does not design, requires PE review. Source: https://assets-eu.researchsquare.com/files/rs-10009671/v1/06135fff86cfb8e05b07e05d.docx
- Structural Basics (SkillsDirectory): flags where an Engineer of Record must decide. Source: https://www.skillsdirectory.com/skills/nmor-structural-basics
- Dlubal CALC: commercial engineering software, not a skill. Source: https://www.dlubal.com/en/products/calc

Kaggle
- NVIDIA `nvidia-kaggle` plugin: full competition workflow, the most prominent option. Third-party marketplace. Source: https://mcpservers.org/agent-skills/nvidia/nvidia-kaggle-skill
- `shepsci/kaggle-skill`: credentials, research, notebooks, submissions, writeups, badges. Source: https://cdn.jsdelivr.net/gh/shepsci/kaggle-skill@main/README.md

Agent harness
- `dadwadw233/claude-code-harness`: harness blueprint skill, MIT. Source: https://raw.githubusercontent.com/dadwadw233/claude-code-harness/main/README.md
- Anthropic article on harness design patterns: reading, not a skill. Source: https://claude.com/resources/articles/harnessing-claudes-intelligence

## Gaps

- No official Anthropic or IfcOpenShell skill was found for IFC/BIM, CAD (DXF/STEP), or electrical/mechanical calcs. The `gh search` for "ifcopenshell skill claude" returned nothing.
- Engineering calc skills are checkers at best. Any output used in practice needs review by a licensed engineer.
- `dxf` and `step` CAD handling would need a custom skill built around ezdxf or OpenCascade.
