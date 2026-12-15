# Constraint register

## When to use
Whenever a task provides requirements (code clauses, specification paragraphs, owner criteria, drawing notes) and asks for compliance, a design, a review, or a checklist. The register is the backbone of the verification: one row per enforceable requirement, with the value required, the value provided, status, and evidence. Produce it even when not explicitly requested if the deliverable is a review or a design memo; produce it exactly as specified when it is a named deliverable.

## Workflow
1. Open the instruction first. Extract every explicit deliverable, every numeric or binary requirement, and every referenced document. Each becomes a candidate row.
2. Open each referenced source (spec sections, code excerpts, reports, drawings, owner standards). Walk them paragraph by paragraph and extract requirements: look for "shall", "minimum", "maximum", "not less than", "not exceed", tables with limits, and notes on drawings. Record the clause/paragraph/sheet and the verbatim requirement.
3. Normalize each row: ID (stable, sequential by source: e.g., S-01 for spec, C-01 for code, D-01 for drawing, I-01 for instruction), requirement (one sentence), source (document + clause/page), required value with units, provided value with units (filled after the analysis), status (Pass / Fail / N/A / Open with reason), evidence (deliverable file + sheet/cell/section or calc ledger ID).
4. De-duplicate and resolve hierarchy: when a project spec is stricter than the code, keep both rows and mark the governing one; when they conflict, flag "conflict" and state which was used and why. Between project documents: AHJ/authority letter > addendum/bulletin > RFI response > field directive > issued-for-construction set > bid set > permit set > preliminary. Within one class the latest date or revision wins. Same date with different values: record both, mark the row Open with the conflict in its evidence, and state the assumption in the final message.
5. Run the analysis; fill "provided" from computed values with the same units as "required"; set status by direct comparison. Never set Pass without a number or a verified fact. Where the task asks us to choose a design, target DCR <= 0.90 (guard band). Any provided/required ratio >= 0.95 is written in the evidence as "near limit", so a rounding difference cannot flip the verdict.
6. Add rows for deliverable completeness (file exists, opens, named correctly) and for scope limits (no unrequested changes).
7. Export in the required format (xlsx with one row per requirement and a header row matching the required column names; or markdown table; or csv), with the column order the instruction specifies if any. Keep IDs stable between drafts.
8. Summarize counts (Pass/Fail/N/A/Open) at the top of the memo; list every Fail and Open with the recommended action.

## Codes and clauses
- Column semantics follow common QA practice (ISO 9001:2015 §8.3.4 design verification records; ISO 19650-2 information requirements) and the project's own compliance matrix template if provided; the template's column names and order override the default schema.
- Source citations must name the standard, edition, and clause (e.g., NEC 2023 310.16; ASCE 7-22 §12.8.1.1; ACI 318-19 §22.6.5.2; IBC 2021 §1806.2; ASHRAE 90.1-2022 Table 6.8.1-1; NFPA 13-2022 §10.2.4) or the spec section and paragraph (e.g., 26 05 19 ¶2.3.B) or the sheet and note (S-001 General Note 7).
- When the instruction cites a clause, use that clause ID verbatim as the source even if you believe the numbering is different in another edition; add the edition in parentheses.

## Quantities to compute
- Row count (integer): compare with the number of "shall"/limit statements found; a large gap means missed rows.
- Pass/Fail/N/A/Open counts; Open should trend to zero before finalization.
- Each "required" and "provided" pair carries identical units; ratio provided/required (dimensionless) for numeric limits, with the direction of compliance stated (≤ or ≥).
- Evidence coverage: fraction of rows with a file/sheet/cell or ledger ID (target 100%).
- Conflict count between sources and the governing choice per conflict.

## Common agent errors
- Rows with a status but no provided value or evidence ("Pass" by assertion).
- Missing rows for requirements buried in notes, tables, or Part 3 of a spec.
- Wrong clause number (adjacent clause, wrong edition, wrong article) or quoting a table title instead of the table number.
- Units mismatch between required and provided (psf vs kPa; kW vs kVA; % vs fraction).
- Marking N/A to avoid a check that actually applies.
- Changing IDs between drafts so earlier references break.
- Column names that do not match the required template; extra or missing columns.
- Stopping at code rows and omitting instruction/deliverable rows.
- Putting the register inside the memo only when a standalone file was required (or the reverse).

## Verifier checklist
- [ ] Every explicit requirement in the instruction has a row.
- [ ] Spot-check 10 rows: clause exists in the cited source and says what the row says.
- [ ] Every Pass has a provided value with units and an evidence pointer that resolves (file opens, cell/section exists).
- [ ] Every Fail/Open has a stated action.
- [ ] Required vs provided units identical on every numeric row.
- [ ] Conflicts flagged with the governing source named.
- [ ] Column names and order match the template; file format and name match the instruction.
- [ ] Counts at the top of the memo equal the register totals.

## Toolkit
- `register`: schema (ID, Requirement, Source, Required, Provided, Status, Evidence), add rows, export to xlsx and markdown; column rename to a project template.
- `docs_io`: PDF regex search for "shall"/"minimum"/"maximum" to harvest candidate rows with page numbers; xlsx read of a provided template.
- `units`: normalize required/provided units with the `Q` wrapper.
- `selfcheck`: confirm the exported register opens and has the header row.
