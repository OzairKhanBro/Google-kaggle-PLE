"""Open-channel and spillway hydraulics: weir/spillway capacity, Manning flow, normal depth in a
trapezoidal channel (bisection) and rational-method peak runoff.

Plain floats; ``units="SI"`` (m, m3/s) or ``units="US"`` (ft, cfs) where the formula has a unit
constant. Sources: Chow, *Open-Channel Hydraulics* (1959); USBR *Design of Small Dams* (1987);
FHWA HDS-4 / HEC-22.
"""
from __future__ import annotations

import math

_G = {"SI": 9.81, "US": 32.2}
_MANNING_K = {"SI": 1.0, "US": 1.486}

# Weir coefficient guidance for Q = C L H^1.5 (C in m^0.5/s for SI, ft^0.5/s for US).
# ogee: USBR Design of Small Dams, C0 = 3.95 (US) at design head (= 2.18 SI); lower for H < Hd.
# broad_crested: C = 2.6-3.1 US (1.44-1.71 SI) depending on H/crest length (Brater & King);
#   the default is a mid-range value. sharp_crested: Francis C = 3.33 US (1.84 SI), L reduced by
#   0.1 H per end contraction.
WEIR_C: dict[str, dict[str, float]] = {
    "ogee": {"US": 3.95, "SI": 2.18},
    "broad_crested": {"US": 2.8, "SI": 1.55},
    "sharp_crested": {"US": 3.33, "SI": 1.84},
}


def weir_discharge(C: float, L: float, H: float) -> float:
    """Q = C L H^1.5 (USBR Design of Small Dams Eq. 9-1). H = head above crest (velocity head
    included if significant); L = effective crest length."""
    if H <= 0:
        return 0.0
    return C * L * H ** 1.5


def weir_head_for_Q(Q: float, C: float, L: float) -> float:
    """Head needed for discharge Q over a weir: H = (Q / (C L))^(2/3)."""
    return (Q / (C * L)) ** (2.0 / 3.0)


def spillway_capacity(weir_type: str, L: float, H: float, C: float | None = None,
                      units: str = "SI") -> float:
    """Spillway discharge Q = C L H^1.5 for ``weir_type`` in :data:`WEIR_C` (``ogee``,
    ``broad_crested``, ``sharp_crested``); pass ``C`` to override the guidance value. Q in m3/s
    (SI: L, H in m) or cfs (US: ft)."""
    if weir_type not in WEIR_C:
        raise ValueError(f"weir_type must be one of {sorted(WEIR_C)}")
    if units not in _MANNING_K:
        raise ValueError("units must be 'SI' or 'US'")
    c = WEIR_C[weir_type][units] if C is None else C
    return weir_discharge(c, L, H)


# ---------------------------------------------------------------- channel geometry and Manning
def trapezoid_section(b: float, y: float, z: float) -> tuple[float, float, float, float]:
    """Trapezoid with bottom width b, depth y, side slope z (horizontal per 1 vertical; z=0 ->
    rectangle). Returns (A, P, R, T) = area, wetted perimeter, hydraulic radius, top width
    (Chow 1959 Table 2-1)."""
    A = (b + z * y) * y
    P = b + 2.0 * y * math.sqrt(1.0 + z * z)
    T = b + 2.0 * z * y
    return A, P, (A / P if P > 0 else 0.0), T


def manning_V(n: float, R: float, S: float, units: str = "SI") -> float:
    """Manning velocity V = (k/n) R^(2/3) S^(1/2), k = 1.0 (SI, m/s) or 1.486 (US, ft/s)
    (Chow 1959 Eq. 5-6)."""
    return _MANNING_K[units] / n * R ** (2.0 / 3.0) * math.sqrt(S)


def manning_Q(n: float, A: float, R: float, S: float, units: str = "SI") -> float:
    """Manning discharge Q = (k/n) A R^(2/3) S^(1/2) (Chow 1959 Eq. 5-7). SI -> m3/s, US -> cfs."""
    return A * manning_V(n, R, S, units)


def normal_depth_trapezoid(Q: float, b: float, z: float, n: float, S: float,
                           units: str = "SI", tol: float = 1e-6) -> float:
    """Normal depth of a trapezoidal channel for discharge Q by bisection on Manning's
    equation (Q increases monotonically with y). Raises if Q <= 0 or S <= 0."""
    if Q <= 0 or S <= 0 or n <= 0:
        raise ValueError("Q, S and n must be > 0")

    def f(y: float) -> float:
        A, _P, R, _T = trapezoid_section(b, y, z)
        return manning_Q(n, A, R, S, units) - Q

    lo, hi = 0.0, 1.0
    while f(hi) < 0:
        hi *= 2.0
        if hi > 1e6:
            raise ValueError("normal depth not found (check b, z)")
    while hi - lo > tol * max(1.0, hi):
        mid = 0.5 * (lo + hi)
        if f(mid) < 0:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def normal_flow_trapezoid(Q: float, b: float, z: float, n: float, S: float,
                          units: str = "SI") -> dict:
    """Normal-flow summary for a trapezoid: y, A, P, R, T, V, Fr (= V / sqrt(g A/T),
    Chow 1959 Sec. 3-2, hydraulic depth D = A/T)."""
    y = normal_depth_trapezoid(Q, b, z, n, S, units)
    A, P, R, T = trapezoid_section(b, y, z)
    V = Q / A
    Fr = V / math.sqrt(_G[units] * A / T)
    return {"y": y, "A": A, "P": P, "R": R, "T": T, "V": V, "Fr": Fr,
            "regime": "supercritical" if Fr > 1 else "subcritical"}


# ---------------------------------------------------------------- rational method
def rational_Q(C: float, i: float, A: float, units: str = "US") -> float:
    """Rational-method peak runoff (FHWA HEC-22 Eq. 3-1).
    US: Q [cfs] = C i A with i in in/hr, A in acres (unit factor 1.008 taken as 1.0).
    SI: Q [m3/s] = C i A / 360 with i in mm/hr, A in hectares."""
    if units == "US":
        return C * i * A
    if units == "SI":
        return C * i * A / 360.0
    raise ValueError("units must be 'SI' or 'US'")


def weighted_runoff_coefficient(parts: list[tuple[float, float]]) -> float:
    """Area-weighted C for a composite catchment: sum(C_j A_j) / sum(A_j); parts = [(C, A), ...]."""
    tot = sum(a for _, a in parts)
    if tot <= 0:
        raise ValueError("total area must be > 0")
    return sum(c * a for c, a in parts) / tot
