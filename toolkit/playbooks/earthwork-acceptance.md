# Earthwork and compaction acceptance

## When to use
Reviewing field density test reports, Proctor data, lift thickness and moisture compliance, cut/fill quantities, subgrade/fill acceptance, and writing a non-conformance or acceptance memo. Use `shoring-and-groundwater` if dewatering is involved and `footing-design-and-settlement` if the fill supports foundations.

## Workflow
1. Open the project specification (Division 31 23 00/31 23 23 earthwork, or DOT standard spec) first. Extract: required percent compaction per zone (structural fill, utility trench, pavement subgrade, landscape), moisture range (e.g., −2 to +3% of optimum), maximum lift thickness, test method (ASTM D698 standard or D1557 modified), test frequency (e.g., one per 2,500 ft² per lift), material gradation/plasticity limits, and oversize correction rules.
2. Open the geotechnical report for site-specific recommendations that may tighten the spec (e.g., 95% modified under footings, 92% elsewhere) and for Proctor curves of borrow sources.
3. Open the lab Proctor reports. Extract max dry density γ_d,max and optimum moisture w_opt per material/source, with the test method and date. Verify each field test cites a Proctor that matches the material.
4. Open the field density reports (nuclear gauge ASTM D6938, sand cone D1556, drive cylinder D2937). For each test: location (station/offset or grid), elevation/lift, wet density, moisture, dry density, Proctor used, percent compaction, pass/fail as reported.
5. Recompute: γ_d = γ_wet / (1 + w); % compaction = γ_d / γ_d,max × 100; moisture deviation = w − w_opt. Apply oversize correction (ASTM D4718) if the spec requires. Flag any test where the report's arithmetic disagrees with yours.
6. Check lift thickness from elevations between successive tests at the same location; check frequency against area/volume placed per lift from the daily reports.
7. Compare each test to the zone-specific requirement. List failures and whether a retest after reworking passed. Identify untested zones or lifts.
8. If quantities are asked: compute cut/fill from cross-sections (average end area) or surfaces (prismoidal/DTM), apply shrink/swell factors from the geotech report, and reconcile with pay quantities.
9. Write the acceptance/non-conformance memo with a tabulated test summary, and the register with spec clause per row.

## Codes and clauses
- ASTM D698 (standard Proctor), D1557 (modified Proctor), D6938 (nuclear gauge), D1556 (sand cone), D2937 (drive cylinder), D4718 (oversize correction), D2216 (moisture), D2487 (USCS classification), D4318 (Atterberg).
- IBC 2021 §1804 (excavation, grading, fill), §1804.6 (compacted fill material, controlled fill per geotech report), §1705.6 and Table 1705.6 (special inspections for soils).
- AASHTO T 99 / T 180 (DOT equivalents), T 310 (nuclear).
- Project spec Division 31 20 00 / 31 23 00 series; the spec and the geotech report govern percent compaction and moisture ranges over code minimums. Cite the spec paragraph.

## Quantities to compute
- Dry density γ_d (pcf or kN/m³): 95–135 pcf typical for compacted soils.
- Percent compaction (%): 90–100%; > 105% of standard Proctor is suspect (wrong Proctor or gauge error).
- Moisture deviation (percentage points): usually within −2/+3 of optimum.
- Lift thickness (in/mm): 8–12 in loose typical; must be ≤ spec.
- Test frequency: tests per volume (yd³/m³) or area per lift versus the spec requirement.
- Cut/fill volumes (yd³/m³) with shrink/swell factors (0.85–1.25).
- Pass/fail counts and the fraction of lifts with coverage.

## Common agent errors
- Comparing a field density to the wrong Proctor (different material or method, D698 vs D1557).
- Using wet density instead of dry density for percent compaction.
- Ignoring the moisture window; reporting pass on density alone when the spec requires both.
- Misreading station/offset or elevation columns; collapsing multiple lifts into one.
- Unit slips: pcf vs kg/m³, % moisture as a fraction, in vs ft lifts.
- Not noticing missing tests (frequency shortfall) or retests that were never performed.
- Stopping at "all tests pass" without checking arithmetic in the reports.
- Editing the source reports or renaming test IDs.
- Register rows lacking the spec paragraph or the ASTM method.

## Verifier checklist
- [ ] Required % compaction, moisture window, lift thickness, and test frequency cited to spec paragraph and geotech page.
- [ ] Each field test maps to a Proctor of the same material/method.
- [ ] Recomputed γ_d and % compaction agree with the report within 0.5 points; discrepancies listed.
- [ ] Failures and retests tabulated with locations; untested zones identified.
- [ ] Lift thickness and frequency compliance stated with evidence.
- [ ] Quantities (if asked) show method and shrink/swell factor.
- [ ] Memo conclusion is accept / accept with conditions / reject, consistent with the table.
- [ ] Deliverable names and formats match the instruction.

## Toolkit
- `geotech`: compaction acceptance (% Proctor and moisture-window checks), oversize correction, cut/fill by average end area.
- `units`: pcf/kN·m⁻³, in/mm, yd³/m³.
- `docs_io`: parse test report tables from PDF; write the xlsx summary with formulas; docx memo.
- `register`: spec-clause register; `selfcheck` for the output files.
