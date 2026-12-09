"""Declarative scene spec -> IFC4 compiler (validate, clash, requirement pset, standalone script).

The model writes a small JSON *scene spec* instead of raw ``ifcopenshell.api``
code; this module owns the mapping to :class:`IfcBuilder`, runs
``ifcopenshell.validate`` and the clash check, and tags every element with the
requirement ids it satisfies so the verifier can trace elements to ledger rows.

Spec (JSON schema in ``toolkit/schemas/scene.schema.json``)::

    {"project": str, "units": "mm"|"m",
     "storeys": [{"name": str, "elevation": float}],
     "elements": [{"id": str, "type": <ELEMENT_TYPES>, "storey": str, "geometry": {...},
                   "name"?: str, "system"?: str, "ifc_class"?: str,
                   "props"?: {pset_name: {prop: value}}, "satisfies"?: [requirement_id]}],
     "keepouts"?: [{"id"?: str, "storey"?: str, "box": [x0,y0,z0,x1,y1,z1], "reason": str}]}

Geometry by element type (all numbers in the project unit, world coordinates):

* ``wall``   path ``{"kind":"path","points":[[x,y],...],"w":thickness,"h":height,"z"?:base}``
* ``slab``   polygon ``{"kind":"polygon","points":[[x,y],...],"thickness":t,"z"?:top}``
* ``column`` box ``{"kind":"box","box":[x0,y0,z0,x1,y1,z1]}``
* ``beam``   path of ``[x,y,z]`` centreline points (or ``[x,y]`` + ``"z"``), ``w`` wide, ``h`` deep
* ``duct``/``tray``/``busway`` path of ``[x,y,z]`` centreline points with ``w`` x ``h``
* ``pipe``   path of ``[x,y,z]`` with ``diameter``
* ``equipment``/``proxy`` box; ``equipment`` defaults to ``IfcDistributionElement`` (system-assignable),
  ``ifc_class`` may name any concrete IfcDistributionElement subtype (e.g. ``IfcUnitaryEquipment``).
* ``equipment``/``proxy`` may instead take a Sculta body
  ``{"kind":"sculta","script":"<Sculta-Pipe>","part":name,"at"?:[x,y,z]}``: the compiler evaluates the
  script with the Sculta kernel (``--strict``; failures are spec errors), reads the part's ``.obj``
  export, scales it from the script unit to the project unit and writes it as an
  ``IfcTriangulatedFaceSet`` body placed at ``at`` (default origin, i.e. the script is in world
  coordinates). The resolved mesh is embedded in ``to_solution_py`` output, so the grader needs no Sculta.

Keep-outs become ``IfcBuildingElementProxy`` boxes tagged with ``Pset_STAMP_KeepOut`` so the clash
check reports anything entering them. Polylines produce one IFC segment per straight run, all with
``Tag`` = spec id; pairs within one spec id are never reported as clashes.

Sculta bridge (plan B3c): :func:`to_sculta` compiles a spec to a Sculta-Pipe script (one named part per
spec id, keep-outs as ``_keepout_*`` helpers) and :func:`sculta_check` evaluates it strict, renders
``quad.png``, exports ``scene.glb`` and runs ``clearance(a, b)`` for every element / keep-out pair whose
AABBs are within ``tol``: an independent cross-check of the ``cad_clash`` result.

Reference: buildingSMART IFC4 Add2 TC1 (spatial containment, IfcDistributionSystem via
IfcRelAssignsToGroup, property sets via IfcRelDefinesByProperties; IfcTriangulatedFaceSet, 8.8.3.43).
"""

from __future__ import annotations

import copy
import inspect
import json
import math
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.validate

from toolkit.engcalc import cad_ifc, sculta
from toolkit.engcalc.cad_clash import clash as _clash
from toolkit.engcalc.cad_ifc import IfcBuilder

ELEMENT_TYPES = ("wall", "slab", "column", "beam", "duct", "pipe", "tray", "busway", "equipment", "proxy")
_GEOMETRY_KIND = {
    "wall": "path", "slab": "polygon", "column": "box", "beam": "path", "duct": "path", "pipe": "path",
    "tray": "path", "busway": "path", "equipment": "box", "proxy": "box",
}
_SYSTEM_TYPES = ("duct", "pipe", "tray", "busway", "equipment")
_SCULTA_TYPES = ("equipment", "proxy")  # element types that may carry a {"kind": "sculta"} body
REQ_PSET = "Pset_STAMP_Requirements"
KEEPOUT_PSET = "Pset_STAMP_KeepOut"
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schemas" / "scene.schema.json"


class SceneSpecError(ValueError):
    """Raised by :func:`compile_ifc` when :func:`validate_spec` reports errors."""


# --- BEGIN STANDALONE CORE ---------------------------------------------------
# Everything between the markers is copied verbatim into the generated
# solution.py, so it may use only IfcBuilder, ifcopenshell.api, numpy (np) and the stdlib.

