# Photoreal renders and animation with Bob

## When to use
Sculta is the default 3D tool. Use Bob only when the deliverable is a picture or motion that Sculta cannot make.

| Task | Tool |
| --- | --- |
| Geometry, dimensions, volumes, watertight check | Sculta |
| `clearance`, clash check, keep-outs | Sculta only |
| IFC bodies, `scene.sculta_check`, `cad_render.render_3d` | Sculta (the toolkit calls it) |
| `.step`, `.blend`, dimensioned SVG, `--critique`, `lint` | Sculta only |
| Quick preview for `view_image` | Sculta (milliseconds) |
| Photoreal still with lights, camera or `photo()` | Bob |
| GIF, Y4M or animated GLB; characters, fur, weather | Bob |
| Many sizes of one part in one call | Bob `--variant`, then check the chosen one in Sculta |

Mesh export (`.glb .stl .obj .3mf`) and `section` work in both; stay in Sculta unless you are already rendering in Bob.

**Never take a clearance from Bob.** It prints one distance with no status: two overlapping boxes give `0.0000`, the same as touching, and a box fully inside another gives a positive distance, which reads as clear.

## Workflow
1. Check the binary: `bob version` in bash. It ships for x86_64 Linux only. If it is missing, render with Sculta and say so.
2. Build and verify the geometry in Sculta first (`3d-modeling-sculta`): `WT=ok NM=0`, sizes and clearances.
3. Copy the script to `render.pipe` and append the Bob-only lines: `light(...)`, `camera(...)`, `render(...)` or `photo()`. Sculta rejects these functions, so keep them out of the geometry script.
4. Read `bob spec` (and `bob spec materials` or `bob spec anim`) before writing those lines.
5. Preview: `bob eval -q --preview --render pv.png render.pipe`, then `view_image`.
6. Final: `bob eval -q --size 1200x900 --render out.png render.pipe`. A path trace takes seconds to minutes on CPU, so raise size and `spp` only for a graded image and leave time in the deadline.
7. For animation, `render(frames=12, fps=12, size=(200,200), spp=4)` with `t` in seconds, then `--render clip.gif`.

```sh
bob eval -q --preview --render pv.png render.pipe
bob eval --out-dir out --ext 3mf --variant w=80 --variant w=120 part.pipe   # out/ must exist
```

## Codes and clauses
- No code or standard is satisfied by a render. Cite clauses from the discipline playbook and take every number from the Sculta report.
- Bob is MIT licensed. It runs as a separate process.

## Quantities to compute
- Image size, `spp` and frame count against what the deliverable asks for.
- Part count in the render against the Sculta report.

## Common agent errors
- Reading Bob's `clearance:` line as a clash result.
- Setting `SCULTA_BIN` to Bob. The report formats differ and the toolkit loses the clearance results.
- Treating exit code 0 as clean. Bob warns (`pieces=2`, parts almost touching) and still exits 0.
- Passing Sculta flags: `--critique`, `--draw` and `--view` are unknown to Bob.
- `--out` without `--scene`, which writes only the last part.
- Trusting Bob's face counts to match Sculta's. Compare `vol` and `bbox`.

## Verifier checklist
- [ ] Geometry passed Sculta strict before rendering.
- [ ] Every clearance or clash statement comes from Sculta or `cad_clash`.
- [ ] The final image was opened with `view_image` and shows all parts.
- [ ] No Bob warning is left unexplained.

## Toolkit
- bash only: `bob eval`, `bob render`, `bob inspect --json part.stl`, `bob spec [topic]`, `bob help`.
- There is no python wrapper. `toolkit.engcalc.sculta`, `scene` and `cad_render` always use Sculta.
