# Playbook index

One row per playbook; the planner filters rows by the briefing kind (deliverable type) and discipline hint, and loads a playbook when its `when to load` matches the task. Cells may list several values separated by commas. Each playbook has the same sections: When to use, Workflow, Codes and clauses, Quantities to compute, Common agent errors, Verifier checklist, Toolkit. Load `constraint-register` and `memo-writing` alongside any discipline playbook when a register or narrative is a deliverable.

Taxonomy. discipline: structural, civil, electrical, mechanical, general. deliverable type: calc-package, memo, register, spec, ifc, mesh, dxf-revision, xlsx, mop. input modality: pdf-drawings, pdf-specs, xlsx, dxf, ifc, png-sheets, mixed.

| name | discipline | deliverable type | input modality | when to load |
| --- | --- | --- | --- | --- |
| [lateral-load-path](lateral-load-path.md) | structural | calc-package, memo | pdf-drawings, pdf-specs | Wind/seismic base shear, story forces, diaphragm/collector/shear-wall demands, drift (ASCE 7, IBC, AISC/ACI/SDPWS). |
| [footing-design-and-settlement](footing-design-and-settlement.md) | structural | calc-package | pdf-specs, pdf-drawings | Spread/strip footing bearing, sizing, immediate and consolidation settlement, ACI footing checks. |
| [shoring-and-groundwater](shoring-and-groundwater.md) | civil | calc-package, memo | pdf-specs, pdf-drawings | Temporary excavation support, earth pressures, embedment, struts/anchors, dewatering, heave/piping, adjacent settlement. |
| [earthwork-acceptance](earthwork-acceptance.md) | civil | memo, register | pdf-specs, xlsx | Proctor and field density review, moisture/lift/frequency compliance, cut/fill quantities, acceptance memo. |
| [spillway-hydraulics](spillway-hydraulics.md) | civil | calc-package, xlsx | pdf-drawings, pdf-specs, xlsx | Weir/ogee rating, reservoir routing, freeboard, chute flow, hydraulic jump and stilling basin, open channels. |
| [lv-cable-sizing](lv-cable-sizing.md) | electrical | xlsx, calc-package | pdf-drawings, pdf-specs, xlsx | Feeder/branch ampacity with NEC derating, OCPD, voltage drop, EGC, conduit fill, short circuit, cost roll-up. |
| [mv-conveyance](mv-conveyance.md) | electrical | calc-package, memo | pdf-drawings, pdf-specs | MV cable ampacity in duct banks, insulation level, withstand, pulling tension, manholes, cover. |
| [interconnection-review](interconnection-review.md) | electrical | memo, register | pdf-drawings, pdf-specs | DER/service interconnection: 705.12 busbar rule, IEEE 1547 settings, fault contribution, utility application. |
| [device-takeoff](device-takeoff.md) | electrical | xlsx, register | pdf-drawings, dxf, png-sheets | Counting devices/fixtures from plans and CAD, quantity schedules with per-occurrence backup, lengths. |
| [division-26-specs](division-26-specs.md) | electrical | spec, memo | pdf-specs | Division 26 spec review/edit: references, coordination with drawings, placeholders, change log. |
| [hvac-lcc](hvac-lcc.md) | mechanical | xlsx, memo | xlsx, pdf-specs | HVAC alternative sizing, annual energy from load profiles, ASHRAE 90.1 checks, NPV life-cycle cost workbook. |
| [piping-flush-mop](piping-flush-mop.md) | mechanical | mop | pdf-drawings, pdf-specs | Piping flush/clean/passivate/pressure-test method of procedure with zones, flows, hold points, disposal. |
| [fire-cfd-review](fire-cfd-review.md) | mechanical | memo, register | pdf-specs, mixed | Fire CFD/smoke-control model review (mesh, design fire, tenability, ASET/RSET) and fire test report validation. |
| [mep-routing-ifc](mep-routing-ifc.md) | mechanical | ifc | ifc, dxf, pdf-drawings | Route ducts/pipes/trays around keep-outs, author IFC4 elements, clash check, quantities. |
| [site-model-ifc](site-model-ifc.md) | civil | ifc | pdf-drawings, dxf, ifc | Site/civil IFC: georeferencing, terrain, pads, grading slopes, utilities, cut/fill. |
| [3d-modeling-sculta](3d-modeling-sculta.md) | general | ifc, mesh | mixed | Any 3D solid: non-box equipment bodies, enclosures, fittings, 3D previews, mesh export, clearance and section queries via the Sculta kernel. |
| [3d-rendering-bob](3d-rendering-bob.md) | general | mesh | mixed | Photoreal path-traced stills, GIF or video animation, animated GLB of a 3D model with Bob. Not for geometry checks or clearances. |
| [drawing-revision-package](drawing-revision-package.md) | general | dxf-revision | dxf, pdf-drawings, png-sheets | Revised sheets with clouds/deltas/revision blocks, cross-sheet coordination, transmittal and change log. |
| [constraint-register](constraint-register.md) | general | register | mixed | Harvest every requirement into ID/Requirement/Source/Required/Provided/Status/Evidence rows and export. |
| [memo-writing](memo-writing.md) | general | memo | mixed | Structure, citation, and verification of engineering memos and the final summary message. |
