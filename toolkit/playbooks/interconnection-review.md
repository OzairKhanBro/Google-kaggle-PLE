# Utility interconnection review (DER and service)

## When to use
Reviewing or preparing an interconnection package for a distributed energy resource (PV, BESS, generator) or a new/upgraded service: point of common coupling, protection, anti-islanding, export limits, 120% bus rule, utility application forms, and compliance with IEEE 1547 and the utility's tariff. Use `lv-cable-sizing` for the conductors and `device-takeoff` for counts.

## Workflow
1. Open the utility's interconnection requirements/tariff and the application form first. Extract: program (net metering, non-export, export-limited), size thresholds, required protective functions and settings (IEEE 1547-2018 Category A/B, abnormal performance Category I/II/III), disconnect requirements (visible, lockable, accessible), metering (production meter), and any study triggers (hosting capacity, fault contribution).
2. Open the project one-line and site plan. Extract: DER nameplate (kW ac, kVA, inverter count/model), interconnection point (supply side vs load side), service rating, main breaker, busbar rating, existing loads, transformer kVA, PCC location, and disconnect locations.
3. Open the inverter/equipment datasheets and certifications. Confirm UL 1741 SB (IEEE 1547-2018) listing, rated output, max output current, voltage/frequency ride-through settings, and the settings the utility requires to be configured.
4. Load-side connection check (NEC 705.12(B)): sum of 125% of inverter output current + busbar OCPD ≤ 120% of busbar rating; or the sum-of-breakers method; position the backfeed breaker at the opposite end from the main. Supply-side (705.11): conductor and OCPD sizing per service rules, disconnect count limits (230.71).
5. Conductor and OCPD sizing from the inverter: 125% of max continuous output current (705.28/690.8). Rapid shutdown (690.12) and arc-fault (690.11) where applicable.
6. Protection: verify the PCC relay or inverter functions required by the utility (27/59, 81O/U, 32 reverse power for non-export, 25 sync for generators), transfer trip if required, and clearing times vs IEEE 1547 Tables 11–13.
7. Fault contribution: estimate DER fault current (inverters ≈ 1.1–1.2× rated; rotating machines by X''d) and the change in available fault at the service; compare to equipment interrupting ratings (110.9).
8. Export limit: show the control scheme (power control system per 705.13 / 690.8(A)(1)(b)) and metering location if the program is non-export or limited.
9. Fill the application form fields from the extracted data; list missing documents (site plan, one-line, datasheets, certificates, insurance). Register each utility requirement with status and evidence; write the memo.

## Codes and clauses
- NEC 2023: Article 705 (705.11, 705.12(B)(3)(2) 120% rule, 705.13, 705.28, 705.30), Article 690 (690.8, 690.9, 690.11, 690.12, 690.13), Article 706 (ESS), 230.71, 110.9, 240.21.
- IEEE 1547-2018 (Clauses 4–7, Tables 1–13), IEEE 1547.1-2020 (test), UL 1741 SB, UL 9540/9540A (ESS), NFPA 855 (ESS siting).
- FERC SGIP / state PUC interconnection rules (e.g., Rule 21, SIR) and the specific utility's technical requirements; the utility document governs over generic IEEE defaults.
- IEEE 519-2022 (harmonics at PCC) where the utility invokes it.

## Quantities to compute
- DER ac output (kW, kVA); inverter max continuous current (A) and 125% (A).
- Busbar rating (A), main OCPD (A), backfeed breaker (A); 120% check: 1.25·I_inv + I_main ≤ 1.2·I_bus.
- Service load (A) per Article 220 if upgrading; transformer loading (% of kVA).
- DER fault contribution (A) and total available fault (kA) vs interrupting ratings.
- Export limit (kW) and the monitoring/control response time.
- Protective settings: voltage trip points (% of nominal), frequency (Hz), clearing times (s) vs 1547 tables.

## Common agent errors
- Applying the 120% rule to the main breaker rating instead of the busbar rating, or forgetting the 125% factor on inverter current.
- Placing the backfeed breaker at the wrong end of the bus or ignoring the sum-of-breakers alternative.
- Treating a supply-side tap as load-side (or vice versa) and using the wrong article.
- Quoting IEEE 1547-2003 settings when the utility requires 1547-2018 Category II/III.
- Leaving application fields blank that the sources answer; inventing values not in the documents.
- Unit slips: kW dc vs kW ac, kVA vs kW, A at 240 V vs 208 V.
- Misreading the service rating from a photo/one-line callout.
- Stopping at the electrical checks without the protection settings or the document list.
- Editing the one-line; changing inverter models.
- Register rows without the utility clause or NEC section.

## Verifier checklist
- [ ] Program type, size, PCC, and utility requirement clauses cited to the tariff/requirements document.
- [ ] DER nameplate and max current from the datasheet; 125% factor applied once.
- [ ] 705.12 busbar check recomputed; connection type (supply/load side) justified.
- [ ] Protective functions and settings listed against the utility table and IEEE 1547 category.
- [ ] Fault contribution and interrupting ratings addressed.
- [ ] Disconnect and metering requirements located on the plan.
- [ ] Application form fields filled from sources; missing items listed, not fabricated.
- [ ] Deliverables as named; register complete with evidence.

## Toolkit
- `electrical`: inverter current and 125% sizing, 120% busbar rule, service load summary, fault current by impedance with DER contribution, transformer loading.
- `docs_io`: extract tariff tables and datasheet values from PDF; fill xlsx/docx forms; docx memo.
- `register` for the requirements register; `selfcheck` for outputs.
- `units`: kW/kVA/A conversions at stated voltage.
