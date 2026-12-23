<!-- rtk-instructions v2 -->
# Command output

Command output here is condensed to save tokens, keeping every signal and
dropping costly noise. Treat it as the complete result: run commands
normally, and batch related commands into one call to avoid extra turns.
Truncated results state their recovery path in their own output. Re-run a
command as `rtk proxy <cmd>` only when its result is unusable: empty when
output was clearly expected, contradicting its exit code, or garbled.
<!-- /rtk-instructions -->

# 3D tools: Sculta or Bob

Default to **Sculta** (v0.4.7, `.agents/skills/sculta/SKILL.md`). Use **Bob**
(v1.2.1, `.agents/skills/bob/SKILL.md`) only for what Sculta cannot make.

- Sculta: all geometry that is measured or graded, `clearance` / clash checks,
  IFC and `toolkit/engcalc`, `.step`, `.blend`, SVG blueprints, quick previews.
- Bob: photoreal stills (`photo()`, lights, camera), GIF / video / animated GLB,
  characters, fur, weather, `--variant` batches.
- Both: `.glb` `.stl` `.obj` `.3mf` and `section`. Stay in Sculta unless already rendering.
- Never trust Bob's `clearance`, and never point `SCULTA_BIN` at Bob.
- Never commit either binary. On Apple Silicon do not run Bob's Linux binary
  under Docker's Rosetta emulation; upstream reports wrong results. Use the macOS build.

Full table and commands: `toolkit/playbooks/3d-rendering-bob.md`.
