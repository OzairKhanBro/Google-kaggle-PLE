# Drawing revision package (bulletin, addendum, ASI, record set)

## When to use
Producing or reviewing a set of revised drawings: revision clouds and deltas, title-block updates, a transmittal or bulletin narrative, cross-sheet coordination, and a change log. Also for DXF/PDF edits that must preserve everything not in scope. Use `division-26-specs` when specifications change alongside, and `memo-writing` for the narrative.

## Workflow
1. Open the instruction and the project's drafting standard (CAD standard, title-block legend, revision numbering convention, cloud/delta conventions) first. Extract: the exact change requested, affected sheets, revision designator to apply (number, letter, date, description), issue purpose (bulletin, addendum, ASI, for construction, record), and whether clouds are required on the current revision only.
2. Open the drawing index and each affected sheet. Extract: current revision block entries, sheet title, scale, north arrow, and every callout, detail reference, and schedule entry that touches the changed element (detail bubbles, section cuts, keynotes, matchlines).
3. Trace the change across sheets: a changed beam size appears on the framing plan, the beam schedule, the section, and possibly a connection detail; a relocated panel appears on the power plan, the one-line, the panel schedule, and the riser. Build a cross-reference table before editing.
4. Edit each sheet: change only the entities in scope; keep layers, text styles, and block definitions unchanged; place a revision cloud on the revision layer around the changed area with a delta tag; add the revision block line (delta, date, description, by/checked) on the title block; update any "ISSUED FOR" stamp as instructed.
5. Preserve everything else: compare entity counts and text content by layer before and after; any unexpected difference is a defect.
6. Produce the transmittal/bulletin: list of sheets with revision numbers, a one-paragraph narrative of the change, reason, and cost/schedule impact flag if requested; a change log table (sheet, location/grid, previous, new, reason).
7. Package in the requested format: PDF set with correct sheet order and page size, DXF/DWG per sheet, zip with the required folder structure and file names; verify each file opens.
8. Ledger every change with sheet, gridline, and source instruction; produce the register if required.

## Codes and clauses
- Project CAD/BIM standard and the owner's drafting manual govern revision conventions; cite the paragraph.
- US National CAD Standard v6 (NCS: Uniform Drawing System Module 1 sheet identification, Module 7 revisions/deltas; layer naming per AIA CAD Layer Guidelines).
- AIA A201-2017 §7 (changes in the work: Change Order, Construction Change Directive, minor changes/ASI §7.4), §3.11 (record documents) for issue purpose terminology; EJCDC C-700 §11 equivalents.
- ASME Y14.35 (revision of engineering drawings) and Y14.100 for revision-block practice on equipment drawings.
- IBC 2021 §107.4 (amended construction documents must be submitted for review) where the change affects permitted work.
- State board rules on sealing: a revised sheet must carry the PE seal/date per the applicable board; do not add or alter seals.

## Quantities to compute
- Count of affected sheets and of cross-references touched (integers); each should be in the change log.
- Entity/text count per layer before vs after (integers); difference should equal in-scope edits only.
- Revision block entries added (one per affected sheet).
- Changed dimensional values (ft-in/mm) with old and new; sanity check sums (e.g., string dimensions still add up).
- Page count and sheet order of the PDF set vs the index.
- Zip member count vs required list.

## Common agent errors
- Editing the change on one sheet but not the schedule/section/detail that references it.
- Removing old clouds or leaving clouds from earlier revisions when the standard says current-only (or vice versa).
- Changing text styles, layers, or scale while editing; exploding blocks; shifting the title block.
- Wrong revision designator or date; description not matching the bulletin narrative.
- Dimension strings that no longer add up after a change; stale overall dimension.
- Unit slips: ft-in vs decimal ft vs mm in DXF text; wrong drawing units in the header.
- Rendering only a thumbnail and missing small callouts in the changed area.
- Stopping after the drawing edit without the transmittal/change log, or without opening the output to confirm.
- Unrequested "improvements" to the drawings.
- Register rows without sheet and grid reference.

## Verifier checklist
- [ ] Change request text quoted; affected sheets list derived from cross-reference trace.
- [ ] Each affected sheet has: edited entity, cloud on revision layer, delta tag, revision block line (correct designator/date/description).
- [ ] Layer-by-layer entity and text diff shows only in-scope changes.
- [ ] Cross-referenced schedules/sections/details updated consistently (spot-check 3).
- [ ] Dimension strings and overall dimensions consistent after the change.
- [ ] PDF/DXF/zip opens; page order and names match the index/instruction.
- [ ] Transmittal lists sheets and revisions matching the title blocks.
- [ ] No seals added/altered; no files outside scope modified.

## Toolkit
- `cad`: DXF read of layers/entities/text with coordinates, revision cloud and text insertion on a target layer, before/after entity diffs, gridline lookup.
- `docs_io`: PDF page render for visual checks, PDF text extraction of title blocks, docx transmittal, zip build with validation.
- `units`: ft-in/decimal/mm conversions for dimension text.
- `register`, `selfcheck` (DXF/PDF/zip open checks).