def _xyz_points(geom: dict) -> list[tuple[float, float, float]]:
    """Path points as (x, y, z); 2-D points take ``geom['z']``."""
    z = geom.get("z")
    out = []
    for p in geom["points"]:
        if len(p) == 2:
            out.append((float(p[0]), float(p[1]), float(z)))
        else:
            out.append((float(p[0]), float(p[1]), float(p[2])))
    return out


def _element_name(el: dict, i: int, n: int) -> str:
    base = el.get("name") or el["id"]
    return base if n == 1 else f"{base}-{i + 1}"


def _mesh_rep(b: IfcBuilder, mesh: dict) -> Any:
    """Body representation from a triangle mesh (raw project units, 0-based indices)."""
    f = b.file
    pts = f.create_entity("IfcCartesianPointList3D", CoordList=[tuple(float(c) for c in v) for v in mesh["verts"]])
    fs = f.create_entity("IfcTriangulatedFaceSet", Coordinates=pts, Closed=True,
                         CoordIndex=[tuple(int(i) + 1 for i in t) for t in mesh["faces"]])
    return f.create_entity("IfcShapeRepresentation", ContextOfItems=b.body, RepresentationIdentifier="Body",
                           RepresentationType="Tessellation", Items=[fs])


def _add_element(b: IfcBuilder, el: dict, storey: Any) -> list[Any]:
    """Create the IFC element(s) for one spec element; returns the created entities."""
    t, g = el["type"], el["geometry"]
    name = el.get("name") or el["id"]
    out: list[Any] = []
    if g.get("kind") == "sculta":
        if "mesh" not in g:
            raise ValueError(f"element {el['id']!r}: Sculta body not resolved (compile_ifc / to_solution_py resolve it)")
        m = np.eye(4)
        m[:3, 3] = np.array([float(v) for v in g.get("at") or (0, 0, 0)]) * b._k
        cls = "IfcBuildingElementProxy" if t == "proxy" else el.get("ifc_class", "IfcDistributionElement")
        out.append(b._place(cls, name, storey, _mesh_rep(b, g["mesh"]), m))
    elif t == "wall":
        pts = [(float(x), float(y)) for x, y, *_ in g["points"]]
        n = len(pts) - 1
        for i in range(n):
            out.append(b.wall(storey, pts[i], pts[i + 1], height=g["h"], thickness=g["w"], z=g.get("z"), name=_element_name(el, i, n)))
    elif t == "slab":
        out.append(b.slab(storey, [(float(x), float(y)) for x, y, *_ in g["points"]], g["thickness"], z=g.get("z"), name=name))
    elif t == "column":
        x0, y0, z0, x1, y1, z1 = (float(v) for v in g["box"])
        out.append(b.column(storey, ((x0 + x1) / 2, (y0 + y1) / 2), w=x1 - x0, d=y1 - y0, h=z1 - z0, z=z0, name=name))
    elif t == "beam":
        out = b._run_elements("IfcBeam", name, storey, _xyz_points(g), lambda: b._rect_profile(g["w"], g["h"], "beam"), predefined_type="BEAM")
    elif t == "duct":
        out = b.duct(storey, _xyz_points(g), g["w"], g["h"], name=name)
    elif t == "pipe":
        out = b.pipe(storey, _xyz_points(g), g["diameter"], name=name)
    elif t == "tray":
        out = b.tray(storey, _xyz_points(g), g["w"], g["h"], name=name)
    elif t == "busway":
        out = b._run_elements("IfcCableSegment", name, storey, _xyz_points(g), lambda: b._rect_profile(g["w"], g["h"], "busway"), predefined_type="BUSBARSEGMENT")
    elif t in ("equipment", "proxy"):
        box = tuple(float(v) for v in g["box"])
        if t == "proxy":
            out.append(b.proxy(storey, name, box))
        else:
            x0, y0, z0, x1, y1, z1 = box
            rep = b._extrude(b._rect_profile(x1 - x0, y1 - y0, "equipment"), z1 - z0)
            m = np.eye(4)
            m[:3, 3] = np.array([(x0 + x1) / 2, (y0 + y1) / 2, z0]) * b._k
            out.append(b._place(el.get("ifc_class", "IfcDistributionElement"), name, storey, rep, m))
    else:
        raise ValueError(f"unknown element type {t!r}")
    if len(out) == 1:
        out[0].Name = name
    for e in out:
        e.Tag = el["id"]
    return out


