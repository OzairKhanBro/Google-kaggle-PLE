# Shoring and groundwater control

## When to use
Temporary excavation support (soldier pile and lagging, sheet pile, soil nail, braced or tied-back walls), dewatering design or review, base heave/piping checks, and adjacent-structure impact assessment. Use `footing-design-and-settlement` for the permanent foundation and `earthwork-acceptance` for backfill.

## Workflow
1. Open the geotechnical report and boring logs first. Extract stratigraphy, γ, φ', c'/S_u, permeability k, groundwater level and seasonal range, and any report recommendations on earth pressure diagrams (apparent pressure for braced cuts), surcharge, and dewatering.
2. Open the excavation plan and sections (civil/structural). Extract excavation depth H, subgrade elevation, wall layout, adjacent footings and utilities (distance and depth), surcharge loads (traffic, cranes, stockpiles), construction stages, and any stated deflection or settlement limits.
3. Choose the pressure model: Rankine/Coulomb active for cantilever and single-anchor walls; Terzaghi–Peck apparent pressure for multi-level braced cuts (sand: 0.65·K_a·γ·H; soft clay: 1.0·γ·H − 4·S_u mψ; stiff clay: 0.2–0.4·γ·H). Add hydrostatic pressure below the water table unless dewatered, and surcharge via Boussinesq or uniform K·q.
4. Cantilever walls: solve embedment D by moment equilibrium about the toe; multiply D by 1.2–1.3 (or apply FS 1.5 on passive). Anchored/braced: free-earth support, compute anchor/strut loads by tributary height or hinge method; check embedment D for toe kick-out with FS on passive.
5. Structural: soldier pile M_max → section modulus; lagging per empirical tables or beam on span s; sheet pile section; wales as continuous beams; struts for axial plus eccentricity and temperature.
6. Groundwater: flow net or simplified Darcy for inflow Q = k·i·A per unit length; drawdown and radius of influence for wells (Dupuit–Thiem). Check base heave in clay (N_b = γ·H/S_u, FS ≥ 1.5), piping/boiling in sand (i_exit vs i_crit = γ'/γ_w, FS ≥ 1.5–2), and uplift of a confined layer.
7. Adjacent structures: estimate ground settlement behind the wall (Peck/Clough–O'Rourke curves, ~0.5–1% H for average workmanship; dewatering-induced consolidation Δ = m_v·Δσ'·H). Compare with the stated limit.
8. Record stages, assumptions, and results in the ledger and register; produce the deliverable as named.

## Codes and clauses
- OSHA 29 CFR 1926 Subpart P (App. A soil types, App. B sloping, App. C–D timber/aluminum shoring, App. F for engineered designs); 1926.652(b)(4) designs by a registered PE.
- IBC 2021 §1803.5.7 (excavations and dewatering in geotech reports), §3304 (excavation and fill), §1807.2 (retaining walls).
- FHWA-IF-99-015 (ground anchors), FHWA GEC 4/7 (anchored walls, soil nail walls), NAVFAC DM-7.2 (pressures, flow nets), AASHTO LRFD §3.11 (earth pressures) if a DOT project.
- AISC 360-22 for piles/wales/struts; ASTM A572/A690 for sheet piles.
- Project specifications (Division 31 25 00 / 31 23 19) or the geotech report's apparent pressure diagram override generic diagrams; state which you used.

## Quantities to compute
- K_a, K_p (dimensionless): K_a ≈ 0.25–0.45, K_p ≈ 2–6 (reduced for wall friction/FS).
- Lateral pressure (psf/kPa) and resultant per foot of wall (kip/ft, kN/m).
- Embedment depth D (ft/m): 0.7–1.5 × H for cantilevers in sand.
- M_max (kip·ft/ft, kN·m/m); required S_x (in³/ft, cm³/m).
- Strut/anchor loads (kips, kN) and spacing; lagging thickness (in).
- Inflow Q (gpm or m³/day per well or per ft of wall); drawdown s (ft/m).
- Base heave FS and exit gradient FS (dimensionless, ≥ 1.5 typical).
- Predicted settlement behind wall (in/mm) vs limit (often 0.5–1 in).

## Common agent errors
- Using at-rest K_0 for a flexible wall, or Rankine for a braced cut that needs apparent pressure.
- Omitting water pressure below the GWL, or double-counting it with buoyant unit weight.
- Forgetting surcharge from adjacent footings or equipment, or applying it as uniform when it is strip/point.
- Not increasing embedment for cantilever walls or not applying FS on passive.
- Confusing per-foot (plane strain) and per-pile results; wrong pile spacing multiplier.
- Unit slips: pcf vs kN/m³, ft vs m in H², gpm vs cfs.
- Stopping at wall design without heave/piping/dewatering checks when groundwater is above subgrade.
- Altering the excavation geometry or stages given in the drawings.
- Register rows without the boring log page or the OSHA/FHWA clause.

## Verifier checklist
- [ ] Stratigraphy, γ, φ'/S_u, GWL cited to boring/report page.
- [ ] Pressure diagram type justified for wall type and stages.
- [ ] Water pressure and surcharge included and shown on the diagram.
- [ ] Embedment D recomputed within 10%; FS on passive stated.
- [ ] Member checks (pile, lagging, wale, strut/anchor) present with D/C.
- [ ] Heave, piping, uplift, and inflow computed where GWL is above subgrade.
- [ ] Adjacent settlement estimate compared to stated limit.
- [ ] OSHA/FHWA references appear with correct section numbers.
- [ ] Only requested deliverables produced; file names exact.

## Toolkit
- `geotech`: earth-pressure coefficients, apparent pressure diagrams, embedment solution, heave/piping checks, dewatering inflow and drawdown, consolidation settlement from drawdown.
- `structural`: beam moment/shear for piles and wales, AISC section selection.
- `units`: pcf/kN·m⁻³, psf/kPa, gpm/m³·day⁻¹.
- `docs_io`: extract boring logs and section callouts; xlsx calc output.
- `register` and `selfcheck` for the register and deliverable checks.
