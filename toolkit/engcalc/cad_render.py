"""Plan-view PNG renders (matplotlib Agg) for ``view_image`` self-checks.

``render_plan`` draws one storey of a scene spec (see :mod:`scene`) or of an
IFC file: element footprints (boxes, path runs, slab polygons), keep-outs
(red hatch), labels (spec id / IFC Tag / Name) and optional highlighted
elements in orange. Footprints from IFC come from ``ifcopenshell.geom`` world
meshes projected to XY and unioned with shapely, so any extruded shape works.
Coordinates are shown in the project unit. Output is at most ``max_px`` on the
longer side (default 1568, the useful limit for vision-model input).

``render_dxf`` rasterises a DXF model space with ezdxf's matplotlib backend
(black on white), optionally only the listed layers.

``render_3d`` (plan B3c) renders a 3-D studio preview (quad / iso / front / top ...)
with the Sculta kernel: a scene spec goes through ``scene.to_sculta``; an IFC file is
meshed with ``ifcopenshell.geom`` (world coordinates, project unit), written as one
``.obj`` per element and loaded part by part. Without a Sculta binary it falls back to
``render_plan`` of the first storey.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import PathPatch
from matplotlib.path import Path as MplPath
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element as ue
import ifcopenshell.util.unit

HIGHLIGHT = "#FF8C00"
KEEPOUT = "#DD1111"
_COLOURS = {
    "wall": "#8A8A8A", "slab": "#D9D9D9", "column": "#5A5A5A", "beam": "#A0A0A0",
    "duct": "#4A90D9", "pipe": "#3CB371", "tray": "#9B59B6", "busway": "#7D3C98",
    "equipment": "#B0C4DE", "proxy": "#C8C8C8",
}
_CLASS_KIND = {
    "IfcWall": "wall", "IfcSlab": "slab", "IfcColumn": "column", "IfcBeam": "beam",
    "IfcDuctSegment": "duct", "IfcDuctFitting": "duct", "IfcPipeSegment": "pipe", "IfcPipeFitting": "pipe",
    "IfcCableCarrierSegment": "tray", "IfcCableCarrierFitting": "tray", "IfcCableSegment": "busway",
    "IfcBuildingElementProxy": "proxy",
}


def _mesh_xy(verts: Any, faces: Any, offset: Sequence[float] = (0.0, 0.0)) -> Any:
    v = np.asarray(verts, dtype=float)[:, :2] + np.asarray(offset[:2], dtype=float)
    tris = [Polygon([v[a], v[b], v[c]]) for a, b, c in faces]
    tris = [t.buffer(0) for t in tris if t.area > 1e-12]
    return unary_union(tris).simplify(1e-9) if tris else None


def _footprint_from_spec(el: dict) -> Any:
    g = el["geometry"]
    if g["kind"] == "sculta":
        from toolkit.engcalc import scene  # local: scene imports this module's siblings

        try:
            mesh = g.get("mesh") or scene.sculta_mesh(g)
        except Exception:  # pylint: disable=broad-except  (no binary / bad script: skip the body)
            return None
        at = g.get("at") or (0.0, 0.0, 0.0)
        return _mesh_xy(mesh["verts"], mesh["faces"], at)
    if g["kind"] == "box":
        x0, y0, _, x1, y1, _ = g["box"]
        return Polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
    if g["kind"] == "polygon":
        return Polygon([(p[0], p[1]) for p in g["points"]])
    width = g.get("diameter", g.get("w", 0.0))
    pts = [(p[0], p[1]) for p in g["points"]]
    line = LineString(pts)
    if line.length < 1e-9:  # vertical riser: show as a dot of the run width
        return Point(pts[0]).buffer(width / 2.0) if width else None
    return line.buffer(width / 2.0, cap_style="flat", join_style="mitre")


def _items_from_spec(spec: dict, storey: str) -> tuple[list[dict], str]:
    from toolkit.engcalc.scene import _storey_for_z

    names = [s["name"] for s in spec["storeys"]]
    if storey not in names:
        raise ValueError(f"storey {storey!r} not in spec storeys {names}")
    items = []
    for el in spec["elements"]:
        if el["storey"] != storey:
            continue
        fp = _footprint_from_spec(el)
        if fp is not None and not fp.is_empty:
            items.append({"id": el["id"], "label": el["id"], "kind": el["type"], "keepout": False, "shape": fp})
    for i, ko in enumerate(spec.get("keepouts") or []):
        kid = ko.get("id") or f"KEEPOUT-{i + 1}"
        st = ko.get("storey") or _storey_for_z(spec["storeys"], float(ko["box"][2]), names[0])
        if st != storey:
            continue
        x0, y0, _, x1, y1, _ = ko["box"]
        items.append({"id": kid, "label": kid, "kind": "keepout", "keepout": True,
                      "shape": Polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])})
    return items, spec.get("units", "mm")


def _mesh_footprint(settings: Any, el: Any, to_unit: float) -> Any:
    try:
        s = ifcopenshell.geom.create_shape(settings, el)
    except Exception:
        return None
    v = np.array(s.geometry.verts, dtype=float).reshape(-1, 3)[:, :2] * to_unit
    t = np.array(s.geometry.faces, dtype=np.int64).reshape(-1, 3)
    tris = []
    for a, b, c in t:
        p = Polygon([v[a], v[b], v[c]])
        if p.area > 1e-12:
            tris.append(p.buffer(0))
    if not tris:
        return None
    return unary_union(tris).simplify(1e-9)


def _items_from_ifc(path_or_model: Any, storey: str) -> tuple[list[dict], str]:
    f = ifcopenshell.open(str(path_or_model)) if isinstance(path_or_model, (str, Path)) else path_or_model
    scale = ifcopenshell.util.unit.calculate_unit_scale(f)
    unit = {0.001: "mm", 1.0: "m"}.get(round(scale, 9), "unit")
    storeys = {s.Name: s for s in f.by_type("IfcBuildingStorey")}
    if storey not in storeys:
        raise ValueError(f"storey {storey!r} not in IFC storeys {sorted(storeys)}")
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    items = []
    for el in f.by_type("IfcElement"):
        c = ue.get_container(el)
        if c is None or c.Name != storey or el.Representation is None:
            continue
        fp = _mesh_footprint(settings, el, 1.0 / scale)
        if fp is None or fp.is_empty:
            continue
        keep = "Pset_STAMP_KeepOut" in ue.get_psets(el)
        kind = "keepout" if keep else _CLASS_KIND.get(el.is_a(), "equipment" if el.is_a("IfcDistributionElement") else "proxy")
        items.append({"id": el.GlobalId, "tag": el.Tag, "name": el.Name, "label": el.Tag or el.Name or el.GlobalId,
                      "kind": kind, "keepout": keep, "shape": fp})
    return items, unit


def _figsize(w: float, h: float, dpi: int, max_px: int) -> tuple[float, float]:
    long_in = max_px / dpi
    aspect = (h / w) if w > 0 else 1.0
    if aspect <= 1.0:
        return long_in, max(long_in * aspect, 2.0)
    return max(long_in / aspect, 2.0), long_in


def _polys(shape: Any) -> Iterable[Any]:
    if shape.geom_type == "Polygon":
        yield shape
    elif hasattr(shape, "geoms"):
        for g in shape.geoms:
            yield from _polys(g)


def _patch(shape: Any, **kw: Any) -> PathPatch:
    verts, codes = [], []
    for poly in _polys(shape):
        for ring in [poly.exterior, *poly.interiors]:
            pts = list(ring.coords)
            verts += pts
            codes += [MplPath.MOVETO] + [MplPath.LINETO] * (len(pts) - 2) + [MplPath.CLOSEPOLY]
    return PathPatch(MplPath(verts, codes), **kw)


def render_plan(
    ifc_or_spec: str | Path | dict | Any, storey: str, path: str | Path, dpi: int = 150, *,
    highlight: Sequence[str] = (), max_px: int = 1568, labels: bool = True,
) -> dict[str, Any]:
    """Write a plan-view PNG of ``storey`` and return ``{"elements", "highlighted", "size_px", "extent"}``.

    ``ifc_or_spec`` is a scene spec dict, an IFC path or an open ``ifcopenshell.file``.
    ``highlight`` lists spec ids / IFC Tags / Names / GlobalIds to draw in orange.
    """
    if isinstance(ifc_or_spec, dict):
        items, unit = _items_from_spec(ifc_or_spec, storey)
    else:
        items, unit = _items_from_ifc(ifc_or_spec, storey)
    hl = set(highlight)
    if items:
        b = np.array([it["shape"].bounds for it in items])
        x0, y0, x1, y1 = b[:, 0].min(), b[:, 1].min(), b[:, 2].max(), b[:, 3].max()
    else:
        x0, y0, x1, y1 = 0.0, 0.0, 1.0, 1.0
    pad = 0.05 * max(x1 - x0, y1 - y0, 1e-9)
    fig = Figure(figsize=_figsize(x1 - x0 + 2 * pad, y1 - y0 + 2 * pad, dpi, max_px), dpi=dpi)
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(111)
    n_hl = 0
    order = sorted(items, key=lambda it: (it["kind"] != "slab", it["keepout"]))  # slabs first, keep-outs last
    for it in order:
        is_hl = bool(hl & {it.get("id"), it.get("tag"), it.get("name"), it.get("label")} - {None})
        n_hl += is_hl
        if it["keepout"]:
            ax.add_patch(_patch(it["shape"], facecolor="none", edgecolor=KEEPOUT, hatch="//", linewidth=1.5, zorder=5))
        else:
            fc = HIGHLIGHT if is_hl else _COLOURS.get(it["kind"], "#C8C8C8")
            alpha = 1.0 if is_hl else (0.35 if it["kind"] == "slab" else 0.85)
            ax.add_patch(_patch(it["shape"], facecolor=fc, edgecolor="#202020", linewidth=0.6, alpha=alpha, zorder=3 if it["kind"] != "slab" else 1))
        if labels:
            c = it["shape"].representative_point()
            ax.text(c.x, c.y, it["label"], fontsize=6, ha="center", va="center", zorder=10,
                    color=KEEPOUT if it["keepout"] else "#101010")
    ax.set_xlim(x0 - pad, x1 + pad)
    ax.set_ylim(y0 - pad, y1 + pad)
    ax.set_aspect("equal")
    ax.grid(True, linewidth=0.3, alpha=0.5)
    ax.set_xlabel(f"x [{unit}]")
    ax.set_ylabel(f"y [{unit}]")
    ax.set_title(f"Plan: {storey}  ({len(items)} items)", fontsize=9)
    fig.tight_layout()
    fig.savefig(str(path), dpi=dpi)
    w_px, h_px = (int(round(v * dpi)) for v in fig.get_size_inches())
    return {"elements": len(items), "highlighted": n_hl, "size_px": (w_px, h_px), "extent": (float(x0), float(y0), float(x1), float(y1)), "unit": unit}


plan_view = render_plan


def section(ifc_path: str | Path, storey: str, path: str | Path, *, cut_at: float, normal_axis: str = "y",
            highlight: Sequence[str] = (), dpi: int = 150, max_px: int = 1568) -> dict[str, Any]:
    """Render an axis-aligned IFC mesh section. `cut_at` uses the IFC's project unit."""
    from trimesh.intersections import mesh_plane
    from trimesh import Trimesh

    if normal_axis not in ("x", "y"):
        raise ValueError("normal_axis must be x or y")
    f = ifcopenshell.open(str(ifc_path))
    scale = ifcopenshell.util.unit.calculate_unit_scale(f)
    unit = {0.001: "mm", 1.0: "m"}.get(round(scale, 9), "unit")
    if not any(s.Name == storey for s in f.by_type("IfcBuildingStorey")):
        raise ValueError(f"storey {storey!r} not in IFC")
    index = 0 if normal_axis == "x" else 1
    normal = np.eye(3)[index]
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    fig = Figure(figsize=(max_px / dpi, 0.65 * max_px / dpi), dpi=dpi)
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(111)
    count, marked = 0, 0
    tags = set(highlight)
    for el in f.by_type("IfcElement"):
        container = ue.get_container(el)
        if container is None or container.Name != storey or el.Representation is None:
            continue
        try:
            shape = ifcopenshell.geom.create_shape(settings, el)
        except RuntimeError:
            continue
        mesh = Trimesh(vertices=np.asarray(shape.geometry.verts).reshape(-1, 3) / scale,
                       faces=np.asarray(shape.geometry.faces).reshape(-1, 3), process=False)
        lines = mesh_plane(mesh, normal, normal * cut_at)
        if len(lines) == 0:
            continue
        is_highlighted = bool(tags & {el.GlobalId, el.Tag, el.Name})
        count += 1
        marked += is_highlighted
        keepout = "Pset_STAMP_KeepOut" in ue.get_psets(el)
        colour = KEEPOUT if keepout else (HIGHLIGHT if is_highlighted else "#303030")
        ax.plot(lines[:, :, 1 - index].T, lines[:, :, 2].T, color=colour, linewidth=1)
    ax.set_aspect("equal")
    ax.set_xlabel(f"{'yx'[index]} [{unit}]")
    ax.set_ylabel(f"z [{unit}]")
    ax.set_title(f"Section: {storey} at {normal_axis} = {cut_at:g} {unit}")
    ax.grid(True, linewidth=0.3, alpha=0.5)
    fig.tight_layout()
    fig.savefig(str(path), dpi=dpi)
    return {"elements": count, "highlighted": marked, "unit": unit}


