"""IFC containment / system / connectivity graph.

Nodes are storeys, systems and elements (keyed by GlobalId). Edges are
``("containment", storey, element)`` from ``IfcRelContainedInSpatialStructure``,
``("system", system, element)`` from ``IfcRelAssignsToGroup`` on
``IfcSystem``/``IfcDistributionSystem``, and ``("connectivity", a, b)`` between
flow segments/fittings whose extrusion end points coincide (within ``tol_m``).

Element bounding boxes and end points are world coordinates in **metres**
(``ifcopenshell.geom`` output is SI; placements are scaled by the file's length
unit). Reference: buildingSMART IFC4 Add2 TC1 spatial structure and group
assignment relationships; ``ifcopenshell.util.element`` / ``util.system``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement as up
import ifcopenshell.util.system as us
import ifcopenshell.util.unit

Box = tuple[float, float, float, float, float, float]
_CONNECTABLE = ("IfcFlowSegment", "IfcFlowFitting")


@dataclass
class Graph:
    """Containment, system membership and segment connectivity of one IFC model."""

    nodes: dict[str, dict[str, Any]] = field(default_factory=dict)
    edges: list[tuple[str, str, str]] = field(default_factory=list)
    storeys: dict[str, str] = field(default_factory=dict)  # name -> guid
    systems: dict[str, str] = field(default_factory=dict)  # name -> guid

    def _targets(self, kind: str, src: str) -> list[str]:
        return [b for k, a, b in self.edges if k == kind and a == src]

    def elements_of(self, storey: str) -> list[str]:
        """GUIDs contained in the storey named ``storey`` (raises KeyError if unknown)."""
        return self._targets("containment", self.storeys[storey])

    def members(self, system: str) -> list[str]:
        """GUIDs assigned to the system named ``system``."""
        return self._targets("system", self.systems[system])

    def neighbours(self, guid: str) -> list[str]:
        """Segments sharing an end point with ``guid``."""
        out = [b for k, a, b in self.edges if k == "connectivity" and a == guid]
        out += [a for k, a, b in self.edges if k == "connectivity" and b == guid]
        return out

    def storey_of(self, guid: str) -> str | None:
        return self.nodes[guid].get("storey")

    def elements(self) -> list[str]:
        return [g for g, d in self.nodes.items() if d["kind"] == "element"]

    def uncontained(self) -> list[str]:
        """Elements not contained in any storey."""
        return [g for g in self.elements() if self.nodes[g].get("storey") is None]

    def unsystemed(self) -> list[str]:
        """Flow segments / fittings that belong to no system."""
        return [g for g in self.elements() if self.nodes[g]["connectable"] and not self.nodes[g]["systems"]]

    def runs(self) -> list[list[str]]:
        """Connected groups of segments (each group = one continuous run)."""
        seg = [g for g in self.elements() if self.nodes[g]["connectable"]]
        seen: set[str] = set()
        out = []
        for s in seg:
            if s in seen:
                continue
            comp, stack = [], [s]
            seen.add(s)
            while stack:
                c = stack.pop()
                comp.append(c)
                for n in self.neighbours(c):
                    if n not in seen:
                        seen.add(n)
                        stack.append(n)
            out.append(sorted(comp))
        return out

    def _label(self, guid: str) -> str:
        d = self.nodes[guid]
        return f"{d.get('tag') or d.get('name') or guid} ({d['type']})"

    def summary(self) -> str:
        """Human-readable overview: per-storey and per-system counts, runs, orphans."""
        els = self.elements()
        lines = [f"IFC graph: {len(els)} elements, {len(self.storeys)} storeys, {len(self.systems)} systems"]
        for name, guid in sorted(self.storeys.items(), key=lambda kv: self.nodes[kv[1]]["elevation"]):
            members = self.elements_of(name)
            counts = _count([self.nodes[g]["type"] for g in members])
            lines.append(f"storey {name} (elev {self.nodes[guid]['elevation']:g}): {len(members)} elements"
                         + (" - " + ", ".join(f"{k} {v}" for k, v in counts) if counts else ""))
        for name in sorted(self.systems):
            members = self.members(name)
            counts = _count([self.nodes[g]["type"] for g in members])
            lines.append(f"system {name}: {len(members)} members - " + ", ".join(f"{k} {v}" for k, v in counts))
        runs = self.runs()
        n_seg = sum(len(r) for r in runs)
        if n_seg:
            lines.append(f"connectivity: {sum(1 for k, _, _ in self.edges if k == 'connectivity')} shared end points, "
                         f"{len(runs)} continuous run(s) over {n_seg} segments")
        unc = self.uncontained()
        lines.append(f"elements with no storey: {len(unc)}" + (" - " + ", ".join(self._label(g) for g in unc) if unc else ""))
        uns = self.unsystemed()
        lines.append(f"segments with no system: {len(uns)}" + (" - " + ", ".join(self._label(g) for g in uns) if uns else ""))
        return "\n".join(lines)


def _count(types: list[str]) -> list[tuple[str, int]]:
    c: dict[str, int] = {}
    for t in types:
        c[t] = c.get(t, 0) + 1
    return sorted(c.items())


def _open(path_or_model: Any) -> Any:
    if isinstance(path_or_model, (str, Path)):
        return ifcopenshell.open(str(path_or_model))
    return path_or_model


def _world_bbox(settings: Any, el: Any) -> Box | None:
    try:
        s = ifcopenshell.geom.create_shape(settings, el)
    except Exception:
        return None
    v = np.array(s.geometry.verts, dtype=float).reshape(-1, 3)
    if len(v) == 0:
        return None
    lo, hi = v.min(axis=0), v.max(axis=0)
    return (float(lo[0]), float(lo[1]), float(lo[2]), float(hi[0]), float(hi[1]), float(hi[2]))


def _endpoints(el: Any, scale: float) -> list[tuple[float, float, float]] | None:
    """Start/end of a single extruded solid along its local Z, in world metres."""
    rep = el.Representation
    if rep is None or el.ObjectPlacement is None:
        return None
    solids = [it for r in rep.Representations for it in r.Items if it.is_a("IfcExtrudedAreaSolid")]
    if len(solids) != 1:
        return None
    m = up.get_local_placement(el.ObjectPlacement)  # project units
    origin = m[:3, 3] * scale
    direction = m[:3, 2] / max(float(np.linalg.norm(m[:3, 2])), 1e-12)
    depth = float(solids[0].Depth) * scale
    end = origin + direction * depth
    return [tuple(float(x) for x in origin), tuple(float(x) for x in end)]


def ifc_graph(path_or_model: str | Path | Any, tol_m: float = 1e-3) -> Graph:
    """Build the :class:`Graph` for an IFC file or open model.

    ``tol_m`` is the end-point coincidence tolerance (metres) for connectivity.
    """
    f = _open(path_or_model)
    scale = ifcopenshell.util.unit.calculate_unit_scale(f)
    g = Graph()
    for st in f.by_type("IfcBuildingStorey"):
        g.nodes[st.GlobalId] = {"kind": "storey", "type": "IfcBuildingStorey", "name": st.Name,
                                "elevation": float(st.Elevation or 0.0)}
        g.storeys[st.Name] = st.GlobalId
    for sy in f.by_type("IfcSystem"):
        g.nodes[sy.GlobalId] = {"kind": "system", "type": sy.is_a(), "name": sy.Name}
        g.systems[sy.Name] = sy.GlobalId
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    ends: dict[str, list[tuple[float, float, float]]] = {}
    for el in f.by_type("IfcElement"):
        container = ue.get_container(el)
        storey = container.Name if container is not None and container.is_a("IfcBuildingStorey") else None
        systems = [s.Name for s in us.get_element_systems(el)]
        connectable = any(el.is_a(c) for c in _CONNECTABLE)
        g.nodes[el.GlobalId] = {
            "kind": "element", "type": el.is_a(), "name": el.Name, "tag": el.Tag, "storey": storey,
            "system": systems[0] if systems else None, "systems": systems, "connectable": connectable,
            "bbox": _world_bbox(settings, el) if el.Representation is not None else None,
        }
        if storey is not None:
            g.edges.append(("containment", container.GlobalId, el.GlobalId))
        for s in us.get_element_systems(el):
            g.edges.append(("system", s.GlobalId, el.GlobalId))
        if connectable:
            e = _endpoints(el, scale)
            if e:
                ends[el.GlobalId] = e
    guids = sorted(ends)
    for i, a in enumerate(guids):
        for b in guids[i + 1:]:
            if any(np.linalg.norm(np.subtract(p, q)) <= tol_m for p in ends[a] for q in ends[b]):
                g.edges.append(("connectivity", a, b))
    return g
