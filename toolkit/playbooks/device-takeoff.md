# Electrical device takeoff and quantity schedule

## When to use
Counting devices, fixtures, panels, and equipment from drawings (receptacles, switches, luminaires, fire alarm devices, data outlets, disconnects), building a bill of quantities with circuit lengths, and reconciling counts against schedules or specs. Pair with `lv-cable-sizing` for feeder sizing and `division-26-specs` for product requirements.

## Workflow
1. Open the symbol legend and drawing index first (E-001/E-002). Extract every symbol with its description, mounting height, and any suffix modifiers (GFCI, WP, IG, EM). Note the sheet list to confirm which plans exist (power, lighting, systems, site).
2. Open the fixture/equipment schedules (luminaire schedule, panel schedule, mechanical equipment connection schedule). Extract types, voltages, wattages, mounting, and counts if the schedule lists them.
3. For each plan sheet, work gridline-by-gridline or room-by-room. For each symbol occurrence record: sheet, room/area, symbol, type tag, circuit number, mounting, and a coordinate or grid reference. Do not count from a thumbnail; render the plan region at a resolution where symbols and tags are legible. When using CAD, count by block name per layer and then verify against the rendered sheet for blocks that are nested, mirrored, or on frozen layers.
4. Handle ambiguity explicitly: duplicate symbols on demolition vs new sheets (count only new/retained per the legend line types), symbols in keyed notes ("provide 4 receptacles at ..."), typical details ("TYP" with a multiplier), and devices shown on enlarged plans that also appear on the overall plan (count once).
5. Aggregate counts by type, by sheet, and by room; cross-check totals against schedules and against the panel schedule circuit counts. Flag discrepancies instead of silently resolving them.
6. If lengths are required: measure circuit homeruns from device to panel along the plan route (orthogonal routing, plus vertical drops per mounting height and ceiling height), add spec-defined allowances (e.g., 10% waste, 10 ft per termination).
7. Produce the quantity schedule in the requested format with one row per type and the backup list (one row per occurrence) so a reviewer can trace every count. Ledger assumptions (scale, multipliers, exclusions).

## Codes and clauses
- NEC 2023: 210.52 (dwelling receptacle spacing, used to sanity-check counts), 210.8 (GFCI locations), 210.70 (lighting outlets), 406.9 (WP), 517 (health care device requirements), 700/701/702 (emergency/standby fixtures).
- NFPA 72 (fire alarm device spacing: Chapter 17 initiating, 18 notification) and NFPA 101 for egress lighting, used to check whether counts are plausible.
- ANSI/TIA-568/569 for telecom outlet counts; IES/ASHRAE 90.1 §9 for lighting power density cross-checks.
- CSI MasterFormat Division 26 and 27/28 sections define what is in each schedule; the project's own legend and spec override generic symbol meanings.

## Quantities to compute
- Count per symbol/type, per sheet, per room (integers); grand totals.
- Lighting fixtures: W per fixture × count → connected load (kW); LPD (W/ft²) 0.5–1.2 typical, flag > 2.
- Receptacles: VA (180 VA each per 220.14(I)) → panel load cross-check.
- Circuit and homerun lengths (ft/m): plan length + drops; typical 30–150 ft per branch.
- Conduit/wire quantities (ft) = Σ lengths × conductors × waste factor.
- Discrepancy list: schedule count vs plan count per type.

## Common agent errors
- Counting from low-resolution renders and missing small devices or confusing similar symbols (duplex vs quad, switch vs occupancy sensor).
- Double counting devices that appear on overall and enlarged plans or on both demolition and new-work sheets.
- Missing "TYP" multipliers and keyed-note quantities; missing devices listed only in schedules (e.g., exterior).
- Rounding package or carton counts to nearest: always `ceil(quantity / pack_size)`, never round.
- Counting CAD blocks on frozen/off layers or xref'd background blocks.
- Misreading type tags (A1 vs A7), circuit numbers, or room names.
- Unit slips: ft vs m lengths, W vs VA, scale misread (1/8" vs 1/4").
- Stopping after one sheet or after the schedule without walking every plan.
- Editing the drawings, renaming types, or "fixing" the schedule.
- Omitting the per-occurrence backup so counts cannot be verified.

## Verifier checklist
- [ ] Legend symbols listed with sheet reference; sheet list enumerated.
- [ ] Every plan sheet in the index appears in the per-sheet totals (or an explicit "none" entry).
- [ ] Spot-check 10 random occurrences from the backup against the rendered plan at legible resolution: location, type, circuit match.
- [ ] Totals equal the sum of the backup rows per type.
- [ ] Enlarged-plan and demolition double counting addressed in the assumptions.
- [ ] Schedule vs plan discrepancies listed, not silently changed.
- [ ] Lengths (if asked) show route method, drops, and waste factor.
- [ ] Deliverable format and names match; no source files altered.

## Toolkit
- `cad`: DXF entity/block/text extraction by layer with coordinates; block counts; gridline references.
- `docs_io`: render plan regions at high DPI for visual counting; extract schedules and legends; write xlsx with per-type and backup sheets.
- `electrical`: panel load summaries for cross-checks, conductor cost roll-ups.
- `units`: scale and ft/m conversions.
- `register`, `selfcheck` for assumptions register and deliverable checks.
