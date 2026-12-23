# 3D modeling with the Sculta kernel

## When to use
Any 3D solid step: equipment or part bodies that are not plain boxes, enclosures, fittings, 3D previews for `view_image`, mesh export (`.obj .glb .step .stl`), clearance and section queries, and dimensioned SVG blueprints. IFC stays the graded format: Sculta owns the geometry, ifcopenshell owns the semantics (classes, storeys, systems, psets). Use `mep-routing-ifc` or `site-model-ifc` for the IFC workflow; 2D plans and DXF stay on `cad_render.render_plan` and ezdxf. Sculta is the default 3D tool; `3d-rendering-bob` is only for photoreal renders and animation.

## Workflow
1. Check the binary: `sculta --version` in bash (task container, `<site>/bin/sculta`), or `sculta.find_binary()` in python/hpython. If it is missing, fall back to IFC boxes and say so in the ledger.
2. Write the whole part or assembly as one script. Start with `units("mm")` (numbers default to metres). Z is up. Primitives are centred on `(0,0,0)` unless placed with `at=(x,y,z)` or `z0=`. Prefix helpers and cutters with `_` so they stay out of exports.
3. Evaluate strict and read the report, not the picture: `sculta eval --strict --critique --scene --out scene.glb --render quad.png --draw bp.svg part.sculta`. Each part must show `WT=ok NM=0`; check `vol`, `bbox`, `size` and `g` (genus = through-holes) against the design numbers.
4. Ask geometric questions in the script: `clearance(a, b)` gives CLEAR with `min_dist`, CONTACT (touching) or INTERSECTING; `section(part, z)` gives loop count, area and perimeter at height z.
5. For a scene spec, run `scene.sculta_check(spec, out_dir)`. It compiles the spec with `to_sculta`, renders `quad.png`, exports `scene.glb` and adds a clearance query for every element or keep-out pair whose AABBs touch. Compare its INTERSECTING pairs with `compile_ifc(...).clashes`; the two must agree.
6. For equipment with a non-box body, give the spec element geometry `{"kind":"sculta","script":...,"part":"pump","at":[x,y,z]}`. `compile_ifc` evaluates it under `--strict`, writes an `IfcTriangulatedFaceSet` body and validates the IFC. `to_solution_py` embeds the resolved mesh, so the grader needs no Sculta.
7. Preview once with `cad_render.render_3d(spec_or_ifc, "iso.png", view="iso")` and look at it with `view_image`. Fix the script, not the picture.

Language card (also `sculta spec`): `name = expr | op | op`. Primitives: `box(sx,sy,sz)`, `cyl(r,h,axis=x|y|z,segs=)`, `cone(r0,r1,h)`, `sphere(r)`, `torus(R,r)`, `pipe(ro,ri,h)`, `extrude2d([(x,y)...], z0, z1, holes=)`, `revolve([(r,z)...])`, `loft(...)`, `tube([(x,y,z)...], r=)`, `text3d(...)`, `load("f.obj")`. Operations: `add(b, at=)`, `cut(b, at=[...])`, `intersect(b)`, `bevel(vertical|top_rim|all, w)`, `shell(t, open_top=true)`, `move`, `rot(rx,ry,rz)` (degrees, about the origin; Y then Z), `scale`, `mirror(x)`, `pattern_linear(n, step=)`, `on(base)`, `align_z0(z)`, `mat("name", color=(r,g,b))`, `del("name")`. Use macros as `def f(a, b=1) = expr`. Comprehensions take `range(...)` or a list: `[(500 + 1500*i, 0, 0) for i in range(4)]`, `[(x, 0, 0) for x in [0, 900]]`.