def compile_dxf(spec: dict, storey: str, path: str | Path) -> int:
    """Write one storey's scene footprints as closed polylines in a DXF plan."""
    import ezdxf
    from ezdxf import units
    from toolkit.engcalc.scene import SceneSpecError, validate_spec

    errors = validate_spec(spec)
    if errors:
        raise SceneSpecError("\n".join(errors))
    items, unit = _items_from_spec(spec, storey)
    doc = ezdxf.new("R2010", units=units.MM if unit == "mm" else units.M)
    msp = doc.modelspace()
    for layer in sorted({item["kind"] for item in items}):
        doc.layers.new(layer)
    for item in items:
        for poly in _polys(item["shape"]):
            for ring in [poly.exterior, *poly.interiors]:
                msp.add_lwpolyline(list(ring.coords)[:-1], close=True, dxfattribs={"layer": item["kind"]})
    doc.saveas(str(path))
    return len(msp)


def render_dxf(dxf_path: str | Path, path: str | Path, layers: Sequence[str] | None = None, dpi: int = 150, max_px: int = 1568) -> dict[str, Any]:
    """Rasterise a DXF model space to PNG (black on white); ``layers`` restricts what is drawn."""
    import ezdxf
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
    from toolkit.engcalc._fonts import ensure_ezdxf_fonts
    ensure_ezdxf_fonts()

    doc = ezdxf.readfile(str(dxf_path))
    if layers is not None:
        keep = set(layers)
        for layer in doc.layers:
            if layer.dxf.name not in keep:
                layer.off()
    msp = doc.modelspace()
    side = max_px / dpi
    fig = Figure(figsize=(side, side * 0.75), dpi=dpi)
    FigureCanvasAgg(fig)
    ax = fig.add_axes([0, 0, 1, 1])
    ctx = RenderContext(doc)
    ctx.set_current_layout(msp)
    cfg = Configuration(background_policy=BackgroundPolicy.WHITE, color_policy=ColorPolicy.BLACK)
    Frontend(ctx, MatplotlibBackend(ax), config=cfg).draw_layout(msp, finalize=True)
    fig.savefig(str(path), dpi=dpi)
    return {"layers": sorted(l.dxf.name for l in doc.layers if l.is_on()), "entities": len(msp)}


