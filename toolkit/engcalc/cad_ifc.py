"""IFC4 authoring and reading with ``ifcopenshell.api`` (ifcopenshell 0.9).

Conventions
-----------
* All coordinates and sizes passed to :class:`IfcBuilder` are in the builder's
  project length unit (``units="mm"`` default, or ``"m"``). World coordinates,
  absolute (not relative to the storey).
* ``ifcopenshell.api.geometry.*`` helpers and ``edit_object_placement`` take
  SI metres and scale into project units themselves, whereas profile
  definitions created with ``file.create_entity`` are raw project units. The
  builder hides that split: everything is converted internally.
* Extrusions run along the local +Z axis. Horizontal runs are placed with a
  rotation matrix whose Z column is the run direction; for a rectangular
  profile the profile X dimension (``w``) is horizontal and Y (``h``) is
  vertical.
* Polyline ducts/pipes/trays become one straight ``IfcDuctSegment`` /
  ``IfcPipeSegment`` / ``IfcCableCarrierSegment`` per run (no fittings).

Reference: buildingSMART IFC4 Add2 TC1 schema (spatial structure
IfcProject > IfcSite > IfcBuilding > IfcBuildingStorey via IfcRelAggregates,
elements via IfcRelContainedInSpatialStructure).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence

import numpy as np

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.util.unit

XY = tuple[float, float]
XYZ = tuple[float, float, float]
Box = tuple[float, float, float, float, float, float]

_UNIT_SCALE = {"mm": 0.001, "m": 1.0}


def _run(api_name: str, *args: Any, **kwargs: Any) -> Any:
    return ifcopenshell.api.run(api_name, *args, **kwargs)


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    if n < 1e-12:
        raise ValueError("zero-length direction")
    return v / n


def frame_matrix(origin_m: Sequence[float], z_axis: Sequence[float], x_axis: Sequence[float] | None = None) -> np.ndarray:
    """4x4 placement matrix (metres) whose local Z is ``z_axis``.

    If ``x_axis`` is omitted the local X is chosen horizontal (perpendicular
    to world Z and to ``z_axis``); for a vertical ``z_axis`` local X = world X.
    """
    z = _unit(np.asarray(z_axis, dtype=float))
    if x_axis is None:
        up = np.array([0.0, 0.0, 1.0])
        if abs(float(np.dot(z, up))) > 1.0 - 1e-9:
            x = np.array([1.0, 0.0, 0.0])
        else:
            x = _unit(np.cross(up, z))
    else:
        x = _unit(np.asarray(x_axis, dtype=float))
    y = np.cross(z, x)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2] = x, y, z
    m[:3, 3] = np.asarray(origin_m, dtype=float)
    return m


class IfcBuilder:
    """Author a small IFC4 model with a full spatial hierarchy.

    Parameters
    ----------
    project_name : str
    units : "mm" | "m"
        Project length unit; every coordinate/size argument uses it.
    """

    def __init__(self, project_name: str, units: str = "mm") -> None:
        if units not in _UNIT_SCALE:
            raise ValueError(f"units must be one of {sorted(_UNIT_SCALE)}")
        self.units = units
        self._k = _UNIT_SCALE[units]  # project unit -> metres
        f = _run("project.create_file", version="IFC4")
        self.file = f
        self.project = _run("root.create_entity", f, ifc_class="IfcProject", name=project_name)
        if units == "m":
            _run("unit.assign_unit", f, length={"is_metric": True, "raw": "METERS"})
        else:
            _run("unit.assign_unit", f)  # default is millimetres
        ctx = _run("context.add_context", f, context_type="Model")
        self.body = _run(
            "context.add_context", f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=ctx
        )
        self.site = _run("root.create_entity", f, ifc_class="IfcSite", name="Site")
        self.building = _run("root.create_entity", f, ifc_class="IfcBuilding", name="Building")
        _run("aggregate.assign_object", f, products=[self.site], relating_object=self.project)
        _run("aggregate.assign_object", f, products=[self.building], relating_object=self.site)
        _run("geometry.edit_object_placement", f, product=self.site, matrix=np.eye(4))
        _run("geometry.edit_object_placement", f, product=self.building, matrix=np.eye(4))
        self.storeys: dict[str, Any] = {}

    # -- spatial -----------------------------------------------------------
    def storey(self, name: str, elevation: float) -> Any:
        """Add an IfcBuildingStorey at ``elevation`` (project units)."""
        st = _run("root.create_entity", self.file, ifc_class="IfcBuildingStorey", name=name)
        st.Elevation = float(elevation)
        _run("aggregate.assign_object", self.file, products=[st], relating_object=self.building)
        m = np.eye(4)
        m[2, 3] = elevation * self._k
        _run("geometry.edit_object_placement", self.file, product=st, matrix=m)
        self.storeys[name] = st
        return st

    # -- internals ---------------------------------------------------------
    def _place(self, ifc_class: str, name: str, storey: Any, rep: Any, matrix_m: np.ndarray, **kw: Any) -> Any:
        el = _run("root.create_entity", self.file, ifc_class=ifc_class, name=name, **kw)
        _run("spatial.assign_container", self.file, products=[el], relating_structure=storey)
        _run("geometry.assign_representation", self.file, product=el, representation=rep)
        _run("geometry.edit_object_placement", self.file, product=el, matrix=matrix_m)
        return el

    def _rect_profile(self, w: float, h: float, name: str | None = None) -> Any:
        return self.file.create_entity("IfcRectangleProfileDef", ProfileType="AREA", ProfileName=name, XDim=float(w), YDim=float(h))

    def _circle_profile(self, diameter: float, name: str | None = None) -> Any:
        return self.file.create_entity("IfcCircleProfileDef", ProfileType="AREA", ProfileName=name, Radius=float(diameter) / 2.0)

    def _extrude(self, profile: Any, depth: float) -> Any:
        """Swept solid of ``profile`` (project units) along local +Z by ``depth`` (project units)."""
        return _run("geometry.add_profile_representation", self.file, context=self.body, profile=profile, depth=depth * self._k)

    def _run_elements(self, ifc_class: str, name: str, storey: Any, path: Sequence[XYZ], profile_fn, **kw: Any) -> list[Any]:
        if len(path) < 2:
            raise ValueError("path needs at least two points")
        out = []
        for i, (p0, p1) in enumerate(zip(path, path[1:])):
            a, b = np.asarray(p0, float), np.asarray(b_ := p1, float)
            d = b - a
            length = float(np.linalg.norm(d))
            if length < 1e-9:
                continue
            rep = self._extrude(profile_fn(), length)
            m = frame_matrix(a * self._k, d)
            out.append(self._place(ifc_class, f"{name}-{i + 1}", storey, rep, m, **kw))
        return out

    # -- architectural / structural ---------------------------------------
    def wall(self, storey: Any, p0: XY, p1: XY, height: float, thickness: float, z: float | None = None, name: str = "Wall") -> Any:
        """Wall whose centreline runs p0 -> p1 at base elevation ``z`` (default: storey elevation)."""
        a, b = np.asarray(p0, float), np.asarray(p1, float)
        d = b - a
        length = float(np.linalg.norm(d))
        z0 = storey.Elevation if z is None else z
        rep = _run(
            "geometry.add_wall_representation", self.file, context=self.body,
            length=length * self._k, height=height * self._k, thickness=thickness * self._k,
        )
        # wall body spans local y in [0, thickness]; shift by -t/2 so the line is the centreline
        x = _unit(np.array([d[0], d[1], 0.0]))
        y = np.array([-x[1], x[0], 0.0])
        origin = np.array([a[0], a[1], z0]) * self._k - y * (thickness * self._k / 2.0)
        m = frame_matrix(origin, (0, 0, 1), x)
        return self._place("IfcWall", name, storey, rep, m)

    def slab(self, storey: Any, polygon: Sequence[XY], thickness: float, z: float | None = None, name: str = "Slab") -> Any:
        """Slab from a plan polygon; ``z`` is the slab *top* (default: storey elevation), extruded downwards by ``thickness``."""
        z_top = storey.Elevation if z is None else z
        pts = [(float(x) * self._k, float(y) * self._k) for x, y in polygon]
        rep = _run("geometry.add_slab_representation", self.file, context=self.body, depth=thickness * self._k, polyline=pts)
        m = np.eye(4)
        m[2, 3] = (z_top - thickness) * self._k
        return self._place("IfcSlab", name, storey, rep, m, predefined_type="FLOOR")

    def column(self, storey: Any, xy: XY, w: float, d: float, h: float, z: float | None = None, name: str = "Column") -> Any:
        """Rectangular column ``w`` (x) by ``d`` (y) centred on ``xy``, from base ``z`` (default storey elevation) up ``h``."""
        z0 = storey.Elevation if z is None else z
        rep = self._extrude(self._rect_profile(w, d, "column"), h)
        m = np.eye(4)
        m[:3, 3] = np.array([xy[0], xy[1], z0]) * self._k
        return self._place("IfcColumn", name, storey, rep, m, predefined_type="COLUMN")

    def beam(self, storey: Any, p0: XY, p1: XY, w: float, h: float, z: float, name: str = "Beam") -> Any:
        """Rectangular beam ``w`` wide, ``h`` deep, centreline p0 -> p1 at centroid elevation ``z``."""
        els = self._run_elements(
            "IfcBeam", name, storey, [(p0[0], p0[1], z), (p1[0], p1[1], z)],
            lambda: self._rect_profile(w, h, "beam"), predefined_type="BEAM",
        )
        els[0].Name = name
        return els[0]

    # -- MEP ---------------------------------------------------------------
    def duct(self, storey: Any, path: Sequence[XYZ], w: float, h: float, name: str = "Duct") -> list[Any]:
        """Rectangular duct ``w`` x ``h`` along a centreline polyline; one IfcDuctSegment per straight run."""
        return self._run_elements("IfcDuctSegment", name, storey, path, lambda: self._rect_profile(w, h, "duct"), predefined_type="RIGIDSEGMENT")

    def pipe(self, storey: Any, path: Sequence[XYZ], diameter: float, name: str = "Pipe") -> list[Any]:
        """Circular pipe of outside ``diameter`` along a centreline polyline; one IfcPipeSegment per run."""
        return self._run_elements("IfcPipeSegment", name, storey, path, lambda: self._circle_profile(diameter, "pipe"), predefined_type="RIGIDSEGMENT")

    def tray(self, storey: Any, path: Sequence[XYZ], w: float, h: float, name: str = "Tray") -> list[Any]:
        """Cable tray ``w`` x ``h`` along a centreline polyline; one IfcCableCarrierSegment per run."""
        return self._run_elements("IfcCableCarrierSegment", name, storey, path, lambda: self._rect_profile(w, h, "tray"), predefined_type="CABLETRAYSEGMENT")

    def proxy(self, storey: Any, name: str, box: Box) -> Any:
        """Axis-aligned box (xmin, ymin, zmin, xmax, ymax, zmax) as IfcBuildingElementProxy."""
        x0, y0, z0, x1, y1, z1 = box
        rep = self._extrude(self._rect_profile(x1 - x0, y1 - y0, "box"), z1 - z0)
        m = np.eye(4)
        m[:3, 3] = np.array([(x0 + x1) / 2.0, (y0 + y1) / 2.0, z0]) * self._k
        return self._place("IfcBuildingElementProxy", name, storey, rep, m)

    def sprinkler(self, storey: Any, xyz: XYZ, size: float | None = None, name: str = "Sprinkler") -> Any:
        """Sprinkler head (IfcFireSuppressionTerminal, SPRINKLER) as a small cube centred on ``xyz``.

        ``size`` defaults to 50 mm (0.05 m).
        """
        s = (50.0 if self.units == "mm" else 0.05) if size is None else size
        rep = self._extrude(self._rect_profile(s, s, "sprinkler"), s)
        m = np.eye(4)
        m[:3, 3] = (np.asarray(xyz, float) - np.array([0.0, 0.0, s / 2.0])) * self._k
        return self._place("IfcFireSuppressionTerminal", name, storey, rep, m, predefined_type="SPRINKLER")

    # -- properties / output ---------------------------------------------
    def property_set(self, elem: Any, name: str, props: dict[str, Any]) -> Any:
        """Attach (or extend) a property set; value types are inferred by ifcopenshell."""
        pset = _run("pset.add_pset", self.file, product=elem, name=name)
        _run("pset.edit_pset", self.file, pset=pset, properties=dict(props))
        return pset

    def save(self, path: str | Path) -> Path:
        """Write the model as an IFC-SPF file and return the path."""
        path = Path(path)
        self.file.write(str(path))
        return path


def _open(path_or_model: Any) -> Any:
    if isinstance(path_or_model, (str, Path)):
        return ifcopenshell.open(str(path_or_model))
    return path_or_model


def ifc_summary(path_or_model: str | Path | Any) -> dict[str, Any]:
    """Summarise an IFC file: schema, project, length unit, storeys, element counts, psets per class.

    ``length_unit`` is ``"mm"``, ``"m"`` or the raw unit name; ``storeys`` is
    ``[(name, elevation)]`` in project units.
    """
    f = _open(path_or_model)
    scale = ifcopenshell.util.unit.calculate_unit_scale(f)
    unit = {0.001: "mm", 1.0: "m"}.get(round(scale, 9), f"{scale} m")
    projects = f.by_type("IfcProject")
    storeys = sorted(((s.Name, float(s.Elevation or 0.0)) for s in f.by_type("IfcBuildingStorey")), key=lambda t: t[1])
    counts: dict[str, int] = {}
    for el in f.by_type("IfcElement"):
        counts[el.is_a()] = counts.get(el.is_a(), 0) + 1
    psets: dict[str, set[str]] = {}
    for rel in f.by_type("IfcRelDefinesByProperties"):
        pd = rel.RelatingPropertyDefinition
        if pd.is_a("IfcPropertySet"):
            for obj in rel.RelatedObjects:
                psets.setdefault(obj.is_a(), set()).add(pd.Name)
    return {
        "schema": f.schema,
        "project": projects[0].Name if projects else None,
        "length_unit": unit,
        "storeys": storeys,
        "counts": dict(sorted(counts.items())),
        "n_elements": sum(counts.values()),
        "psets": {k: sorted(v) for k, v in psets.items()},
    }
