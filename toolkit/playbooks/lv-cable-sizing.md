# Low-voltage cable and feeder sizing

## When to use
Sizing conductors, conduits, and overcurrent protection for feeders and branch circuits ≤ 1,000 V: ampacity with correction/adjustment, voltage drop, short-circuit withstand, equipment grounding conductor, conduit fill, and cost roll-up. Use `mv-conveyance` above 1 kV and `device-takeoff` for counts.

## Workflow
1. Open the one-line diagram and panel schedules first. Extract: system voltage and phases, each load's kVA/kW, power factor, continuous vs non-continuous, motor FLA (from NEC Table 430.248/250, not nameplate), demand factors applied, OCPD ratings, and feeder tags.
2. Open the electrical specifications (Division 26 05 19 conductors, 26 05 33 raceways) and general notes. Extract: conductor material (Cu/Al), insulation (THHN/THWN-2/XHHW-2), termination rating (75°C typical), ambient temperature, maximum voltage drop allowed (often 2% feeder / 3% branch, 5% total), conduit type, and any required spare capacity.
3. Compute load current: I = kVA·1000/(√3·V_LL) three-phase, kVA·1000/V single-phase. Apply 125% to continuous loads and the largest motor (NEC 215.2(A)(1), 430.24).
4. Select OCPD per 240.6 standard ratings, with 240.4(B) next-size-up only where allowed (≤ 800 A). Motors: 430.52 and Table 430.52 for the max branch protection.
5. Ampacity: start from Table 310.16 at the 90°C column for derating (if conductor is 90°C), apply Table 310.15(B)(1) ambient correction and 310.15(C)(1) adjustment for more than three current-carrying conductors (count neutrals per 310.15(E)), then confirm the result ≤ the 75°C column value for termination limits (110.14(C)). Parallel sets per 310.10(G) ≥ 1/0 AWG.
6. Voltage drop: V_d = √3·I·L·(R·cosφ + X·sinφ)/1000 (three-phase, L in ft one-way, R/X in Ω/1000 ft from Chapter 9 Table 9 for the conduit type) or 2·I·L·R/1000 single-phase. Compare % against the spec limit; upsize if needed and re-check conduit fill.
7. Short circuit: estimate available fault at the panel (transformer kVA, %Z, source MVA) and check conductor withstand I²t (ICEA P-32-382) and the OCPD interrupting rating (110.9); confirm series ratings only if listed.
8. EGC per Table 250.122, upsized proportionally when the ungrounded conductors are upsized for voltage drop (250.122(B)). Grounded conductor per 220.61.
9. Conduit fill per Chapter 9 Table 1 (40% for > 2 conductors) using Table 4 and Table 5 areas. Conduit size from the sum of conductor areas.
10. Tabulate per feeder: load, I, OCPD, conductor, EGC, conduit, V_d %, and cost if requested (length × unit cost from the provided price list). Ledger every table value with the NEC table and the drawing sheet.

## Codes and clauses
- NEC 2023: 110.14(C) (termination temperature), 210.19/210.20 (branch circuits), 215.2/215.3 (feeders), 220 (load calculations, 220.61 neutral), 240.4, 240.6 (OCPD), 250.122 (EGC), 310.10(G) (parallel), 310.12 (dwelling services), Table 310.16, Table 310.15(B)(1), 310.15(C)(1), 310.15(E), 430.22–430.24, 430.52, 450.3 (transformer OCPD), Chapter 9 Tables 1, 4, 5, 8, 9; Informational Note 210.19(A) and 215.2(A) (voltage drop recommendations).
- IEEE 141 (Red Book) and IEEE 3002.x for short-circuit estimation; ICEA P-32-382 conductor short-circuit withstand.
- Local amendments and the project spec may require 90°C/75°C handling, specific voltage-drop limits, or Cu only; the spec governs. Say when the NEC voltage drop is advisory and the spec makes it mandatory.

## Quantities to compute
- Load current I (A): check against kVA; a 480 V 3φ 100 kVA load ≈ 120 A.
- OCPD rating (A): standard sizes 15…6,000 per 240.6(A).
- Derated ampacity (A) ≥ I_load × 1.25 for continuous; derating factor products 0.4–1.0.
- Conductor size (AWG/kcmil) and number of parallel sets; EGC size.
- Voltage drop (%): branch ≤ 3, feeder ≤ 2, total ≤ 5 (or per spec); > 8% indicates an error.
- Conduit fill (%) ≤ 40%; conduit trade size.
- Available fault current (kA): 10–65 kA at 480 V switchgear; cable withstand I²t.
- Cost ($) = Σ length × unit price × quantity; sanity check $/ft against the price list.

## Common agent errors
- Reading ampacity from the 90°C column as final without the 75°C termination cap.
- Forgetting the 125% continuous factor, or applying it twice (to the load and the OCPD).
- Using nameplate FLA instead of Table 430.248/250 for motor conductors.
- Counting the neutral as current-carrying when it is not (or vice versa, 310.15(E)).
- Masked failure: Where a shortcut and a full method exist (e.g. recompression-only vs full consolidation settlement, VD without lug or termination limits, flexure without deflection), compute both; if the verdicts differ, the full method governs and a pass that relies on the shortcut is a gap. Here: size on VD and ampacity, then re-check at the lug/termination temperature limit (60/75°C column); a pass that ignores the termination limit is a gap.
- Voltage drop with round-trip length in the three-phase formula (double counting), or dc resistance instead of ac at the right pf.
- Not upsizing the EGC when the phase conductors are upsized for voltage drop.
- Conduit fill using 53% or 31% for > 2 conductors.
- Unit slips: AWG vs kcmil areas, Ω/km vs Ω/1000 ft, kW vs kVA.
- Misreading the panel schedule tag or reading a feeder length from the wrong sheet.
- Stopping after ampacity without voltage drop, short circuit, EGC, or conduit.
- Editing the one-line or renaming panels; adding feeders that were not requested.
- Register rows with no NEC table reference.

## Verifier checklist
- [ ] Voltage, phases, load kVA/pf, length, ambient, insulation, and termination rating cited to sheet/spec.
- [ ] I_load recomputed; continuous/motor factors applied once.
- [ ] Ampacity path shown: table value → correction → adjustment → termination cap; conductor meets I_OCPD or 240.4(B) applied legally.
- [ ] V_d recomputed with Table 9 R/X and one-way length; within spec limit.
- [ ] EGC per 250.122 with upsizing where applicable; conduit fill ≤ 40% with Table 4/5 areas.
- [ ] Short-circuit withstand and interrupting rating addressed.
- [ ] Every table value has a NEC clause and units; cost math reproducible.
- [ ] Only requested files produced; names exact.

## Toolkit
- `electrical`: NEC 310.16 ampacity lookup with ambient and adjustment factors, Chapter 9 Table 9 R/X, voltage drop (3φ/1φ, pf), EGC table, conduit fill, short-circuit by impedance, transformer sizing, conductor cost roll-up.
- `units`: AWG/kcmil to mm², ft/m, kW/kVA with pf.
- `docs_io`: parse panel schedules and price lists from PDF/xlsx; write the sizing table with formulas.
- `register`, `selfcheck` for the register and deliverable checks.
