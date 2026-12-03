# Engineering memo and report writing

## When to use
Any deliverable that is a narrative: design memo, review memo, basis of design, technical letter, non-conformance report, recommendation, or the final summary message that accompanies calculations. Use with the discipline playbook that produced the numbers and with `constraint-register` for the compliance table.

## Workflow
1. Open the instruction first. Extract: audience (owner, AHJ, contractor, internal reviewer), required format and file name (docx, pdf, md), required sections or template, page/word limits, and every question the memo must answer. Write those questions down verbatim; the memo must answer each one explicitly.
2. Open the calculation ledger and register produced by the analysis. Every number in the memo must come from a ledger row; do not recompute in prose.
3. Draft the structure (unless a template is mandated): Title block (project, subject, date, author role, revision); Purpose (one paragraph); Sources reviewed (list with document names, dates, sheet/page); Basis and assumptions (codes/editions, design criteria, limits of the review); Findings (numbered, each with requirement, observed value, status, evidence); Calculations summary (table with inputs, method, results, units); Conclusions (direct answers to the instruction's questions); Recommendations (actionable, prioritized); Limitations and open items; Attachments (register, calc workbook, figures).
4. Write findings as "requirement → observed → status → evidence" sentences. Cite clauses with edition. State units on every number. Round sensibly (3 significant figures for loads, 2 for percentages, whole units for counts) but keep full precision in the workbook.
5. Make the conclusion unambiguous: "complies / does not comply / cannot be determined because X". If the task asked a yes/no question, answer it in the first sentence of Conclusions.
6. Flag assumptions and their effect on the conclusion; flag conflicts between sources and which governs; never silently pick.
7. Produce the file in the requested format with headings, numbered lists, and tables that render (no raw markdown in docx). Keep within limits. Name the file exactly as requested.
8. Write the final summary message: deliverable list with paths, key numbers with units, conclusion, and caveats, so a reader who opens nothing else knows the result.

## Codes and clauses
- Cite the governing documents by name, edition, and clause the way the discipline playbooks do (e.g., ASCE 7-22 §12.8, NEC 2023 310.16, ACI 318-19 §22.6, IBC 2021 §1806, ASHRAE 90.1-2022 §6.5.1, NFPA 13-2022 §10.2); a project spec paragraph (26 05 19 ¶2.3.B) when it overrides.
- Professional practice: NSPE Code of Ethics §II.2 (competence, signing only work you have reviewed), §II.3 (objective and truthful statements); state board rules on who may seal. An agent-written memo must say it is a draft for review by the engineer of record and must not fabricate a seal, signature, or license number.
- ASCE/CASE guidelines for engineering reports and the owner's report template (if provided) override the default structure.

## Quantities to compute
- Count of instruction questions vs count answered explicitly (must be equal).
- Count of numbers in the memo vs ledger rows cited (every number maps to one).
- Word/page count vs the limit (integer); heading count vs template.
- Pass/Fail/Open totals copied from the register (must match it exactly).
- Attachments listed vs files delivered (must match).

## Common agent errors
- Answering a different question than asked, or burying the answer; no explicit yes/no when one was requested.
- Numbers in prose that disagree with the workbook (rounding drift, stale draft).
- Missing units or mixed units in one table; percentages as fractions.
- Wrong clause number or edition in a citation; citing a standard that was not among the sources without saying so.
- Hedged language where the evidence is definite, or definite language where it is not.
- Adding recommendations outside scope, or editing source documents.
- Fabricating sources, dates, names, seals, or review history.
- Markdown syntax left in a docx; tables that do not render; headings missing.
- Stopping without the final summary message or with a summary that omits a deliverable.
- Register totals in the memo that do not match the register file.

## Verifier checklist
- [ ] Each question in the instruction is answered explicitly; quote the sentence that answers it.
- [ ] Spot-check 10 numbers: memo value equals ledger/workbook value and units.
- [ ] Every clause cited exists in the stated edition and supports the sentence.
- [ ] Sources list matches the files actually provided; no invented documents.
- [ ] Conclusions state comply/not comply/undetermined with reason.
- [ ] Assumptions and conflicts listed; governing source named.
- [ ] Format, file name, section order, and limits match the instruction/template; file opens.
- [ ] Draft/for-review status stated; no fabricated seal or signature.
- [ ] Final summary message lists every deliverable path and the key numbers.

## Toolkit
- `docs_io`: docx writer (headings, paragraphs, bullets, tables), markdown export, PDF text extraction for quoting sources; zip build for attachments.
- `register`: markdown export of the register for embedding; totals for the summary.
- `units`: consistent unit formatting for tables.
- `selfcheck`: docx/pdf open check before finishing.
