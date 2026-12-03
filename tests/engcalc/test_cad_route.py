"""Orthogonal A* router on a voxel grid."""

import pytest

from toolkit.engcalc.cad import route_orthogonal


def _is_orthogonal(path):
    for p, q in zip(path, path[1:]):
        changed = sum(1 for a, b in zip(p, q) if abs(a - b) > 1e-9)
        if changed != 1:
            return False
    return True


def _segment_hits_box(p, q, box, eps=1e-9):
    """Axis-aligned segment p->q intersects the open box interior."""
    lo = [min(a, b) for a, b in zip(p, q)]
    hi = [max(a, b) for a, b in zip(p, q)]
    for i in range(3):
        if hi[i] <= box[i] + eps or lo[i] >= box[i + 3] - eps:
            return False
    return True


def test_straight_route_without_obstacles():
    path = route_orthogonal((0, 0, 0), (10000, 0, 0), [], grid=250)
    assert path == [(0.0, 0.0, 0.0), (10000.0, 0.0, 0.0)]


def test_route_avoids_keepout_and_is_orthogonal():
    keep = (4000, -1000, -1000, 6000, 1000, 1000)
    path = route_orthogonal((0, 0, 0), (10000, 0, 0), [keep], grid=250)
    assert path[0] == (0.0, 0.0, 0.0)
    assert path[-1] == (10000.0, 0.0, 0.0)
    assert _is_orthogonal(path)
    assert len(path) >= 4  # at least one detour
    for p, q in zip(path, path[1:]):
        assert not _segment_hits_box(p, q, keep)
    # simplified: no three collinear points
    for a, b, c in zip(path, path[1:], path[2:]):
        ab = [y - x for x, y in zip(a, b)]
        bc = [y - x for x, y in zip(b, c)]
        assert not all(u * v >= 0 and (u == 0) == (v == 0) for u, v in zip(ab, bc))


def test_route_with_fixed_level_z():
    keep = (4000, -1000, 0, 6000, 1000, 5000)
    path = route_orthogonal((0, 0, 0), (10000, 0, 0), [keep], grid=500, level_z=3000)
    assert _is_orthogonal(path)
    assert path[0] == (0.0, 0.0, 0.0) and path[-1] == (10000.0, 0.0, 0.0)
    inner = path[1:-1]
    assert inner and all(p[2] == pytest.approx(3000.0) for p in inner)
    for p, q in zip(path, path[1:]):
        assert not _segment_hits_box(p, q, keep)


def test_off_grid_end_is_reached_orthogonally():
    path = route_orthogonal((0, 0, 0), (1130, 620, 0), [], grid=250)
    assert path[0] == (0.0, 0.0, 0.0)
    assert path[-1] == (1130.0, 620.0, 0.0)
    assert _is_orthogonal(path)


def test_unreachable_raises():
    # end fully enclosed by a keep-out
    keep = (9000, -1000, -1000, 11000, 1000, 1000)
    with pytest.raises(ValueError):
        route_orthogonal((0, 0, 0), (10000, 0, 0), [keep], grid=500)
