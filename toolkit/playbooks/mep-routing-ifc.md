# MEP routing and IFC authoring

## When to use
Producing or reviewing MEP (duct, pipe, cable tray, conduit, sprinkler) routing in a 3D model: generating IFC geometry, routing around keep-outs, checking clearances and clashes, and reporting quantities. Also for converting a 2D plan or a schedule into an IFC4 model. Use `site-model-ifc` for site/civil models and `device-takeoff` for counts.

## Workflow
1. Open the instruction and the model requirements first (BIM execution plan, LOD, IFC schema and MVD, naming, units, coordinate origin, required property sets). Extract required element classes (IfcDuctSegment, IfcPipeSegment, IfcCableCarrierSegment, IfcFireSuppressionTerminal, etc.), the storeys to model, and the deliverable format (IFC4 vs IFC2x3, .ifc vs .ifczip).
2. Open the architectural/structural source (IFC, DXF, or PDF plans). Extract: storey elevations, slab/beam soffits, wall locations, ceiling heights, shafts, and the keep-out zones (structural members, egress clearances, equipment service zones, other trades' corridors). Build an obstacle list with AABBs in model units.
3. Open the MEP schedules. Extract: duct sizes (W×H or diameter), pipe sizes, tray widths, flows, insulation thickness (adds to the clearance envelope), hanger/support requirements, slope for drainage/condensate (e.g., 1/8 in/ft), and required access clearances (NEC 110.26 for electrical, coil pull space).
4. Define routing rules: ordering of trades by flexibility (gravity drains first, then large ducts, then pressure pipes, then trays/conduit), minimum clearances, allowed bend angles, maximum run between supports, and ceiling plenum ceiling-to-soffit budget.
5. Route: on a voxel/grid of the plenum with obstacles marked, run an orthogonal path search (A* or equivalent) from source to each terminal with turn penalties; keep slope constraints for gravity lines; enforce clearance by inflating obstacles by half the element envelope plus clearance.
6. Author IFC: project, site, building, storeys with elevations; units; placement; each segment as an extruded profile (rectangular or circular) along its path with fittings at direction changes (or straight segments only if fittings are not required); assign to a system (IfcSystem/IfcDistributionSystem); add required property sets and classification references.
7. Validate: file parses in ifcopenshell; ≥ 1 storey; every element has placement and representation; schema matches; run an AABB/mesh clash check among new elements and against the obstacle list; report residual clashes with element GUIDs and coordinates.
8. Quantities: total length per system and size, fitting counts, volume/weight if asked; export a schedule. Ledger assumptions (plenum depth, clearance values, origin) and produce the register.

## Codes and clauses
- buildingSMART IFC4 ADD2 TC1 (ISO 16739-1:2018), IFC4 Reference View / Design Transfer View MVDs; IFC2x3 CV2.0 when required; IDS (Information Delivery Specification) if provided.
- NEC 2023 110.26 (working space 3–4 ft depth, 30 in width, 6.5 ft height), 300.4 (protection), 392 (cable tray fill and spacing), Chapter 9 (conduit fill).
- SMACNA HVAC Duct Construction Standards (duct gauges, supports), ASHRAE 90.1 §6.4.4.1 (duct insulation), IMC 2021 §603 (duct installation), §602 (plenum materials).
- IPC 2021 §704 (drainage slope: 1/4 in/ft ≤ 2.5 in; 1/8 in/ft for 3–6 in), §305 (protection), ASME B31.9 (hydronic supports, Table 921.3.1A spans).
- NFPA 13-2022 Ch. 9/10 (sprinkler spacing, obstructions), Ch. 17/18 (hangers), NFPA 70 for electrical separation.
- The BIM execution plan and project clearance matrix override code minimum clearances; cite them.

## Quantities to compute
- Plenum depth available (in/mm) vs stacked element heights plus clearances.
- Route length per system (ft/m); fitting counts (integers); bends per run (fewer is better).
- Clearances (in/mm): ≥ 1–2 in between trades typical, 110.26 zones unobstructed.
- Slope (in/ft or %) for gravity lines; drop over run (in/mm) vs available depth.
- Clash count (integer, target 0) with min separation distance (mm) per pair.
- Element counts per IFC class; storey count ≥ 1; schema string.
- File size (MB) and parse time (s).

## Common agent errors
- Wrong units in the IFC (mm vs m) or missing IfcUnitAssignment, so geometry is 1,000× off.
- Elements without storey containment or with placement at the origin.
- Routing through structural beams or inside the 110.26 working space.
- Ignoring insulation thickness in the clearance envelope; ignoring slope for drains.
- Using IFC2x3 entities in an IFC4 file (or vice versa); invalid schema header.
- Reporting "no clashes" without running the check against the obstacle set, or clash-checking AABBs only when precise geometry was asked.
- Misreading duct size notation (W×H in inches vs mm) or flow direction from the plan.
- Stopping after one system when several were requested.
- Modifying the source architectural IFC instead of adding a new file.
- Register rows without the BEP clause or code section for clearances.

## Verifier checklist
- [ ] Required classes, schema, units, origin cited to the BEP/instruction.
- [ ] IFC parses; schema header correct; units present; ≥ 1 storey; elements contained in storeys.
- [ ] Obstacle list derived from the source model with element counts; clearance values stated with source.
- [ ] Clash check executed; residual list with GUIDs; zero clashes against keep-outs.
- [ ] Gravity lines slope verified from endpoint elevations.
- [ ] Route lengths per system recomputed from segment coordinates within 5%.
- [ ] Property sets/classifications present where required.
- [ ] Deliverable names/format exact; source files untouched.

## Toolkit
- `cad`: IFC4 authoring (project/site/building/storey, ducts, pipes, trays, sprinklers), IFC read/summary, DXF extraction of walls and gridlines, AABB and mesh clash checks, orthogonal A* router on a voxel grid with keep-outs.
- `scene`: validation and IFC4 compilation from a JSON spec. Read `toolkit/schemas/scene.schema.json` from the installed toolkit. Use `compile_ifc` for IFC, `to_solution_py` for a standalone generator, and `cad_render.compile_dxf` for a storey plan.
- `cad_graph.ifc_graph` and `cad_render`: verify system and storey containment, render plans or IFC sections, and highlight routed elements.
- `sculta` (playbook `3d-modeling-sculta`): non-box equipment bodies as `{"kind":"sculta"}` geometry (written as IfcTriangulatedFaceSet), `scene.sculta_check` clearance cross-check of the clash result, `cad_render.render_3d` iso/quad previews.
- `units`: in/mm, ft/m, slope conversions.
- `docs_io`: schedule extraction; xlsx quantity export; zip build with validation.
- `selfcheck`: IFC parse and storey check; `register` for assumptions and clearances.