Recipes (all evaluated strict-clean, mm):
```sculta
units("mm")
# AHU: casing, base rail and two duct collars overlapping by 0.02
ahu = box(4000, 1600, 1800, z0=150)
  | add(box(3900, 1500, 150.02, z0=0))
  | add(box(800, 600, 300, at=(1200, 0, 0), z0=1949.98))
  | add(box(800, 600, 300, at=(-1200, 0, 0), z0=1949.98))
_service = box(4000, 1200, 1800, at=(0, -1400, 0), z0=0)
clearance(ahu, _service)
```
```sculta
units("mm")
# Pump skid: the skid and the pump are separate parts that touch (CONTACT)
skid = box(2000, 1000, 150, z0=0)
_ped = box(1000, 400, 110, at=(-200, 0, 0), z0=150)
_motor = cyl(180, 600, axis=x, at=(-350, 0, 380))
_casing = cyl(220, 300.02, axis=x, at=(100, 0, 380))
_suction = cyl(80, 150.02, axis=x, at=(325, 0, 380))
_discharge = cyl(60, 250, z0=520)
pump = _ped | add(_motor) | add(_casing) | add(_suction) | add(_discharge)
clearance(pump, skid)
```
```sculta
units("mm")
# Tray run with an elbow and hanger rods (one part, four shells)
_a = box(6000, 300, 100, at=(3000, 0, 3050))
_b = box(300, 4000.02, 100, at=(5850, 1999.99, 3050))
tray = _a | add(_b)
rods = cyl(8, 600, at=[(500 + 1500 * i, 0, 3400) for i in range(4)])
section(tray, 3050)
```
```sculta
units("mm")
# Transformer on a pad, radiator fins on both sides, working-space check
pad = box(3200, 2800, 200, z0=-50)
tank = box(1800, 1500, 1700, z0=150)
  | add(box(40, 300, 1200, z0=350), at=[(-700 + 200 * i, 899.98, 0) for i in range(8)])
  | add(box(40, 300, 1200, z0=350), at=[(-700 + 200 * i, -899.98, 0) for i in range(8)])
_working = box(1800, 1000, 2000, at=(0, -1550, 0), z0=150)
clearance(tank, _working)
```

## Codes and clauses
- buildingSMART IFC4 ADD2 TC1 (ISO 16739-1:2018) 8.8.3.43 IfcTriangulatedFaceSet (closed tessellated body, 1-based CoordIndex), IfcShapeRepresentation type `Tessellation`.
- Clearance envelopes come from the governing source: NEC 2023 110.26 (working space 3–4 ft depth, 30 in width, 6.5 ft height), manufacturer service clearances, the BIM execution plan clearance matrix. Model them as `_` helper boxes and query `clearance`.
- Sculta is GPL-3.0. It is called only as a separate process and never copied into deliverables. Deliverables are meshes or IFC files, not Sculta source.

## Quantities to compute
- Volume per part (mm³ or m³) and mass from density; bbox and size against the scheduled dimensions.
- Section area and perimeter at named heights (mm², mm).
- Minimum clearance per pair (mm) and the status (CLEAR, CONTACT or INTERSECTING); count of INTERSECTING pairs (target 0 against keep-outs).
- Genus (through-holes) and part count against the design intent.

## Common agent errors
- Forgetting `units("mm")`, so an mm design is modeled 1000 times too large in metres. `.glb` exports in metres, while `.obj` and `.stl` keep model units.
- Kissing joins: two solids `add`ed along a shared edge, point or tangent line. Since v0.4.7 `--strict` accepts them as `WT=ok`, but they stay unconnected. `--critique` reports `FLOATING_SHELL`; treat it as a failure unless the part is meant to be several pieces. Overlap by 0.02.
- Coplanar cutters: through-cuts must be longer than the solid on both sides.
- `add`-merging separate scene parts to preview them together. Use `--scene` instead.
- Passing `union=true` to `load()`, which it rejects. Touching multi-part `.obj` files fail strict: load parts separately or use `--no-strict` for previews only.
- Only one `--out` per call takes effect. `sculta.run(out=[...])` runs extra calls for you.
- Delivering a mesh that failed `--strict`, or reading the render instead of `WT`/`NM`/`vol`.

## Verifier checklist
- [ ] Every delivered part reports `WT=ok NM=0`. Volumes and sizes match the scheduled dimensions within 1%.
- [ ] Units are stated and consistent (script `units()`, IFC project unit, export unit).
- [ ] `sculta_check` INTERSECTING pairs agree with the `cad_clash` clashes. There are no keep-out intrusions unless the deliverable reports them.
- [ ] IFC with Sculta bodies validates with 0 issues, and each body is an `IfcTriangulatedFaceSet` on the right class, storey and system.
- [ ] The preview PNG was inspected with `view_image` after the last change.

## Toolkit
- `sculta`: `run(script, out=, render=, view=, draw=, unit=)` returns a `ScultaReport` (parts, queries, clearances, errors, warnings). Also `lint(script)` (contact graph), `spec_text()`, `read_obj` / `write_obj`, and `find_binary()`.
- `scene`: `to_sculta(spec)`, `sculta_check(spec, out_dir)`, `kind: sculta` bodies in `compile_ifc` and `to_solution_py`.
- `cad_render.render_3d(spec_or_ifc, png, view=)` gives quad or iso previews and falls back to a plan view.
- bash: `sculta eval --strict --critique --scene ...`, `sculta lint --json`, `sculta spec --topic curves`.