def render_3d(spec_or_ifc: dict | str | Path, path: str | Path, view: str = "quad", size: int = 1024,
              *, timeout: float = 120) -> dict[str, Any]:
    """Write a 3-D preview PNG with Sculta; return ``{"engine", "path", "ok", "report"}``.

    ``spec_or_ifc`` is a scene spec dict or an IFC path. ``view`` is
    quad|iso|front|back|left|right|top. Rendering is non-strict (IFC meshes need not
    be welded solids). Falls back to :func:`render_plan` of the first storey (``engine``
    ``"matplotlib"``) when no Sculta binary is found.
    """
    from toolkit.engcalc import sculta, scene

    path = Path(os.path.realpath(Path(path).parent)) / Path(path).name
    if sculta.find_binary() is None:
        if isinstance(spec_or_ifc, dict):
            storey = spec_or_ifc["storeys"][0]["name"]
        else:
            f = ifcopenshell.open(str(spec_or_ifc))
            storey = sorted(f.by_type("IfcBuildingStorey"), key=lambda s: float(s.Elevation or 0.0))[0].Name
        info = render_plan(spec_or_ifc, storey, path)
        return {"engine": "matplotlib", "path": str(path), "ok": True, "report": f"sculta unavailable; plan view of {storey}", **info}
    if isinstance(spec_or_ifc, dict):
        rep = sculta.run(scene.to_sculta(spec_or_ifc), render=path, view=view, size=size, strict=False,
                        unit=spec_or_ifc.get("units", "mm"), timeout=timeout, cwd=path.parent)
    else:
        rep = _render_ifc_3d(spec_or_ifc, path, view, size, timeout)
    ok = path.is_file() and path.stat().st_size > 0
    return {"engine": "sculta", "path": str(path), "ok": ok, "report": rep.summary()}


