# Medium-voltage conveyance (cable, duct bank, and switchgear path)

## When to use
Sizing and routing medium-voltage (1–35 kV) feeders: cable ampacity in duct banks or direct burial, duct bank thermal derating, cable pulling, splice/termination locations, manhole spacing, MV switchgear or pad-mounted transformer connections, and the civil interface. Use `lv-cable-sizing` for ≤ 1 kV and `interconnection-review` for utility-side requirements.

## Workflow
1. Open the MV one-line and site electrical plan first. Extract: nominal voltage class (e.g., 15 kV class for 12.47 kV), grounding method (solidly/resistance grounded, which sets 100%/133%/173% insulation level), transformer kVA and %Z, load currents, route length, number of circuits per duct bank, and manhole/handhole locations.
2. Open the specifications (Division 26 05 13 MV cables, 26 05 43 underground ducts, 33 71 19). Extract: conductor material, insulation (EPR/TRXLPE), insulation thickness/level, shield type, jacket, conduit type and size, concrete encasement requirement, minimum cover, spare ducts, pulling tension limits, and testing (VLF/partial discharge).
3. Open the geotechnical or thermal survey data for soil thermal resistivity ρ (°C·cm/W) and ambient earth temperature; if absent, state the assumed values (ρ = 90, 20°C) and flag them.
4. Compute load current and select cable: start with NEC Table 310.60(C)(77)/(C)(78)-type ampacity (underground ducts/direct burial) for the configuration, and derate for ρ, earth temperature, duct bank grouping, and load factor using the Neher–McGrath method (or the adjustment factors in 310.60(C)) when the real configuration differs from the table basis.
5. Verify continuous loading at 90°C conductor rating and terminations at 90°C where listed; check emergency/overload ratings only if the spec allows.
6. Short circuit: conductor withstand per ICEA P-32-382; shield withstand per ICEA P-45-482 for the ground fault current and clearing time; confirm relay or fuse clearing time from the one-line.
7. Voltage drop and regulation at the load end (usually small; report %).
8. Pulling: compute cable weight, bend radii (≥ 12× OD typical for shielded), sidewall pressure (≤ 500 lb/ft of radius typical), pulling tension T = w·L·μ on straight runs and T_out = T_in·e^(μθ) around bends; set manhole spacing so T ≤ max tension (0.008 lb/cmil for Cu with pulling eye) and sidewall pressure limits.
9. Duct bank: cross-section with spare ducts, cover ≥ Table 300.5(A)/300.50 minimums, spacing between ducts (≥ 7.5 in center-to-center typical for thermal), concrete and rebar if required, warning tape, and separation from other utilities.
10. Tabulate per circuit: cable, ampacity (derated), I_load, V_d, withstand, pulling tension per section, manhole IDs. Ledger with sheet and clause references; register; memo.

## Codes and clauses
- NEC 2023 Article 305 (general requirements over 1,000 V), 310.10(C), 310.60 (ampacities over 2,000 V; Tables 310.60(C)(67)–(86)), 300.50 (underground installations over 1,000 V, Table 300.50 cover), 250.184 (shield grounding), 110.31–110.34 (enclosures and clearances), 495 (switchgear over 1,000 V).
- IEEE 835 (ampacity tables), IEEE 575 (shield grounding), IEEE 400.2 (VLF testing), IEEE 1185 (pulling), ICEA S-94-649 (MV cables), ICEA P-32-382 / P-45-482 (withstand), AEIC CS8, NESC (C2) for utility-owned portions.
- Neher & McGrath 1957, "The Calculation of the Temperature Rise and Load Capability of Cable Systems" for custom duct bank derating.
- The project spec (insulation level, concrete encasement, spare ducts) and the serving utility's standards override NEC minimums; cite the spec paragraph.

## Quantities to compute
- Load current I (A) and derated ampacity (A); derating factor 0.6–1.0 for multi-circuit duct banks.
- Cable size (AWG/kcmil) and insulation level (100/133/173%).
- Soil ρ (°C·cm/W, 60–120 typical) and earth ambient (°C).
- Short-circuit withstand (kA for t s); shield withstand (A for t s).
- Voltage drop (%): typically < 1–2% on MV.
- Pulling tension (lb/kN) and sidewall pressure (lb/ft); bend radius (in/mm).
- Manhole spacing (ft/m): 300–600 ft typical; cover (in/mm) ≥ 30 in for 15 kV in duct (Table 300.50 column), per spec.
- Duct count including spares (often 25–50% spare).

## Common agent errors
- Using LV Table 310.16 for MV cable; using the wrong 310.60 table for the installation (duct vs direct burial vs air).
- Ignoring soil thermal resistivity, load factor, and mutual heating from adjacent circuits.
- Wrong insulation level for the grounding method (133% for resistance-grounded systems with > 1 min clearing).
- Pulling tension computed without bend multipliers, or with the wrong coefficient of friction.
- Cover depth from LV Table 300.5 instead of Table 300.50.
- Unit slips: kcmil vs mm², °C·cm/W vs K·m/W (×100), lb vs lbf·ft.
- Misreading manhole IDs or route length from the plan; omitting a segment.
- Stopping after ampacity without withstand, pulling, and duct bank checks.
- Editing the route or manhole positions when not asked.
- Register rows without 310.60 table or ICEA reference.

## Verifier checklist
- [ ] Voltage class, grounding method, load, route length, ρ, earth temperature cited to sheet/spec/report.
- [ ] Correct 310.60 table (installation type) and derating steps shown; ampacity ≥ I_load.
- [ ] Insulation level consistent with grounding/clearing.
- [ ] Conductor and shield withstand vs fault current and clearing time.
- [ ] Pulling tension and sidewall pressure per manhole section with bend angles listed.
- [ ] Cover and duct spacing per Table 300.50 and spec; spares included.
- [ ] Units consistent; all numbers trace to the ledger.
- [ ] Deliverables as named; nothing unrequested modified.

## Toolkit
- `electrical`: MV ampacity base tables and duct bank derating (Neher–McGrath simplified), short-circuit withstand, pulling tension by segment, voltage drop.
- `units`: kcmil/mm², thermal resistivity, lb/kN, ft/m.
- `cad`: read the site plan DXF for route lengths and manhole coordinates.
- `docs_io`: spec paragraph extraction; xlsx schedule with formulas.
- `register`, `selfcheck`.