def build_model(spec: dict) -> tuple[IfcBuilder, dict[str, list[str]]]:
    """Build the IFC model for a validated spec.

    Returns ``(builder, guids)`` where ``guids`` maps spec element / keep-out ids
    to the GlobalIds created for them (polylines give one per straight run).
    """
    b = IfcBuilder(spec["project"], units=spec.get("units", "mm"))
    storeys = {s["name"]: b.storey(s["name"], float(s["elevation"])) for s in spec["storeys"]}
    guids: dict[str, list[str]] = {}
    systems: dict[str, list[Any]] = {}
    for el in spec["elements"]:
        ents = _add_element(b, el, storeys[el["storey"]])
        guids[el["id"]] = [e.GlobalId for e in ents]
        sat = "; ".join(str(r) for r in el.get("satisfies", []))
        for e in ents:
            b.property_set(e, "Pset_STAMP_Requirements", {"Satisfies": sat, "SceneId": el["id"], "SceneType": el["type"]})
            for pset_name, props in (el.get("props") or {}).items():
                b.property_set(e, pset_name, props)
        if el.get("system"):
            systems.setdefault(el["system"], []).extend(ents)
    first = spec["storeys"][0]["name"]
    for i, ko in enumerate(spec.get("keepouts") or []):
        kid = ko.get("id") or f"KEEPOUT-{i + 1}"
        box = tuple(float(v) for v in ko["box"])
        st = storeys[ko.get("storey") or _storey_for_z(spec["storeys"], box[2], first)]
        e = b.proxy(st, f"KEEPOUT:{kid}", box)
        e.Tag = kid
        b.property_set(e, "Pset_STAMP_KeepOut", {"Reason": ko.get("reason", ""), "SceneId": kid})
        b.property_set(e, "Pset_STAMP_Requirements", {"Satisfies": "", "SceneId": kid, "SceneType": "keepout"})
        guids[kid] = [e.GlobalId]
    for sname, members in systems.items():
        s = ifcopenshell.api.run("system.add_system", b.file, ifc_class="IfcDistributionSystem")
        ifcopenshell.api.run("system.edit_system", b.file, system=s, attributes={"Name": sname})
        ifcopenshell.api.run("system.assign_system", b.file, products=members, system=s)
    return b, guids


def _storey_for_z(storeys: list[dict], z: float, default: str) -> str:
    """Highest storey whose elevation is <= z (else the first storey)."""
    best, best_el = default, -math.inf
    for s in storeys:
        el = float(s["elevation"])
        if best_el < el <= z:
            best, best_el = s["name"], el
    return best

# --- END STANDALONE CORE -----------------------------------------------------


# -- validation ---------------------------------------------------------------
def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _check_points(pts: Any, dims: tuple[int, ...], min_n: int, where: str, errs: list[str]) -> None:
    if not isinstance(pts, list) or len(pts) < min_n:
        errs.append(f"{where}: 'points' must be a list of at least {min_n} points")
        return
    for p in pts:
        if not isinstance(p, list) or len(p) not in dims or not all(_is_num(v) for v in p):
            errs.append(f"{where}: point {p!r} must have {' or '.join(map(str, dims))} numeric coordinates")
            return


def _check_box(box: Any, where: str, errs: list[str]) -> None:
    if not isinstance(box, list) or len(box) != 6 or not all(_is_num(v) for v in box):
        errs.append(f"{where}: 'box' must be [xmin, ymin, zmin, xmax, ymax, zmax]")
        return
    if any(box[i] >= box[i + 3] for i in range(3)):
        errs.append(f"{where}: 'box' min must be < max on every axis, got {box}")


def _check_positive(g: dict, keys: tuple[str, ...], where: str, errs: list[str]) -> None:
    for k in keys:
        if k not in g or not _is_num(g[k]) or g[k] <= 0:
            errs.append(f"{where}: geometry needs positive number {k!r}")


def _check_sculta(g: dict, where: str, errs: list[str]) -> None:
    has_script = isinstance(g.get("script"), str) and g["script"].strip() and isinstance(g.get("part"), str) and g["part"]
    mesh = g.get("mesh")
    has_mesh = isinstance(mesh, dict) and isinstance(mesh.get("verts"), list) and isinstance(mesh.get("faces"), list)
    if not has_script and not has_mesh:
        errs.append(f"{where}: geometry kind 'sculta' needs 'script' (Sculta-Pipe text) and 'part' (the part to use)")
    at = g.get("at")
    if at is not None and (not isinstance(at, list) or len(at) != 3 or not all(_is_num(v) for v in at)):
        errs.append(f"{where}: sculta 'at' must be [x, y, z]")


def _check_geometry(el: dict, where: str, errs: list[str]) -> None:
    g, t = el.get("geometry"), el["type"]
    want = _GEOMETRY_KIND[t]
    if isinstance(g, dict) and g.get("kind") == "sculta" and t in _SCULTA_TYPES:
        _check_sculta(g, where, errs)
        return
    if not isinstance(g, dict) or g.get("kind") != want:
        errs.append(f"{where}: element type {t!r} needs geometry kind {want!r}, got {g.get('kind') if isinstance(g, dict) else g!r}")
        return
    if want == "box":
        _check_box(g.get("box"), where, errs)
    elif want == "polygon":
        _check_points(g.get("points"), (2,), 3, where, errs)
        _check_positive(g, ("thickness",), where, errs)
    elif t == "wall":
        _check_points(g.get("points"), (2, 3), 2, where, errs)
        _check_positive(g, ("w", "h"), where, errs)
    else:
        _check_points(g.get("points"), (2, 3), 2, where, errs)
        if isinstance(g.get("points"), list) and any(isinstance(p, list) and len(p) == 2 for p in g["points"]) and not _is_num(g.get("z")):
            errs.append(f"{where}: 2-D path points need a numeric 'z'")
        _check_positive(g, ("diameter",) if t == "pipe" else ("w", "h"), where, errs)


