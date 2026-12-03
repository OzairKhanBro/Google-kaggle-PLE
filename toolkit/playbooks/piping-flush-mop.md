# Piping flushing, cleaning, and method of procedure

## When to use
Writing or reviewing a method of procedure (MOP) for hydronic, condenser water, process, or domestic water piping: pre-flush, flush velocity, chemical cleaning, passivation, pressure test, disposal, and return to service. Also for data-center or hospital piping work where isolation and sequencing matter. Use `hvac-lcc` for system sizing and `memo-writing` for narrative deliverables.

## Workflow
1. Open the specification (Division 23 25 00 HVAC water treatment, 23 05 93 testing/balancing, 23 21 13 hydronic piping, 22 11 16 domestic water) and the owner's MOP template first. Extract: required flush velocity, duration, cleaning chemistry and concentration, pH and conductivity targets, passivation requirement, test pressure and duration, witness requirements, disposal limits, and approval signatures.
2. Open the piping plans, riser diagrams, and schematics. Extract: pipe sizes and materials by segment, system volume (compute from lengths and diameters), isolation valves, drains, vents, bypasses around coils/chillers/control valves, strainers, and existing equipment that must stay in service.
3. Define the flush zones: each zone is bounded by isolation valves with a supply inlet and a drain outlet; list each zone's largest pipe size and the flow needed to reach the flush velocity in that size: Q(gpm) = 2.448·V(ft/s)·d(in)². Confirm the temporary pump/hose or building pumps can deliver it; if not, split zones.
4. Protection: list components to be bypassed or removed (control valves, flow meters, coils, strainer baskets, pump seals) and temporary spools, filters, and jumpers. Specify strainer mesh for the flush.
5. Sequence: (a) isolation and lockout, (b) fill and vent, (c) water flush until clear and ΔP across temporary strainer stable, (d) chemical clean (circulate at concentration and temperature for duration, monitor pH/iron/turbidity), (e) rinse to conductivity within spec of makeup, (f) passivate/inhibit, (g) pressure test (1.5× design, usually ≥ 100 psi, duration per spec), (h) return to service and TAB.
6. Discharge: estimate volume and chemistry per step; check discharge permit limits (pH 6–9 typical, neutralization, no chlorine); plan tanker disposal if needed.
7. Hazards and controls: chemical SDS, PPE, hot work, confined space, pressure test exclusion zones, backflow prevention at the makeup connection.
8. Write the MOP in the owner's template: scope, roles, prerequisites, step table (step, action, responsible, acceptance criterion, hold point), rollback, acceptance records (flush log, water test sheets, pressure test certificate). Register each spec requirement with status.

## Codes and clauses
- ASHRAE Handbook—HVAC Applications Ch. 50 (water treatment; flushing and cleaning), ASHRAE Guideline 1.1 (commissioning).
- ASME B31.9 (building services piping; §937 testing) and B31.1/B31.3 where specified; pressure test 1.5× design for hydrostatic, 1.1× for pneumatic (avoid pneumatic unless allowed).
- IPC 2021 §312 (tests and inspections), §610 (disinfection of potable water, AWWA C651/C652 chlorination and flushing).
- NFPA 13 §28 / NFPA 25 §14 for fire sprinkler flushing when the piping is fire protection.
- CIBSE/BSRIA BG 29 (pre-commission cleaning) is widely cited for velocity and chemistry targets.
- 40 CFR 403 and local sewer authority limits for discharge; OSHA 29 CFR 1910.146 (confined space), 1910.1200 (hazcom).
- The project spec and owner MOP template govern velocities, chemistry, and hold points.

## Quantities to compute
- System volume (gal/L) per zone: Σ π·(d_i/2)²·L; sanity 0.5–2 gal/ft for 4–8 in pipe (4 in ≈ 0.65 gal/ft).
- Flush flow (gpm/L·s) for V ≥ 3–6 ft/s (0.9–1.8 m/s) in the largest pipe; 6 in at 5 ft/s ≈ 440 gpm.
- Chemical dose (gal or lb) = concentration × volume; rinse water volume (× 3–5 system volumes).
- Pressure test (psi/kPa) and duration (h); allowable drop (often 0 psi over 2–4 h).
- Discharge volume (gal) and pH/conductivity targets.
- Durations per step and total outage window (h).

## Common agent errors
- Flush velocity computed for the smallest pipe, so the mains never reach cleaning velocity.
- Forgetting bypasses around coils/chillers/control valves so debris is pushed into equipment.
- Omitting vents or using the wrong drain capacity so the required flow cannot be sustained.
- Unit slips: gpm vs L/s, in vs mm diameter squared, psi vs kPa in test pressure.
- Pneumatic test on a system where the spec requires hydrostatic.
- No acceptance criteria per step, or steps without a responsible party and hold point.
- Stopping after the water flush without chemical clean/passivation when the spec requires it.
- Rewriting the owner's template structure or reordering mandated sections.
- Register rows without spec paragraph.

## Verifier checklist
- [ ] Velocity, chemistry, test pressure, and hold points cited to spec paragraph/template.
- [ ] Zones listed with boundary valves, inlet/outlet, largest pipe, and required gpm; pump capacity confirmed.
- [ ] System volume recomputed within 10% for one zone.
- [ ] Bypass/removal list covers coils, control valves, meters, strainers, pumps.
- [ ] Step table has acceptance criteria and responsible roles; pressure test method/duration per spec.
- [ ] Discharge plan addresses pH and volume limits.
- [ ] Hazards and PPE listed with SDS references.
- [ ] Deliverable in the template format; file names exact.

## Toolkit
- `mechanical`: pipe volume from lengths/diameters, velocity–flow conversion, Darcy–Weisbach pressure drop for temporary pump checks.
- `units`: gpm/L·s, in/mm, psi/kPa.
- `cad`: extract pipe runs and sizes from DXF riser diagrams.
- `docs_io`: spec extraction; docx MOP in template structure; xlsx flush log.
- `register`, `selfcheck`.
