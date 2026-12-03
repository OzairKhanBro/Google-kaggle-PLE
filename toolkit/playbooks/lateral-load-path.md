# Lateral load path (wind and seismic)

## When to use
Any task that asks for base shear, story forces, diaphragm shear, collector forces, shear-wall or braced-frame demands, drift, or a check of an existing lateral system against ASCE 7. Also use when a drawing set is given and the question is "does the load get from roof to foundation". Pair with `constraint-register` when a register is a deliverable and `memo-writing` when a narrative is required.

## Workflow
1. Open the structural general notes sheet (S-001 or similar) first. Extract: risk category, site class, S_S/S_1 or S_DS/S_D1, R, Ω0, Cd, I_e, wind speed V, exposure, enclosure classification, roof and floor dead loads, importance factors. If a geotechnical report exists, confirm site class from it, not from the notes alone, and record any conflict.
2. Open the framing plans. Record diaphragm type (flexible/rigid/semirigid per ASCE 7 §12.3.1), level heights, plan dimensions, and the locations of vertical elements (shear walls, braced bays, moment frames). Note the gridlines bounding each element.
3. Build the mass/weight table level by level: W_x = area × (dead + partitions + 25% storage live if applicable + snow if p_f > 30 psf, 20% of it). Sum to W. Write each line with its source sheet.
4. Compute seismic: T_a = C_t·h_n^x; C_s per §12.8.1.1 including the minimum and the S_1 ≥ 0.6g floor; V = C_s·W; vertical distribution F_x = C_vx·V with k from T. Compute wind: q_z, G, C_p or C_f, p = q·G·C_p, and the story shears from the projected area for each principal direction and the four load cases of Fig. 27.3-8 (MWFRS directional) or the simplified method where allowed.
5. Trace the governing shear through each diaphragm: unit shear v = V_diaph / L_diaph for flexible diaphragms (tributary), or distribute by rigidity for rigid diaphragms including accidental torsion (5% eccentricity, §12.8.4.2). Compute chord force T = M_diaph / depth and collector (drag) forces at diaphragm discontinuities, amplified by Ω0 where §12.10.2.1 applies.
6. Distribute to vertical elements. For each wall/frame line: shear, overturning moment, resisting dead load, net uplift, hold-down force. Apply redundancy ρ (§12.3.4) and the load combinations of §2.3 (strength) or §2.4 (allowable) consistently with the design method stated in the notes.
7. Check capacity against the stated system (wood shear wall per SDPWS tables, steel deck per manufacturer/SDI DDM, masonry per TMS 402, concrete per ACI 318 Ch. 18). State D/C per element.
8. Drift: δ_x = C_d·δ_xe / I_e against Table 12.12-1 limits.
9. Record every input, intermediate, and result in the ledger with sheet/clause references. Produce the deliverable exactly in the requested format and file names.

## Codes and clauses
- ASCE 7-22: §11.4 (site coefficients, S_DS/S_D1), §12.2 (Table 12.2-1, R/Ω0/Cd), §12.3 (diaphragm flexibility, irregularities, ρ), §12.8 (ELF: C_s, T_a, vertical distribution, torsion), §12.10 (diaphragm and collector design, §12.10.3 alternative), §12.12 (drift), Ch. 26–30 (wind), §2.3/§2.4 (combinations).
- IBC 2021: §1613 (earthquake loads, references ASCE 7), §1604.3 (deflection), §1605 (combinations).
- AISC 360-22 / AISC 341-22 for steel; ACI 318-19 Ch. 18 for concrete SFRS; SDPWS 2021 for wood; TMS 402/602-22 for masonry; SDI DDM04 for steel deck diaphragms.
- A project specification or general notes sheet may fix R, site class, or the analysis method; the project document governs over code defaults. Say so when you use it.

## Quantities to compute
- Seismic weight W per level (kips or kN); typical 60–120 psf floors, 15–30 psf light roofs.
- C_s (dimensionless): typically 0.03–0.25; outside 0.01–0.4 is suspicious.
- Base shear V (kips/kN); V/W should equal C_s.
- Story forces F_x and story shears V_x; sum of F_x must equal V within rounding.
- Diaphragm unit shear v (plf or kN/m): 100–1,500 plf wood/deck; higher for concrete.
- Chord/collector forces (kips/kN), hold-down forces (kips/kN).
- Wind pressures p (psf/kPa): 10–60 psf typical for V = 100–150 mph.
- Drift ratio Δ/h: must be below 0.007–0.025 per Table 12.12-1.

## Common agent errors
- Using S_S/S_1 directly as S_DS/S_D1 (forgetting 2/3·F_a·S_S).
- Wrong R for the system actually drawn (e.g., special vs ordinary frame) or mixing R between directions.
- Treating a flexible diaphragm as rigid or vice versa; forgetting accidental torsion.
- Mixing strength (LRFD) demands with allowable (ASD) capacities, or applying 0.7E twice.
- Unit slips: psf vs ksf, plf vs klf, ft vs in in moment arms, kN vs kip in tables.
- Misreading gridline labels or span direction from a plan callout, so the tributary width is wrong.
- Omitting partitions, snow, or storage in W; counting the ground floor slab-on-grade as seismic mass.
- Stopping after base shear when the task asks for element-level demands.
- Editing drawings or notes that were not requested; adding sheets to the deliverable set.
- Register rows with no clause or no evidence (page/sheet) cited.

## Verifier checklist
- [ ] S_DS, S_D1, site class, R, Ω0, Cd, I_e match the general notes or geotech report (cite sheet/page).
- [ ] W per level recomputed from the stated unit loads and areas within 5%.
- [ ] C_s obeys the §12.8.1.1 minimums and caps; T_a uses the right C_t/x for the system.
- [ ] Σ F_x = V; story shears are cumulative from the top.
- [ ] Diaphragm type stated and justified; torsion included if rigid.
- [ ] Each vertical element line has shear, OTM, uplift; combinations identified by equation number.
- [ ] Units consistent in every table; no mixed ASD/LRFD.
- [ ] Deliverable file names and formats match the instruction exactly; no unrequested files changed.
- [ ] Every number in the memo traces to a ledger row with a source.

## Toolkit
- `structural`: ELF base shear and vertical distribution, wind velocity pressure, diaphragm unit shear, shear-wall aggregation, load combinations, AISC shape properties, deck capacity interface.
- `units`: psf/kPa, kip/kN, ft/m conversions; the `Q` wrapper to refuse mixed-unit sums.
- `docs_io`: extract general notes text and tables from PDFs; render a plan region to an image for reading callouts.
- `cad`: DXF layer/text extraction to pull gridline spacing and wall lengths.
- `register`: emit the constraint register with clause and evidence columns.
- `selfcheck`: confirm the xlsx/docx/zip opens before finishing.