def _check_ifc_class(el: dict, where: str, errs: list[str]) -> None:
    cls = el.get("ifc_class")
    if cls is None:
        return
    try:
        decl = ifcopenshell.schema_by_name("IFC4").declaration_by_name(cls)
        ok = (not decl.is_abstract()) and any(d.name() == "IfcDistributionElement" for d in _supertypes(decl))
    except Exception:
        ok = False
    if not ok:
        errs.append(f"{where}: ifc_class {cls!r} is not a concrete IFC4 IfcDistributionElement subtype")


def _supertypes(decl: Any) -> list[Any]:
    out, d = [decl], decl
    while d.supertype() is not None:
        d = d.supertype()
        out.append(d)
    return out


def validate_spec(spec: Any) -> list[str]:
    """Return a list of human-readable problems (empty list = valid). Never raises."""
    errs: list[str] = []
    if not isinstance(spec, dict):
        return ["spec must be a JSON object"]
    if not isinstance(spec.get("project"), str) or not spec["project"].strip():
        errs.append("'project' must be a non-empty string")
    if spec.get("units") not in ("mm", "m"):
        errs.append(f"'units' must be 'mm' or 'm', got {spec.get('units')!r}")
    storeys = spec.get("storeys")
    names: set[str] = set()
    if not isinstance(storeys, list) or not storeys:
        errs.append("'storeys' must be a non-empty list")
    else:
        for i, s in enumerate(storeys):
            if not isinstance(s, dict) or not isinstance(s.get("name"), str) or not _is_num(s.get("elevation")):
                errs.append(f"storeys[{i}]: needs 'name' (str) and 'elevation' (number)")
                continue
            if s["name"] in names:
                errs.append(f"storeys[{i}]: duplicate storey name {s['name']!r}")
            names.add(s["name"])
    elements = spec.get("elements")
    ids: set[str] = set()
    if not isinstance(elements, list):
        errs.append("'elements' must be a list")
        elements = []
    for i, el in enumerate(elements):
        where = f"elements[{i}]"
        if not isinstance(el, dict) or not isinstance(el.get("id"), str) or not el["id"]:
            errs.append(f"{where}: needs a string 'id'")
            continue
        where = f"element {el['id']!r}"
        if el["id"] in ids:
            errs.append(f"{where}: duplicate element id")
        ids.add(el["id"])
        if el.get("type") not in ELEMENT_TYPES:
            errs.append(f"{where}: type {el.get('type')!r} must be one of {', '.join(ELEMENT_TYPES)}")
            continue
        if el.get("storey") not in names:
            errs.append(f"{where}: storey {el.get('storey')!r} is not one of the declared storeys {sorted(names)}")
        _check_geometry(el, where, errs)
        _check_ifc_class(el, where, errs)
        if "satisfies" in el and (not isinstance(el["satisfies"], list) or not all(isinstance(r, str) for r in el["satisfies"])):
            errs.append(f"{where}: 'satisfies' must be a list of requirement id strings")
        if "system" in el and not isinstance(el["system"], str):
            errs.append(f"{where}: 'system' must be a string")
        elif el.get("system") and el["type"] not in _SYSTEM_TYPES:
            errs.append(f"{where}: 'system' is only allowed on {', '.join(_SYSTEM_TYPES)} (IFC distribution elements)")
        props = el.get("props", {})
        if not isinstance(props, dict) or not all(isinstance(k, str) and isinstance(v, dict) for k, v in props.items()):
            errs.append(f"{where}: 'props' must map pset name -> {{property: value}}")
    keepouts = spec.get("keepouts", [])
    if not isinstance(keepouts, list):
        errs.append("'keepouts' must be a list")
        keepouts = []
    for i, ko in enumerate(keepouts):
        kid = ko.get("id") if isinstance(ko, dict) else None
        where = f"keepout {kid!r}" if kid else f"keepouts[{i}]"
        if not isinstance(ko, dict):
            errs.append(f"{where}: must be an object with 'box' and 'reason'")
            continue
        _check_box(ko.get("box"), where, errs)
        if kid in ids:
            errs.append(f"{where}: id collides with an element id")
        if ko.get("storey") is not None and ko["storey"] not in names:
            errs.append(f"{where}: storey {ko['storey']!r} is not declared")
    return errs


# -- compile ------------------------------------------------------------------
@dataclass
class CompileReport:
    """Result of :func:`compile_ifc`; ``ok`` means no validation issues and no clashes."""

    path: str
    element_count: int
    ifc_element_count: int
    guids: dict[str, list[str]]
    ifc_issues: list[str] = field(default_factory=list)
    clashes: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.ifc_issues and not self.clashes

    def summary(self) -> str:
        lines = [f"IFC written: {self.path} ({self.element_count} spec elements, {self.ifc_element_count} IFC elements)",
                 f"ifcopenshell.validate issues: {len(self.ifc_issues)}"]
        lines += [f"  - {m}" for m in self.ifc_issues[:20]]
        lines.append(f"clashes: {len(self.clashes)}")
        for c in self.clashes[:50]:
            lines.append(f"  - {c['kind']}: {c['a']} ({c['class_a']}) x {c['b']} ({c['class_b']}) overlap {c['overlap_mm']:.0f} mm")
        lines += [f"warning: {w}" for w in self.warnings]
        return "\n".join(lines)


