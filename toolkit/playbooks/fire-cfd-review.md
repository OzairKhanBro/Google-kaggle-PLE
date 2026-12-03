# Fire modelling (CFD) and fire test review

## When to use
Reviewing a fire CFD (FDS or similar) model or a smoke-control/egress analysis: inputs, grid, fire scenario, tenability criteria, results, and acceptance against a performance-based design brief. Also for reviewing fire test reports (ASTM E119, E84, UL listings) and writing a validation memo. Use `memo-writing` for the narrative and `constraint-register` for the criteria register.

## Workflow
1. Open the design brief / performance criteria and the AHJ-approved basis first. Extract: design fires (HRR peak, growth rate t², soot and CO yields), scenarios, tenability limits (visibility, temperature, FED/CO, radiant flux), available safe egress time (ASET) vs required (RSET) method, and acceptance margins (e.g., ASET ≥ 1.5× RSET or ASET − RSET ≥ 1 min).
2. Open the model input file(s) and the report. Extract: domain extents, mesh cell size δ and the characteristic fire diameter D* = (Q̇/(ρ_∞ c_p T_∞ √g))^(2/5), D*/δ (target 10–20 for design fires), open boundaries, obstructions, leakage, vents and mechanical exhaust rates, sprinkler activation modeling, and simulation time vs RSET.
3. Check the fire: HRR curve matches the brief (α for t² growth: slow 0.00293, medium 0.01172, fast 0.0469, ultra-fast 0.1876 kW/s²), fire area/HRRPUA consistent with the peak, soot yield (0.01–0.1 g/g) and CO yield per SFPE Handbook for the fuel, radiative fraction.
4. Check geometry vs drawings: room heights, door openings and widths, mechanical smoke exhaust cfm from the mechanical schedule, makeup air, ceiling features (beams, pockets) that affect detection.
5. Check numerics: mesh alignment and multi-mesh boundaries, time step, sensitivity run at finer mesh (if present), and whether results have reached a stable state at the reported time.
6. Results vs criteria at the measurement heights (typically 1.8–2.0 m above floor) along egress paths: visibility (10 m typical, 5 m small rooms), temperature (60°C), CO/FED (0.3 or per brief), heat flux (2.5 kW/m²). Determine ASET per path.
7. RSET: pre-movement time + travel time (SFPE hydraulic method, 1.0–1.2 m/s unimpeded, flow 1.3 persons/s/m effective width) per the brief's occupant load and detection time; compare to ASET with margin.
8. For fire test reports: check specimen matches the installed assembly (thickness, fasteners, orientation), test standard and edition, rating achieved vs required, conditions of acceptance (hose stream, temperature rise), and listing validity for the use.
9. Write the review memo with a findings table (item, requirement, model value, status, evidence page) and recommendations; produce the register.

## Codes and clauses
- IBC 2021 §104.11 (alternative methods), §909 (smoke control, §909.8 exhaust method, §909.4 analysis), §1004 (occupant load), §1017 (travel distance); IFC 2021 §909.
- NFPA 92-2021 (smoke control systems, Ch. 5 design, Annex on CFD), NFPA 101-2021 Ch. 5 (performance-based option, §5.2–5.8), NFPA 72 (detection times), NFPA 13 (sprinkler response).
- SFPE Engineering Guide to Performance-Based Fire Protection; SFPE Handbook (design fires, yields, egress); NIST FDS User and Validation Guides (mesh resolution D*/δ guidance); ISO 16730 (fire model assessment); ISO 13571 (tenability).
- ASTM E119 / UL 263 (fire resistance), ASTM E84 / UL 723 (flame spread), ASTM E2074/E2257 for specific assemblies, UL product directories.
- The AHJ-approved design brief governs criteria and margins over generic SFPE values; cite it.

## Quantities to compute
- D* (m) and D*/δ (dimensionless): 10–20 acceptable; < 4 unreliable.
- HRR peak (kW/MW): 1–5 MW typical design fires; α (kW/s²) per growth class.
- Exhaust rate (cfm or m³/s) vs plume mass flow (Heskestad) and smoke layer height.
- Visibility (m), temperature (°C), FED, flux (kW/m²) at 1.8–2.0 m vs limits.
- ASET and RSET (s) per path; margin ratio or difference.
- Travel distance (ft/m) and occupant load (persons) vs IBC tables.
- Fire resistance rating (h) achieved vs required.

## Common agent errors
- Reporting results at ceiling or at the fire location instead of on egress paths at head height.
- Accepting a coarse mesh (D*/δ < 5) without a sensitivity run.
- Mismatch between the brief's HRR curve and the model input (wrong α or wrong peak/area).
- Using the model's simulation end time as ASET without checking the first exceedance.
- RSET without pre-movement/detection time; using free-flow speeds in dense crowds.
- Unit slips: kW vs MW, m vs ft, cfm vs m³/s, °C vs K, g/g yields as %.
- Treating a listing for a different assembly orientation or thickness as valid.
- Stopping at "model runs" without comparing to criteria for every scenario.
- Editing the model input files or the brief's criteria.
- Register rows without the brief's clause or NFPA section.

## Verifier checklist
- [ ] Scenarios, HRR curves, yields, tenability limits, and margins cited to the brief.
- [ ] D* and D*/δ recomputed from the input file; mesh boundaries noted.
- [ ] Geometry and ventilation rates cross-checked against drawings/schedules (3 items).
- [ ] Exceedance times for each criterion along each path tabulated; ASET is the earliest.
- [ ] RSET components listed; margin evaluated per brief.
- [ ] Fire test specimen vs installed assembly comparison present (if applicable).
- [ ] Findings table has evidence page/file:line for every row.
- [ ] Deliverables as named; no model files modified.

## Toolkit
- `mechanical`: plume/HRR helpers if present, exhaust and airflow conversions; otherwise implement D* and Heskestad correlations inline with citations.
- `docs_io`: parse FDS input text and report tables/plots from PDF; render figures for reading curves; docx memo.
- `units`: kW/MW, m/ft, cfm/m³·s⁻¹.
- `register`, `selfcheck`.
