# Division 26 specification review and editing

## When to use
Reviewing, editing, or producing electrical specification sections (CSI Division 26, also 27/28 when bundled): checking that the spec matches the drawings and the owner's standards, resolving conflicts, updating references to current code editions, filling in project-specific blanks, and producing redlines or clean copies. Use `drawing-revision-package` when drawings also change.

## Workflow
1. Open the owner's design standards / master spec guidance and the instruction's scope first. Extract: which sections are in scope, required format (CSI 3-part: Part 1 General, Part 2 Products, Part 3 Execution), edition of referenced codes, approved manufacturers lists, and submittal/closeout requirements.
2. Open the drawings' general notes and one-line. Extract: voltage classes, equipment types, short-circuit ratings, enclosure types, conductor material, raceway types, and any items that must agree with the spec (e.g., "copper only", "AIC ratings per one-line").
3. Read the existing spec section(s) end to end. Build a table of every requirement: paragraph number, requirement, referenced standard and edition, and whether it is project-specific, boilerplate, or a blank placeholder ([____], "TBD").
4. Check references: standard numbers and editions (NEC 2023, NFPA 70E-2024, UL 489, UL 891, IEEE C57.12.xx, NEMA 250, ANSI C12.x) against the edition the project adopts; flag outdated or non-existent references.
5. Check coordination: spec vs drawings (ratings, materials, quantities), spec vs other sections (e.g., 26 05 26 grounding vs 26 24 16 panelboards), Part 2 products vs Part 3 execution (an execution requirement for a product that is not specified).
6. Make only the edits the instruction asks for. When editing: preserve paragraph numbering and the 3-part structure, use the same style (imperative mood, "shall" convention), and keep a change log listing paragraph, old text, new text, and reason.
7. Fill blanks only with values traceable to the drawings or owner standards; otherwise leave the placeholder and list it as an open item.
8. Produce the deliverable in the requested form (tracked changes docx, clean docx, redline PDF, markdown change log) and a register of requirements with status and evidence.

## Codes and clauses
- CSI MasterFormat 2020 numbering (26 05 19 conductors, 26 05 26 grounding, 26 05 33 raceways, 26 05 53 identification, 26 05 73 studies, 26 24 13 switchboards, 26 24 16 panelboards, 26 27 26 wiring devices, 26 28 16 enclosed switches and circuit breakers, 26 51 00 interior lighting) and CSI SectionFormat/PageFormat.
- NEC 2023 (NFPA 70) as the primary installation code; NFPA 70E-2024 (arc flash labels, 130.5); IBC 2021 Ch. 27 (references NEC).
- UL 67, 489, 508A, 891, 1008, 1558, 1741; NEMA 250, ICS, WD 6; IEEE C57.12.00/.91, 242, 1584-2018 (arc flash), 519-2022; ANSI C84.1 (voltage ranges).
- The owner's master spec and the project's adopted code edition override generic references; record the adopted edition in Part 1 "References".

## Quantities to compute
- Count of referenced standards and how many are current vs outdated (integers).
- Count of placeholders/blanks and how many were resolvable from sources.
- Coordination discrepancies between spec and drawings (list with sheet and paragraph).
- Ratings that must match: short-circuit ratings (kA, 10–100 kA), voltages (V), enclosure types (NEMA 1/3R/4X), conductor temperature ratings (°C).
- For lighting sections: LPD (W/ft²) or control requirements against ASHRAE 90.1-2022 §9 / IECC 2021 C405.
- Change log entries (integer), each with a reason.

## Common agent errors
- Rewriting boilerplate or reorganizing the section when only targeted edits were requested (scope creep).
- Updating a reference to an edition that does not exist or that the project does not adopt.
- Inventing manufacturer names or values for blanks.
- Missing a conflict because only Part 2 was read (Part 3 often carries ratings and testing).
- Breaking paragraph numbering, dropping headers, or changing "shall" to "should".
- Misreading a one-line AIC rating or voltage and propagating it into the spec.
- Stopping after reference checks without the drawing coordination pass.
- Producing a clean copy without a change log, so edits cannot be verified.
- Register rows missing paragraph numbers or the standard edition.

## Verifier checklist
- [ ] Scope of sections and the adopted code edition cited to the instruction/owner standard.
- [ ] Every edit appears in the change log with paragraph, old, new, reason; no edits outside the log.
- [ ] Paragraph numbering and 3-part structure intact (compare heading list before/after).
- [ ] Referenced standards exist and editions match the adopted set.
- [ ] Ratings/materials in the spec match the drawings (spot-check 5 items with sheet references).
- [ ] Blanks either filled with sourced values or listed as open items.
- [ ] Deliverable format (tracked vs clean) matches the request; file names exact.

## Toolkit
- `docs_io`: docx read/write for spec text and change logs; PDF text extraction for drawings' notes; markdown export.
- `register`: requirements register with paragraph, standard, status, evidence.
- `electrical`: cross-check ratings (voltage, AIC, ampacity) referenced in the spec.
- `selfcheck`: confirm the docx opens and is non-empty.