def ifc_validate(path: str | Path) -> list[str]:
    """Run ``ifcopenshell.validate`` (express rules on) and return issue messages."""
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(str(path), logger, express_rules=True)
    return [str(s.get("message", s)) for s in logger.statements]


def compile_ifc(
    spec: dict, out_ifc: str | Path, *, validate: bool = True, clash: bool = True, tol_mm: float = 0.0,
    clash_pairs: list[tuple[str, str]] | None = None, min_overlap_mm: float = 0.01,
) -> CompileReport:
    """Compile ``spec`` to an IFC4 file; validate it; run the clash check.

    Raises :class:`SceneSpecError` listing every problem if the spec is invalid.
    Clashes are reported as ``{a, b, class_a, class_b, guid_a, guid_b, overlap_mm, kind}``
    with ``kind`` = ``"keepout"`` when one side is a keep-out, else ``"element"``;
    pairs inside one spec id (consecutive runs of a polyline) are skipped, as are
    merely touching elements (overlap below ``min_overlap_mm``, e.g. a beam
    bearing on a column) unless ``tol_mm`` asks for clearance clashes.
    """
    errs = validate_spec(spec)
    if errs:
        raise SceneSpecError("invalid scene spec:\n" + "\n".join(f"  - {e}" for e in errs))
    spec = resolve_sculta(spec)
    b, guids = build_model(spec)
    out_ifc = Path(out_ifc)
    b.save(out_ifc)
    report = CompileReport(str(out_ifc), len(spec["elements"]), len(b.file.by_type("IfcElement")), guids)
    if validate:
        report.ifc_issues = ifc_validate(out_ifc)
    if clash:
        keep_ids = {(ko.get("id") or f"KEEPOUT-{i + 1}") for i, ko in enumerate(spec.get("keepouts") or [])}
        tag = {g: sid for sid, gs in guids.items() for g in gs}
        cls = {e.GlobalId: e.is_a() for e in b.file.by_type("IfcElement")}
        for ga, gb, ov in _clash(b.file, pairs=clash_pairs, tol=tol_mm):
            a, bb = tag.get(ga, ga), tag.get(gb, gb)
            if a == bb:
                continue
            if a in keep_ids and bb in keep_ids:
                continue
            if tol_mm <= 0 and ov < min_overlap_mm:
                continue  # touching faces (floating-point sliver), not a clash
            kind = "keepout" if (a in keep_ids or bb in keep_ids) else "element"
            report.clashes.append({"a": a, "b": bb, "class_a": cls[ga], "class_b": cls[gb], "guid_a": ga, "guid_b": gb,
                                   "overlap_mm": float(ov), "kind": kind})
    return report


# -- standalone script --------------------------------------------------------
def _strip_future(src: str) -> str:
    return "\n".join(l for l in src.splitlines() if not l.startswith("from __future__ import"))


def to_solution_py(spec: dict, out_name: str = "model.ifc") -> str:
    """Return a self-contained ``solution.py`` that rebuilds the same IFC with only ifcopenshell + numpy.

    The script embeds the spec, the IfcBuilder source and the compiler core above
    (no ``toolkit`` imports) and writes ``sys.argv[1]`` (default ``out_name``).
    It exits with a clear message if ``ifcopenshell`` is missing.
    """
    errs = validate_spec(spec)
    if errs:
        raise SceneSpecError("invalid scene spec:\n" + "\n".join(f"  - {e}" for e in errs))
    spec = resolve_sculta(spec)
    me = inspect.getsource(sys.modules[__name__])
    core = me.split("# --- BEGIN STANDALONE CORE")[1].split("# --- END STANDALONE CORE")[0]
    core = core.split("\n", 1)[1]  # drop the remainder of the marker line
    builder_src = _strip_future(inspect.getsource(cad_ifc))
    spec_json = json.dumps(spec, indent=1)
    head = (
        '"""solution.py: rebuilds the IFC4 deliverable from the embedded scene spec.\n\n'
        "Usage: python solution.py [out.ifc]   (needs ifcopenshell >= 0.8 and numpy)\n"
        '"""\n'
        "from __future__ import annotations\n\n"
        "import json\nimport sys\n\n"
        "try:\n    import ifcopenshell  # noqa: F401\n    import ifcopenshell.api\nexcept ImportError:\n"
        "    sys.exit('solution.py needs the ifcopenshell package; install it or use the .ifc deliverable directly')\n\n"
    )
    tail = (
        f"\n\nSPEC = json.loads({spec_json!r})\n\n"
        "def main(out: str) -> None:\n"
        "    builder, guids = build_model(SPEC)\n"
        "    builder.save(out)\n"
        "    n = len(builder.file.by_type('IfcElement'))\n"
        "    print(f'wrote {out}: {n} IFC elements for {len(SPEC[\"elements\"])} spec elements')\n"
        "    try:\n"
        "        import ifcopenshell.validate\n"
        "        logger = ifcopenshell.validate.json_logger()\n"
        "        ifcopenshell.validate.validate(out, logger, express_rules=True)\n"
        "        print(f'ifcopenshell.validate issues: {len(logger.statements)}')\n"
        "    except Exception as exc:  # validation is a courtesy, never fatal\n"
        "        print(f'validate skipped: {exc}')\n\n\n"
        "if __name__ == '__main__':\n"
        f"    main(sys.argv[1] if len(sys.argv) > 1 else {out_name!r})\n"
    )
    return head + "# ---- IfcBuilder (inlined) ----\n" + builder_src + "\n\n# ---- scene compiler core (inlined) ----\n" + core + tail


