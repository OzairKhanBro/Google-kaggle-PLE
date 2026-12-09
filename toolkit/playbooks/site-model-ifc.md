# Site and civil model (IFC) authoring

## When to use
Building or reviewing a site/civil model in IFC: terrain, grading surfaces, roads, pads, utilities, retaining walls, and building footprints, from survey data, DXF, or grading plans. Also for georeferencing and coordinate-system setup. Use `mep-routing-ifc` for building MEP and `earthwork-acceptance` for cut/fill QC.

## Workflow
1. Open the instruction and the BIM/CAD requirements first. Extract: IFC schema (IFC4 or IFC4.3 for alignments/earthworks), units, coordinate reference system (EPSG code), project base point and survey point, rotation to true north, LOD, required classes (IfcSite, IfcGeographicElement, IfcRoad/IfcAlignment in 4.3, IfcWall for retaining walls, IfcSlab for pads, IfcPipeSegment for utilities), and deliverable naming.
2. Open the survey and grading plans (DXF, LandXML, PDF). Extract: existing contours/spot elevations, proposed contours, finished floor elevations, pad elevations, curb lines, drainage structures (rim/invert), utility routes with sizes and inverts, property lines, easements, and the datum (NAVD88/NGVD29) and projection.
3. Build surfaces: existing ground TIN from contours/points; proposed TIN from grading. Check surface sanity (no vertical faces, no elevation outliers, consistent datum). Compute cut/fill by surface difference if asked.
4. Model the site: IfcSite with RefLatitude/RefLongitude/RefElevation and the map conversion (IfcMapConversion + IfcProjectedCRS in IFC4 ADD2). Terrain as IfcGeographicElement (or IfcSite representation) with a triangulated face set; pads/roads as slabs or 4.3 pavement types; retaining walls as walls with correct top/bottom elevations; pipes as segments with invert elevations; structures as proxies with rim/invert attributes.
5. Place building footprints at the stated FFE; verify the relationship between FFE, pad, and finished grade (typically 6–8 in above grade at the building, slope away ≥ 5% for 10 ft per IBC 1804.4).
6. Check grading: slopes within allowed range (2% min for drainage on pavement, max 3:1 fill / 2:1 cut unless geotech allows), ADA routes ≤ 5% running / ≤ 2% cross, pond and swale capacity if asked.
7. Validate the IFC: parses, has site and ≥ 1 storey (if buildings present), units, georeferencing attributes, element counts per class; run bounding-box overlap between utilities and footings/other utilities for clearance (10 ft water–sewer horizontal, 18 in vertical typical by state code).
8. Export quantities (areas, volumes, lengths), the assumption ledger, and the register; produce the IFC and any schedule in the requested names.

## Codes and clauses
- ISO 16739-1:2018 (IFC4) and IFC4.3 ADD2 (ISO 16739-1:2024) for alignment/earthworks; buildingSMART georeferencing guidance (IfcMapConversion, Level of Georeferencing).
- IBC 2021 §1804.4 (site grading; 5% for 10 ft or alternatives), §1804 (excavation/fill), Appendix J (grading, slopes 2:1 cut/fill limits).
- ADA Standards 2010 §402–403 (accessible routes, 1:20 running, 1:48 cross), PROWAG where adopted.
- Ten States Standards / state plumbing or health code for water–sewer separation; AWWA C600/C651; ASTM D2321 (buried pipe installation).
- Local stormwater manual (detention/retention), FHWA/AASHTO Green Book for site road geometry.
- Survey datum and the project's CRS (from the survey control sheet) govern coordinates; never guess the EPSG.

## Quantities to compute
- Site area (ac/ha or ft²/m²); building footprint area.
- Cut/fill volumes (yd³/m³) from surface difference; net import/export.
- Slopes (%) across pads, parking, routes; max/min per zone.
- FFE vs finished grade at building (in/mm, ≥ 6 in typical).
- Utility lengths (ft/m) and inverts; slope per run (%) vs minimums (sewer 8 in at 0.4% min).
- Georeference: eastings/northings (m/ft), rotation (deg), scale factor.
- Element counts per class; TIN triangle count; file size (MB).

## Common agent errors
- Mixing datums or units (survey ft vs international ft vs m) so the model is offset or scaled.
- Omitting IfcMapConversion/CRS and placing the site at 0,0 with no georeference.
- Using contour elevations as text labels without reading them (or reading the label value as 10× off).
- Vertical faces or crossed triangles in the TIN; proposed and existing surfaces swapped in cut/fill.
- Placing utilities at ground elevation instead of invert; forgetting cover depth.
- Invalid IFC: missing units, no IfcSite, elements not aggregated to the site.
- Stopping after terrain without pads/roads/utilities when requested.
- Editing the survey file or grading plan source.
- Register rows missing the sheet/CRS source.

## Verifier checklist
- [ ] CRS/EPSG, datum, base point, rotation cited to the survey control sheet.
- [ ] IFC parses; IfcSite present with RefElevation and map conversion; units declared.
- [ ] Spot-check 5 surveyed points: model elevation equals source within tolerance.
- [ ] Cut/fill (if asked) recomputed within 10%; surfaces not swapped.
- [ ] Slopes within code/ADA limits or flagged.
- [ ] Utility inverts and separations consistent with plans and code.
- [ ] Element counts per class match the deliverable statement.
- [ ] File names/format exact; sources untouched.

## Toolkit
- `cad`: DXF contour/point/text extraction with coordinates; IFC4 authoring (site, storeys, slabs, walls, pipes, proxies) and read/summary; AABB clash checks; triangulation helpers where present.
- `sculta` (playbook `3d-modeling-sculta`): pad, structure and equipment solids (`extrude2d`, `revolve`), clearance and section queries, `cad_render.render_3d` previews; terrain TINs stay as IFC triangulated face sets.
- `geotech`: cut/fill by average end area or surface differencing helpers.
- `units`: survey ft/m, ac/ha, yd³/m³.
- `docs_io`: PDF grading plan text; xlsx quantity export; zip build.
- `selfcheck` (IFC parse), `register`.
