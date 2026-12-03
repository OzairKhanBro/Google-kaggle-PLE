"""Orthogonal (Manhattan) routing for MEP runs: A* on a 3-D voxel grid.

Pure Python. Moves are the six axis directions (four when ``level_z`` pins
the route to a horizontal plane). Keep-out boxes block every voxel whose
centre lies inside the box; the grid origin is placed at ``start`` so the
start is always a node, and an off-grid ``end`` is reached by splitting the
last leg into x, y and z moves. Bend penalty keeps the number of corners low.
Units are whatever the caller uses (``grid`` default 250 suits millimetres).
"""

from __future__ import annotations

import heapq
import math
from typing import Sequence

XYZ = tuple[float, float, float]
Box = tuple[float, float, float, float, float, float]

_MOVES = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]


def _simplify(points: list[XYZ]) -> list[XYZ]:
    """Drop intermediate collinear points and exact duplicates."""
    out: list[XYZ] = []
    for p in points:
        if out and all(abs(a - b) < 1e-9 for a, b in zip(out[-1], p)):
            continue
        if len(out) >= 2:
            a, b = out[-2], out[-1]
            d1 = [y - x for x, y in zip(a, b)]
            d2 = [y - x for x, y in zip(b, p)]
            same_axis = all((abs(u) > 1e-9) == (abs(v) > 1e-9) and u * v >= 0 for u, v in zip(d1, d2))
            if same_axis:
                out[-1] = p
                continue
        out.append(p)
    return out


def _orthogonal_leg(a: XYZ, b: XYZ) -> list[XYZ]:
    """Points from a to b moving one axis at a time (x, then y, then z)."""
    pts = [a]
    cur = list(a)
    for i in range(3):
        if abs(cur[i] - b[i]) > 1e-9:
            cur[i] = b[i]
            pts.append(tuple(cur))
    return pts


def route_orthogonal(
    start: Sequence[float],
    end: Sequence[float],
    keepouts: Sequence[Box],
    grid: float = 250.0,
    level_z: float | None = None,
    margin_cells: int = 4,
    bend_penalty: float = 2.0,
) -> list[XYZ]:
    """Route an axis-aligned polyline from ``start`` to ``end`` avoiding ``keepouts``.

    Parameters
    ----------
    start, end : (x, y, z) in caller units.
    keepouts : boxes ``(xmin, ymin, zmin, xmax, ymax, zmax)``; voxels whose
        centre is inside (or on) a box are blocked.
    grid : voxel size (same units). Smaller = finer but slower (O(cells)).
    level_z : if given, the horizontal part of the route stays at this
        elevation; vertical risers connect start/end to it.
    margin_cells : search-space padding around the bounding box of the inputs.
    bend_penalty : extra cost per direction change, in grid steps.

    Returns the simplified corner list ``[start, ..., end]`` (floats). Raises
    ``ValueError`` if no route exists in the search box.
    """
    s = tuple(float(v) for v in start)
    e = tuple(float(v) for v in end)
    if grid <= 0:
        raise ValueError("grid must be positive")

    # Search box in grid units, origin at start
    pts = [s, e] + [(b[0], b[1], b[2]) for b in keepouts] + [(b[3], b[4], b[5]) for b in keepouts]
    lo = [math.floor((min(p[i] for p in pts) - s[i]) / grid) - margin_cells for i in range(3)]
    hi = [math.ceil((max(p[i] for p in pts) - s[i]) / grid) + margin_cells for i in range(3)]

    def to_world(c: tuple[int, int, int]) -> XYZ:
        return (s[0] + c[0] * grid, s[1] + c[1] * grid, s[2] + c[2] * grid)

    def blocked(c: tuple[int, int, int]) -> bool:
        x, y, z = to_world(c)
        for b in keepouts:
            if b[0] <= x <= b[3] and b[1] <= y <= b[4] and b[2] <= z <= b[5]:
                return True
        return False

    def snap(p: XYZ) -> tuple[int, int, int]:
        return tuple(int(round((p[i] - s[i]) / grid)) for i in range(3))  # type: ignore[return-value]

    planar = level_z is not None
    zc = snap((s[0], s[1], level_z))[2] if planar else None
    a = snap(s)
    g_ = snap(e)
    if planar:
        a = (a[0], a[1], zc)
        g_ = (g_[0], g_[1], zc)
        lo[2] = min(lo[2], zc)
        hi[2] = max(hi[2], zc)
    moves = _MOVES[:4] if planar else _MOVES

    def inside(c: tuple[int, int, int]) -> bool:
        return all(lo[i] <= c[i] <= hi[i] for i in range(3))

    if blocked(a) or blocked(g_):
        raise ValueError("start or end lies inside a keep-out")

    def h(c: tuple[int, int, int]) -> float:
        return sum(abs(c[i] - g_[i]) for i in range(3))

    # A* over (cell, incoming direction) so bends can be penalised
    start_state = (a, None)
    best: dict[tuple, float] = {start_state: 0.0}
    came: dict[tuple, tuple] = {}
    heap = [(h(a), 0.0, a, None)]
    goal_state = None
    while heap:
        f_, g_cost, c, d = heapq.heappop(heap)
        state = (c, d)
        if g_cost > best.get(state, math.inf):
            continue
        if c == g_:
            goal_state = state
            break
        for m in moves:
            n = (c[0] + m[0], c[1] + m[1], c[2] + m[2])
            if not inside(n) or blocked(n):
                continue
            cost = g_cost + 1.0 + (bend_penalty if d is not None and m != d else 0.0)
            ns = (n, m)
            if cost < best.get(ns, math.inf):
                best[ns] = cost
                came[ns] = state
                heapq.heappush(heap, (cost + h(n), cost, n, m))
    if goal_state is None:
        raise ValueError("no orthogonal route found; enlarge margin_cells or relax keep-outs")

    cells = []
    st = goal_state
    while st is not None:
        cells.append(st[0])
        st = came.get(st)
    cells.reverse()
    path = [to_world(c) for c in cells]
    pre = _orthogonal_leg(s, path[0]) if planar else [s]
    post = _orthogonal_leg(path[-1], e)
    return _simplify(pre + path + post)