# -- Sculta bridge (plan B3c) -------------------------------------------------------
_UNITS_CALL = re.compile(r"""^\s*units\(\s*["'](\w+)["']\s*\)\s*(#.*)?$""", re.M)
_RESERVED = frozenset("def for in range units del pi sqrt sin cos tan asin acos atan atan2 abs true false "
                      "box cyl cone sphere torus pipe gear extrude2d revolve loft thread tube load".split())
JOIN_OVERLAP_MM = 0.02  # overlap at the joints of one element's runs (SKILL.md: never kiss at a plane)


def _tmpdir(prefix: str) -> str:
    # realpath: on macOS /var -> /private/var, which wrapper binaries (docker shim) mount
    return os.path.realpath(tempfile.mkdtemp(prefix=prefix))


def sculta_mesh(geom: dict, units: str = "mm", *, timeout: float = 60) -> dict:
    """Evaluate one ``{"kind": "sculta"}`` body and return ``{"verts", "faces"}`` in ``units``.

    Raises :class:`SceneSpecError` when the script fails ``--strict`` or lacks the part,
    and :class:`sculta.ScultaUnavailable` when no binary is found.
    """
    if "script" not in geom and "mesh" in geom:
        return geom["mesh"]
    part = str(geom["part"])
    work = _tmpdir("sculta-body-")
    try:
        obj = Path(work) / "body.obj"
        rep = sculta.run(geom["script"], out=[obj], unit=units, strict=True, scene=True, timeout=timeout, cwd=work)
        if not rep.ok:
            raise SceneSpecError("sculta --strict failed: " + "; ".join(rep.errors or [rep.raw.strip()[:500]]))
        if part not in rep.parts:
            raise SceneSpecError(f"sculta part {part!r} not found; script parts: {sorted(rep.parts)} (prefix helpers with _)")
        objs = sculta.read_obj(obj)
        if part not in objs:
            raise SceneSpecError(f"sculta part {part!r} missing from the .obj export")
        k = sculta.UNIT_TO_M[rep.unit] / sculta.UNIT_TO_M[units]
        v, f = objs[part]
        return {"verts": [[round(c * k, 6) for c in p] for p in v], "faces": [list(t) for t in f]}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def resolve_sculta(spec: dict) -> dict:
    """Copy of ``spec`` with every Sculta body evaluated into ``geometry["mesh"]`` (unchanged if none)."""
    if not any(el.get("geometry", {}).get("kind") == "sculta" for el in spec.get("elements", [])):
        return spec
    out = copy.deepcopy(spec)
    errs = []
    for el in out["elements"]:
        g = el["geometry"]
        if g.get("kind") != "sculta":
            continue
        try:
            g["mesh"] = sculta_mesh(g, out.get("units", "mm"))
        except (SceneSpecError, sculta.ScultaUnavailable) as exc:
            errs.append(f"element {el['id']!r}: {exc}")
    if errs:
        raise SceneSpecError("invalid scene spec:\n" + "\n".join(f"  - {e}" for e in errs))
    return out


def sculta_names(spec: dict) -> dict[str, str]:
    """Spec element / keep-out id -> Sculta identifier (sanitised; keep-outs are ``_keepout_*`` helpers)."""
    names: dict[str, str] = {}
    used: set[str] = set()
    for el in spec.get("elements", []):
        n = re.sub(r"\W", "_", str(el["id"]))
        if not re.match(r"[A-Za-z]", n):
            n = "e_" + n
        if n in _RESERVED:
            n += "_"
        base, i = n, 2
        while n in used:
            n, i = f"{base}_{i}", i + 1
        used.add(n)
        names[el["id"]] = n
    for i, ko in enumerate(spec.get("keepouts") or []):
        kid = ko.get("id") or f"KEEPOUT-{i + 1}"
        n = "_keepout_" + re.sub(r"\W", "_", kid)
        base, j = n, 2
        while n in used:
            n, j = f"{base}_{j}", j + 1
        used.add(n)
        names[kid] = n
    return names


def _f(x: float) -> str:
    s = f"{float(x):.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _v(p: Any) -> str:
    return "(" + ", ".join(_f(c) for c in p) + ")"


