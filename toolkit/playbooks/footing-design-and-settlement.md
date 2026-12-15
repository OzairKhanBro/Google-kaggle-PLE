# Footing design and settlement

## When to use
Spread or strip footing sizing, bearing capacity checks, immediate and consolidation settlement, differential settlement limits, ground-improvement (aggregate pier) evaluation, or review of a foundation plan against a geotechnical report. Use `shoring-and-groundwater` for excavation support and `earthwork-acceptance` for fill QC.

## Workflow
1. Open the geotechnical report first. Extract: boring logs near the footing, groundwater depth, unit weights γ, φ' and c' (or S_u), N60/CPT values, consolidation parameters (C_c, C_r, e_0, σ'_p), recommended allowable bearing pressure, minimum embedment D_f, frost depth, and any settlement limit stated. Note the report date and its stated design assumptions.
2. Open the structural foundation plan and column schedule. Extract column loads (D, L, L_r, S, W, E separately, service and factored), footing marks, plan dimensions, thickness, reinforcing, and top-of-footing elevation. Confirm the elevation datum matches the boring logs.
3. Decide the design basis: allowable bearing (service loads, FS ≈ 3 on ultimate) or LRFD with resistance factors (AASHTO/IBC §1806). Use what the project documents say.
4. Bearing: compute q_ult by Terzaghi/Meyerhof/Vesic with shape, depth, and inclination factors; apply groundwater correction to γ when the water table is within B below the base. q_allow = q_ult / FS. Compare with the report's recommendation; the lower governs unless the report explicitly supersedes.
5. Size: A_req = P_service / q_allow (net, subtract footing self-weight and overburden only if the report gives net pressure). Check eccentricity e ≤ B/6; if not, use effective width B' = B − 2e.
6. Settlement: immediate (elastic, E_s from N or CPT, influence factor I), consolidation Δ = Σ [C_c/(1+e_0)]·H·log(σ'_f/σ'_0) for NC clay, with the C_r branch below σ'_p. Use Boussinesq or 2:1 spread for Δσ at mid-layer. Sum layers; compare total and differential (Δ/L between adjacent columns) against the limit (commonly 1 in / 25 mm total, 1/500 angular distortion).
7. Structural: one-way shear at d from the column face, two-way (punching) shear at d/2, flexure at the column face, development length, minimum reinforcement, bearing on concrete (ACI 318-19 §22.8), dowels.
8. Ledger every input with page and sheet references; produce the register, calc table, and memo as required.

## Codes and clauses
- IBC 2021 §1803 (geotech investigation), §1806 (presumptive bearing, Table 1806.2), §1808–§1809 (foundations, shallow), §1809.4 (frost depth), §1808.3.1 (load combinations for foundations).
- ASCE 7-22 §2.4 (ASD combinations used for bearing), §2.3 (strength for concrete design), §12.13 (seismic foundation design).
- ACI 318-19: §13.2–13.3 (footings), §22.5/22.6 (one-way and two-way shear), §22.8 (bearing), §7.6/§9.6 (minimum steel), Ch. 25 (development).
- Bearing/settlement methods: Terzaghi 1943, Meyerhof 1963, Vesic 1973; consolidation per Terzaghi 1D theory; Schmertmann 1978 for sands. Cite the method used by name.
- The geotechnical report is a project document and governs over textbook defaults; record where you deviate.

## Quantities to compute
- q_ult (ksf/kPa): 5–40 ksf for competent soils; q_allow 1.5–8 ksf (75–400 kPa) typical.
- Footing B × L × t (ft/m, in/mm): isolated 3–12 ft; thickness ≥ 12 in; d ≥ 6 in per ACI.
- Bearing pressure q_actual (ksf/kPa) ≤ q_allow; eccentricity e (ft) vs B/6.
- Immediate settlement (in/mm): 0.1–1 in typical.
- Consolidation settlement (in/mm) and time rate t_90 if asked (c_v in ft²/yr).
- Differential settlement and angular distortion (dimensionless, 1/300–1/500 limits).
- V_u one-way, V_u two-way (kips/kN) vs φV_c; A_s (in²/ft) vs min.

## Common agent errors
- Using gross instead of net bearing pressure (or vice versa) relative to how the report states q_allow.
- Ignoring groundwater within the bearing zone; using moist γ where buoyant γ' applies.
- Using factored loads for bearing and settlement (should be service loads), or service loads for concrete design.
- Treating a clay layer as sand (or skipping the C_r branch when σ'_0 < σ'_p).
- Masked failure: Where a shortcut and a full method exist (e.g. recompression-only vs full consolidation settlement, VD without lug or termination limits, flexure without deflection), compute both; if the verdicts differ, the full method governs and a pass that relies on the shortcut is a gap. Here: when σ'_0 + Δσ exceeds σ'_p, use the full C_r (to σ'_p) + C_c (beyond) settlement; recompression-only passes a footing that fails.
- Taking Δσ at the footing base instead of mid-layer; forgetting the 2:1 spread.
- Reading the wrong column mark from the schedule or the wrong boring for the footing location.
- Unit slips: psf/ksf, kPa/MPa, in/ft in thickness; log10 vs ln.
- Omitting punching shear or minimum reinforcement; stopping after bearing.
- Changing footing marks or re-drawing plans that were not requested.
- Register rows missing the geotech page or the ACI clause.

## Verifier checklist
- [ ] Soil parameters cited to a boring log/report page; groundwater depth stated.
- [ ] Design basis (ASD or LRFD) stated and used consistently.
- [ ] q_ult recomputed within 10% from the stated φ', c', γ, B, D_f.
- [ ] q_actual ≤ q_allow for the governing service combination; e ≤ B/6 or B' used.
- [ ] Settlement layers listed with σ'_0, Δσ, σ'_p, C_c/C_r; total and differential compared to the stated limit.
- [ ] Concrete checks present: one-way, two-way, flexure, min steel, bearing, development.
- [ ] Elevations and datum consistent between geotech and structural sheets.
- [ ] Deliverables match the instruction's names and formats; nothing else modified.

## Toolkit
- `geotech`: bearing capacity (Terzaghi/Meyerhof with factors), consolidation and immediate settlement, aggregate pier stiffness-ratio method, stress distribution.
- `structural`: ACI footing shear/flexure/bearing checks, load combinations.
- `units`: ksf/kPa, in/mm, kip/kN, and the `Q` wrapper.
- `docs_io`: pull boring log tables and column schedules from PDFs; write the xlsx calc with formulas.
- `register`: constraint register with report page and clause citations.
- `selfcheck`: verify the deliverable opens.
