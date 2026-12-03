# HVAC system selection and life-cycle cost

## When to use
Comparing HVAC alternatives (chiller plant vs DX, VAV vs DOAS, heat pump vs boiler), computing annual energy from load profiles, and producing a 20–30 year life-cycle cost with NPV, escalation, maintenance, and replacement. Also use when a task asks for equipment sizing from loads or an energy-code compliance check. Use `piping-flush-mop` for hydronic commissioning and `memo-writing` for the narrative.

## Workflow
1. Open the owner's project requirements / design criteria first. Extract: indoor conditions, outdoor design (ASHRAE 0.4%/1% cooling, 99.6% heating), occupancy, schedules, utility rates ($/kWh, demand $/kW, $/therm), discount rate, study period, escalation rates, and any mandated alternatives.
2. Open the load calculation or the equipment schedules. Extract peak cooling (tons/kW), heating (MBH/kW), airflow (cfm/L·s), and the hourly or binned load profile if provided. If only peaks are given, build a profile with bin or degree-day methods and state the method.
3. For each alternative: size primary equipment (chiller tons, boiler MBH, AHU cfm, pump gpm from Q = 500·gpm·ΔT in IP or ṁ·c_p·ΔT in SI, cooling tower range/approach), with the spec's safety factors.
4. Annual energy: integrate part-load efficiency (chiller kW/ton curve or IPLV, boiler η, fan laws for VAV, pump affinity, economizer hours) over the profile. Compute kWh, peak kW, therms per alternative; apply rates to get annual utility cost.
5. Costs: first cost (from provided unit costs or RSMeans-type data in the task), annual maintenance, replacement at service life (ASHRAE Handbook—HVAC Applications Ch. 38 service-life table), residual value at end of study, and energy escalation. Build the cash-flow table year by year.
6. NPV = Σ C_t /(1+d)^t; also report annualized cost, simple payback vs the baseline, and savings-to-investment ratio. Run sensitivity on discount rate (±2%) and energy escalation (±1%).
7. Code compliance: check minimum efficiencies (ASHRAE 90.1 Tables 6.8.1-x), economizer requirements (§6.5.1), fan power limits (§6.5.3.1), and controls; note where an alternative fails prescriptive requirements.
8. Produce the LCC workbook with live formulas (not pasted values), the comparison table, the register, and the memo with recommendation and caveats.

## Codes and clauses
- ASHRAE 90.1-2022: §6.4.1 (minimum efficiencies, Tables 6.8.1-1 to -17), §6.5.1 (economizers), §6.5.3.1 (fan power), §6.5.4 (pumps), §6.5.5 (heat rejection), §6.5.6 (energy recovery); IECC 2021 C403 equivalents.
- ASHRAE 55 (thermal comfort), ASHRAE 62.1-2022 (ventilation rates, §6), ASHRAE 189.1 where required.
- ASHRAE Handbook—Fundamentals (loads, psychrometrics), HVAC Applications Ch. 38 (owning and operating costs, service life), ASHRAE 90.1 App. G when modeling is required.
- NIST Handbook 135 (life-cycle costing for federal projects; FEMP discount rates and escalation via NISTIR 85-3273); OMB Circular A-94 for discount rates on federal work.
- AHRI 550/590 (chiller ratings, IPLV), AHRI 210/240, 340/360 (unitary).
- Owner criteria for discount rate, study period, and rates override NIST defaults; state them.

## Quantities to compute
- Peak cooling (tons/kW_th): 300–500 ft²/ton offices; heating (MBH/kW).
- Chilled water gpm = tons·24/ΔT (ΔT 10–16°F); condenser gpm ≈ 3 gpm/ton at 10°F.
- Annual kWh, peak kW, therms per alternative; EUI (kBtu/ft²·yr) 30–120 typical.
- Equipment efficiency: chiller 0.3–0.7 kW/ton full load, IPLV 0.3–0.5; boiler η 0.8–0.97; EER/SEER/COP for unitary.
- First cost ($), annual O&M ($/yr), replacement ($ at year n), residual ($).
- NPV ($), annualized cost ($/yr), payback (yr), SIR (dimensionless, > 1 favorable).
- Discount rate 3–7% real; escalation 0–3%/yr.

## Common agent errors
- Using full-load efficiency for all hours (ignores part-load) or applying IPLV as if it were a load-weighted efficiency for the project's profile.
- Mixing nominal and real discount rates with nominal/real escalation.
- Forgetting replacements at service life or the residual value; wrong study period.
- Unit slips: tons vs kW (3.517), MBH vs kW (0.293), therms vs kWh (29.3), cfm vs L/s (0.472), gpm vs L/s.
- Pasting values into the xlsx instead of formulas; circular references.
- Reading the wrong column from an equipment schedule (sensible vs total capacity).
- Stopping after annual energy without the LCC table, or after NPV without sensitivity.
- Changing design conditions or loads the task provided.
- Register rows lacking the 90.1 table number or the owner criterion.

## Verifier checklist
- [ ] Design conditions, loads, rates, discount rate, study period cited to source pages.
- [ ] Equipment sizes derivable from loads with stated ΔT and safety factors.
- [ ] Annual energy method stated; recompute one alternative's kWh within 10%.
- [ ] Cash-flow table has first cost, O&M, energy with escalation, replacements, residual; NPV formula live in xlsx.
- [ ] NPV recomputed from the cash flows at the stated discount rate within 1%.
- [ ] Code minimum efficiencies compared per 90.1 table with equipment class.
- [ ] Units consistent across the workbook; recommendation consistent with the numbers.
- [ ] Deliverables as named; xlsx opens with no #REF!.

## Toolkit
- `mechanical`: psychrometrics, water flow from load, pump head, cooling tower range/approach, fan laws, duct/pipe sizing, energy from load profiles with part-load curves.
- `lcc`: NPV, annuity, escalation, 25-year LCC table generator writing xlsx with live formulas.
- `units`: ton/kW, MBH/kW, cfm/L·s, gpm/L·s, therm/kWh.
- `docs_io`: extract schedules and rate tables; write workbook; docx memo.
- `register`, `selfcheck` (xlsx formula check).