def _run_solid(a: np.ndarray, b: np.ndarray, e0: float, e1: float, w: float, h: float, round_: bool) -> str | None:
    """One straight run a->b extended by e0/e1; rectangular w (horizontal) x h (vertical) or round (w = diameter).

    Matches ``IfcBuilder._run_elements``: for a vertical run the profile X (w) is world X.
    """
    d = b - a
    length = float(np.linalg.norm(d))
    if length < 1e-9:
        return None
    u = d / length
    a, b = a - u * e0, b + u * e1
    mid, L = (a + b) / 2.0, length + e0 + e1
    axis = next((k for k in range(3) if abs(abs(u[k]) - 1.0) < 1e-9), None)
    if round_:
        if axis is None:
            return f"tube([{_v(a)}, {_v(b)}], r={_f(w / 2)})"
        return f"cyl({_f(w / 2)}, {_f(L)}, axis={'xyz'[axis]}, at={_v(mid)})"
    if axis == 0:
        return f"box({_f(L)}, {_f(w)}, {_f(h)}, at={_v(mid)})"
    if axis == 1:
        return f"box({_f(w)}, {_f(L)}, {_f(h)}, at={_v(mid)})"
    if axis == 2:
        return f"box({_f(w)}, {_f(h)}, {_f(L)}, at={_v(mid)})"
    yaw = math.degrees(math.atan2(u[1], u[0]))
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, u[2]))))
    return f"box({_f(L)}, {_f(w)}, {_f(h)}) | rot(0, {_f(-pitch)}, {_f(yaw)}) | move{_v(mid)}"


def _runs(pts: list[tuple[float, float, float]], w: float, h: float, round_: bool, ov: float) -> list[str]:
    arr = [np.asarray(p, float) for p in pts]
    n = len(arr) - 1
    out = []
    for i in range(n):
        s = _run_solid(arr[i], arr[i + 1], ov if i > 0 else 0.0, ov if i < n - 1 else 0.0, w, h, round_)
        if s:
            out.append(s)
    return out


def _storey_elev(spec: dict, name: str) -> float:
    return next(float(s["elevation"]) for s in spec["storeys"] if s["name"] == name)


def _element_sculta(spec: dict, el: dict, name: str, ov: float) -> list[str]:
    t, g = el["type"], el["geometry"]
    kind = g.get("kind")
    if kind == "box":
        x0, y0, z0, x1, y1, z1 = (float(v) for v in g["box"])
        return [f"{name} = box({_f(x1 - x0)}, {_f(y1 - y0)}, {_f(z1 - z0)}, at={_v(((x0 + x1) / 2, (y0 + y1) / 2, 0))}, z0={_f(z0)})"]
    if kind == "polygon":
        top = float(g["z"]) if g.get("z") is not None else _storey_elev(spec, el["storey"])
        pts = ", ".join(_v((p[0], p[1])) for p in g["points"])
        return [f"{name} = extrude2d([{pts}], {_f(top - float(g['thickness']))}, {_f(top)})"]
    if kind == "sculta":
        src = g["script"]
        m = _UNITS_CALL.search(src)
        k = sculta.UNIT_TO_M[m.group(1)] / sculta.UNIT_TO_M[spec.get("units", "mm")] if m else 1.0
        body = _UNITS_CALL.sub("", src).strip("\n")
        part, at = str(g["part"]), g.get("at")
        lines = [f"# --- sculta body of {el['id']} ---", body]
        expr = part + (f" | scale({_f(k)}, {_f(k)}, {_f(k)})" if abs(k - 1.0) > 1e-12 else "") + (f" | move({', '.join(_f(c) for c in at)})" if at else "")
        if expr != name:
            lines.append(f"{name} = {expr}")
        if part != name:
            lines.append(f'del("{part}")')
        return lines
    if t == "wall":
        z0 = float(g["z"]) if g.get("z") is not None else _storey_elev(spec, el["storey"])
        zc = z0 + float(g["h"]) / 2.0
        pts = [(float(p[0]), float(p[1]), zc) for p in g["points"]]
        solids = _runs(pts, float(g["w"]), float(g["h"]), False, ov)
    elif t == "pipe":
        solids = _runs(_xyz_points(g), float(g["diameter"]), 0.0, True, ov)
    else:
        solids = _runs(_xyz_points(g), float(g["w"]), float(g["h"]), False, ov)
    if len(solids) == 1:
        return [f"{name} = {solids[0]}"]
    lines = [f"_{name}_{i + 1} = {s}" for i, s in enumerate(solids)]
    lines.append(f"{name} = _{name}_1" + "".join(f" | add(_{name}_{i + 1})" for i in range(1, len(solids))))
    return lines


