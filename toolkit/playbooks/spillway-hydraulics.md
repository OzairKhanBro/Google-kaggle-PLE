# Spillway and open-channel hydraulics

## When to use
Spillway capacity (ogee, broad-crested, labyrinth, chute), weir and orifice discharge, stilling basin and energy dissipation, open-channel normal and critical depth, culvert and outlet works capacity, freeboard and dam-safety checks against a design flood. Use `memo-writing` for the narrative and `constraint-register` for the register.

## Workflow
1. Open the hydrology report or design criteria first. Extract: design inflow hydrograph or peak (IDF, PMF, 100-yr), reservoir stage–storage–discharge curves, normal pool, maximum pool, dam crest elevation, required freeboard, and the governing regulatory classification (hazard class).
2. Open the spillway drawings. Extract crest elevation, crest length L, crest shape (ogee design head H_d, broad-crested width, labyrinth cycles), approach channel geometry, pier/abutment count and shapes, chute slope and width, basin invert and length, tailwater rating.
3. Weir discharge: Q = C·L_eff·H^1.5 with L_eff = L − 2(N·K_p + K_a)·H (USBR). Use C from the ogee design charts (C_d ≈ 3.95 ft^0.5/s at H = H_d, lower at H < H_d, ~3.0–3.3 for broad-crested). Build the rating curve over the range of heads.
4. Route the design hydrograph through the reservoir (modified Puls / level-pool) if an inflow hydrograph is given; otherwise compare the peak with the rating directly. Record max pool and compare to crest minus freeboard.
5. Chute: compute flow depth and velocity by gradually varied flow (standard step) or Manning normal depth; check Froude number, cavitation index σ at high velocities, and wall height with air entrainment/bulking allowance.
6. Stilling basin: compute y_1, Fr_1 at the toe, conjugate depth y_2 = y_1/2·(√(1+8Fr_1²) − 1), compare tailwater to y_2 (basin type by USBR EM-25: Type II/III/IV by Fr and velocity), basin length from the charts, end sill/baffle dimensions.
7. Approach and downstream channels: Manning Q = (1.49/n)·A·R^(2/3)·S^0.5 (SI: 1/n); check velocity against lining limits and freeboard.
8. Sensitivity: report discharge at ±10% on C and at crest elevation tolerances; identify which parameter governs.
9. Ledger all inputs with page references, generate the rating table and the register, and write the memo.

## Codes and clauses
- USBR Design of Small Dams (3rd ed.) Ch. 9 (spillways) and Ch. 10 (outlet works); USBR Engineering Monograph 25 (hydraulic jump basins); USACE EM 1110-2-1603 (spillway hydraulic design), EM 1110-2-1601 (channels), HDC charts (ogee coefficients, pier contraction).
- FEMA P-94 / FEMA Federal Guidelines for Dam Safety (freeboard, IDF selection); state dam safety regulations govern IDF and freeboard; cite the regulation if provided.
- FHWA HDS-5 (culverts), HEC-14 (energy dissipators), HEC-22 (drainage) when conduits or inlets are involved.
- Chow, Open-Channel Hydraulics (critical/normal depth, GVF); Henderson for jumps.
- Project design criteria override textbook coefficients; record where you follow them.

## Quantities to compute
- Head over crest H (ft/m) and L_eff (ft/m).
- Discharge coefficient C: ogee 3.3–4.0 (ft units) / 1.8–2.2 (SI); broad-crested 2.6–3.1 (ft).
- Rating Q(H) (cfs or m³/s); check Q at design head vs required design flood.
- Maximum pool elevation (ft/m) and residual freeboard (ft/m), typically ≥ 2–3 ft or per regulation.
- Chute depth y, velocity V (ft/s, m/s; 30–100 ft/s high-head), Fr (dimensionless).
- y_1, y_2, tailwater, basin length L_B (ft/m); jump stable if TW ≥ y_2 (often 1.05·y_2 margin).
- Manning n (0.012–0.016 concrete, 0.025–0.035 riprap/earth).

## Common agent errors
- Using H as head to design-head ratio incorrectly, or using the ogee C at H_d for all heads.
- Forgetting pier and abutment contractions (L_eff), or applying contraction per pier side incorrectly (2 sides per pier).
- Mixing 1.49 (US) and 1.0 (SI) in Manning; mixing ft and m in H^1.5.
- Reporting required capacity met from the peak without routing when a hydrograph and storage are given (over-conservative, may fail freeboard conclusions either way).
- Freeboard measured to the wrong reference (top of parapet vs crest vs core).
- Tailwater taken as fixed when a rating curve is given.
- Stopping at crest capacity without the chute and basin checks when the drawings include them.
- Editing the reservoir curves or hydrology inputs.
- Register rows with no USBR/USACE reference or no drawing sheet.

## Verifier checklist
- [ ] Design flood, crest elevation, L, piers, freeboard requirement cited to report/sheet.
- [ ] L_eff and C derivation shown; rating table recomputed at two heads within 5%.
- [ ] Routing performed if a hydrograph and storage are provided; max pool stated.
- [ ] Freeboard conclusion consistent with max pool and the stated datum.
- [ ] Chute depth/velocity and Fr computed; cavitation flagged if V > ~65 ft/s.
- [ ] Jump: y_1, Fr_1, y_2, tailwater, basin type and length shown.
- [ ] Units consistent (all ft–cfs or all m–m³/s).
- [ ] Deliverables as named; memo numbers trace to the ledger.

## Toolkit
- `mechanical` (fluids helpers): Manning normal/critical depth, Darcy–Weisbach for conduits, hydraulic jump conjugate depth; weir/orifice equations where provided, else implement inline from the cited monograph.
- `units`: ft/m, cfs/m³·s⁻¹, ft/s/m·s⁻¹.
- `docs_io`: extract stage–storage tables and drawing callouts from PDFs; xlsx rating table with formulas.
- `register`, `selfcheck` for the register and deliverable checks.
