"""Hard/soft clash detection between IFC elements.

Meshes come from ``ifcopenshell.geom`` with ``use-world-coords`` (otherwise
every element is returned at its local origin and everything "clashes"), in
SI metres regardless of the file's length unit. Exact mesh-vs-mesh tests use
``trimesh.collision`` (python-fcl); if trimesh/fcl are unavailable the check
degrades to axis-aligned bounding boxes.

Overlap metric: for intersecting pairs ``overlap_mm`` is the smallest axis
extent of the AABB intersection (a cheap, deterministic penetration
estimate). For pairs flagged only by ``tol`` (clearance clash) it is
``-clearance_mm`` (negative = gap).
"""

from __future__ import annotations

from itertools import combinations
from pathlib import Path
from typing import Any, Iterable

import numpy as np

import ifcopenshell
import ifcopenshell.geom

try:  # optional: exact mesh collision
    import trimesh
    import trimesh.collision

    _HAVE_TRIMESH = True
except Exception:  # pragma: no cover - depends on environment
    trimesh = None
    _HAVE_TRIMESH = False

Box = tuple[float, float, float, float, float, float]
_M_TO_MM = 1000.0


def aabb_overlap(a: Box, b: Box) -> float:
    """Minimum axis overlap of two boxes (xmin,ymin,zmin,xmax,ymax,zmax); <= 0 means separated.

    Negative value is the gap along the most separated axis.
    """
    return min(min(a[i + 3], b[i + 3]) - max(a[i], b[i]) for i in range(3))


def _open(path_or_model: Any) -> Any:
    if isinstance(path_or_model, (str, Path)):
        return ifcopenshell.open(str(path_or_model))
    return path_or_model


def _elements(f: Any) -> list[Any]:
    return [el for el in f.by_type("IfcElement") if el.Representation is not None]


def _meshes(f: Any, elements: Iterable[Any]) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """GlobalId -> (verts[N,3] metres, faces[M,3]) in world coordinates."""
    g = ifcopenshell.geom.settings()
    g.set("use-world-coords", True)
    out = {}
    for el in elements:
        try:
            s = ifcopenshell.geom.create_shape(g, el)
        except Exception:
            continue
        v = np.array(s.geometry.verts, dtype=float).reshape(-1, 3)
        t = np.array(s.geometry.faces, dtype=np.int64).reshape(-1, 3)
        if len(v) == 0:
            continue
        out[el.GlobalId] = (v, t)
    return out


def _bbox(v: np.ndarray) -> Box:
    lo, hi = v.min(axis=0), v.max(axis=0)
    return (float(lo[0]), float(lo[1]), float(lo[2]), float(hi[0]), float(hi[1]), float(hi[2]))


def clash(
    path_or_model: str | Path | Any,
    pairs: list[tuple[str, str]] | None = None,
    tol: float = 0.0,
) -> list[tuple[str, str, float]]:
    """Find element pairs that intersect (or come within ``tol`` mm of each other).

    Parameters
    ----------
    path_or_model : IFC file path or an open ``ifcopenshell.file``.
    pairs : optional list of ``(IfcClassA, IfcClassB)``; only elements whose
        classes match one of the pairs (either order, subclasses included) are
        tested. ``None`` tests every pair of elements with geometry.
    tol : clearance in millimetres. ``0`` reports only true intersections.

    Returns ``[(guid_a, guid_b, overlap_mm)]`` sorted by decreasing overlap.
    """
    f = _open(path_or_model)
    els = {el.GlobalId: el for el in _elements(f)}
    meshes = _meshes(f, els.values())
    boxes = {gid: _bbox(v) for gid, (v, _) in meshes.items()}
    tol_m = tol / _M_TO_MM

    def allowed(ga: str, gb: str) -> bool:
        if pairs is None:
            return True
        a, b = els[ga], els[gb]
        return any((a.is_a(x) and b.is_a(y)) or (a.is_a(y) and b.is_a(x)) for x, y in pairs)

    managers: dict[str, Any] = {}
    if _HAVE_TRIMESH:
        for gid, (v, t) in meshes.items():
            m = trimesh.Trimesh(v, t, process=False)
            cm = trimesh.collision.CollisionManager()
            cm.add_object(gid, m)
            managers[gid] = (cm, m)

    hits: list[tuple[str, str, float]] = []
    for ga, gb in combinations(sorted(meshes), 2):
        if not allowed(ga, gb):
            continue
        ov = aabb_overlap(boxes[ga], boxes[gb])
        if ov + tol_m <= 0:
            continue  # AABB prefilter: cannot be within tol
        if _HAVE_TRIMESH:
            cm, _ = managers[ga]
            mb = managers[gb][1]
            if cm.in_collision_single(mb):
                hits.append((ga, gb, max(ov, 0.0) * _M_TO_MM))
            elif tol_m > 0:
                dist = cm.min_distance_single(mb)
                if dist < tol_m:
                    hits.append((ga, gb, -dist * _M_TO_MM))
        else:
            if ov > 0:
                hits.append((ga, gb, ov * _M_TO_MM))
            elif tol_m > 0 and ov + tol_m > 0:
                hits.append((ga, gb, ov * _M_TO_MM))
    hits.sort(key=lambda h: -h[2])
    return hits