def to_sculta(spec: dict) -> str:
    """Compile a scene spec to a Sculta-Pipe script (one named part per spec element).

    Boxes -> ``box(..., at=, z0=)``; slabs -> ``extrude2d``; each straight run of a path
    -> a box (rectangular section) or ``cyl`` (pipe; ``tube`` when not axis-aligned), the
    runs of one id joined with ``add`` and overlapped by :data:`JOIN_OVERLAP_MM` at the
    joints; Sculta bodies are embedded (their ``units()`` line dropped, rescaled if needed);
    keep-outs -> ``_keepout_*`` helpers (queryable, excluded from exports).
    Raises :class:`SceneSpecError` when the spec is invalid.
    """
    errs = validate_spec(spec)
    if errs:
        raise SceneSpecError("invalid scene spec:\n" + "\n".join(f"  - {e}" for e in errs))
    units = spec.get("units", "mm")
    ov = JOIN_OVERLAP_MM * 0.001 / sculta.UNIT_TO_M[units]
    names = sculta_names(spec)
    lines = [f"# scene {spec['project']!r} compiled by toolkit.engcalc.scene.to_sculta", f'units("{units}")']
    for el in spec["elements"]:
        lines += _element_sculta(spec, el, names[el["id"]], ov)
    for i, ko in enumerate(spec.get("keepouts") or []):
        kid = ko.get("id") or f"KEEPOUT-{i + 1}"
        x0, y0, z0, x1, y1, z1 = (float(v) for v in ko["box"])
        lines.append(f"{names[kid]} = box({_f(x1 - x0)}, {_f(y1 - y0)}, {_f(z1 - z0)}, at={_v(((x0 + x1) / 2, (y0 + y1) / 2, 0))}, z0={_f(z0)})")
    return "\n".join(lines) + "\n"


def _spec_aabb(spec: dict, el: dict) -> tuple[np.ndarray, np.ndarray] | None:
    """Conservative AABB of one spec element (``None`` for Sculta bodies without a resolved mesh)."""
    g, t = el["geometry"], el["type"]
    kind = g.get("kind")
    if kind == "box":
        b = np.asarray(g["box"], float)
        return b[:3], b[3:]
    if kind == "sculta":
        if "mesh" not in g:
            return None
        v = np.asarray(g["mesh"]["verts"], float) + np.asarray(g.get("at") or (0, 0, 0), float)
        return v.min(axis=0), v.max(axis=0)
    if kind == "polygon":
        p = np.asarray([q[:2] for q in g["points"]], float)
        top = float(g["z"]) if g.get("z") is not None else _storey_elev(spec, el["storey"])
        return np.r_[p.min(axis=0), top - float(g["thickness"])], np.r_[p.max(axis=0), top]
    if t == "wall":
        p = np.asarray([q[:2] for q in g["points"]], float)
        z0 = float(g["z"]) if g.get("z") is not None else _storey_elev(spec, el["storey"])
        r = float(g["w"]) / 2.0
        return np.r_[p.min(axis=0) - r, z0], np.r_[p.max(axis=0) + r, z0 + float(g["h"])]
    p = np.asarray(_xyz_points(g), float)
    r = float(g["diameter"]) / 2.0 if t == "pipe" else max(float(g["w"]), float(g["h"])) / 2.0
    return p.min(axis=0) - r, p.max(axis=0) + r


def sculta_check(spec: dict, out_dir: str | Path, *, tol: float = 0.0, render: bool = True, timeout: float = 120) -> sculta.ScultaReport:
    """Evaluate ``to_sculta(spec)`` strict, render ``quad.png``, export ``scene.glb``, and query clearances.

    A ``clearance(a, b)`` query is added for every element/element and element/keep-out
    pair whose AABBs are within ``tol`` (project units); Sculta bodies are paired with
    everything. Writes ``scene.sculta`` (the script) to ``out_dir``. The report's
    ``clearances`` use spec ids (``status`` CLEAR / CONTACT / INTERSECTING); compare
    with :func:`compile_ifc`'s ``clashes`` (``cad_clash``).
    """
    out = Path(os.path.realpath(out_dir))
    out.mkdir(parents=True, exist_ok=True)
    names = sculta_names(spec)
    script = to_sculta(spec)
    boxes: list[tuple[str, Any, bool]] = [(el["id"], _spec_aabb(spec, el), False) for el in spec["elements"]]
    for i, ko in enumerate(spec.get("keepouts") or []):
        b = np.asarray(ko["box"], float)
        boxes.append((ko.get("id") or f"KEEPOUT-{i + 1}", (b[:3], b[3:]), True))
    queries = []
    for i, (ia, ba, ka) in enumerate(boxes):
        for ib, bb, kb in boxes[i + 1:]:
            if ka and kb:
                continue
            if ba is not None and bb is not None:
                gap = np.maximum(bb[0] - ba[1], ba[0] - bb[1]).max()
                if gap > tol:
                    continue
            queries.append(f"clearance({names[ia]}, {names[ib]})")
    script += "\n".join(queries) + ("\n" if queries else "")
    (out / "scene.sculta").write_text(script, encoding="utf-8")
    rep = sculta.run(script, out=[out / "scene.glb"], render=(out / "quad.png") if render else None,
                    unit=spec.get("units", "mm"), timeout=timeout, cwd=out)
    rep.names = {v: k for k, v in names.items()}
    return rep