def _render_ifc_3d(ifc_path: str | Path, path: Path, view: str, size: int, timeout: float) -> Any:
    import re
    import shutil

    from toolkit.engcalc import sculta

    f = ifcopenshell.open(str(ifc_path))
    to_unit = 1.0 / ifcopenshell.util.unit.calculate_unit_scale(f)
    unit = {1000.0: "mm", 1.0: "m"}.get(round(to_unit, 6), "m")
    if unit == "m":
        to_unit = 1.0
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    work = path.parent / f".{path.stem}_meshes"
    work.mkdir(exist_ok=True)
    lines = [f'units("{unit}")']
    used: set[str] = set()
    try:
        for i, el in enumerate(f.by_type("IfcElement")):
            if el.Representation is None:
                continue
            try:
                shp = ifcopenshell.geom.create_shape(settings, el)
            except Exception:  # pylint: disable=broad-except
                continue
            v = np.array(shp.geometry.verts, dtype=float).reshape(-1, 3) * to_unit
            t = np.array(shp.geometry.faces, dtype=np.int64).reshape(-1, 3)
            if not len(t):
                continue
            name = re.sub(r"\W", "_", str(el.Tag or el.Name or el.is_a()))
            name = name if re.match(r"[A-Za-z]", name) else "e_" + name
            base, k = name, 2
            while name in used:
                name, k = f"{base}_{k}", k + 1
            used.add(name)
            obj = sculta.write_obj(work / f"{i}.obj", {name: (v.tolist(), t.tolist())})
            lines.append(f'{name} = load("{obj}")')
        return sculta.run("\n".join(lines) + "\n", render=path, view=view, size=size, strict=False,
                         unit=unit, timeout=timeout, cwd=work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
