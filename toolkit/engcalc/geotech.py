"""Geotechnical helpers: bearing capacity, settlement, stress distribution, aggregate piers,
compaction acceptance, excavation stability and cantilever sheet-pile embedment.

All functions take plain floats in a consistent unit system (SI or US); the only requirement is
that stresses, unit weights and lengths agree (e.g. kPa, kN/m3, m  or  psf, pcf, ft). Angles are in
degrees. Formula sources are given per function; "Das" = B. M. Das, *Principles of Foundation
Engineering*, 7th ed. Hydraulics lives in ``hydraulics.py``.
"""
from __future__ import annotations

import math
from typing import Callable

_DEG = math.pi / 180.0

# ---------------------------------------------------------------- bearing capacity factors
# Terzaghi N_gamma (Kumbhojkar 1993) tabulated in Das Table 3.1, phi = 0..50 deg in 1 deg steps.
_TERZAGHI_NGAMMA = [
    0.00, 0.01, 0.04, 0.06, 0.10, 0.14, 0.20, 0.27, 0.35, 0.44,          # 0-9
    0.56, 0.69, 0.85, 1.04, 1.26, 1.52, 1.82, 2.18, 2.59, 3.07,          # 10-19
    3.64, 4.31, 5.09, 6.00, 7.08, 8.34, 9.84, 11.60, 13.70, 16.18,       # 20-29
    19.13, 22.65, 26.87, 31.94, 38.04, 45.41, 54.36, 65.27, 78.61, 95.03,  # 30-39
    115.31, 140.51, 171.99, 211.56, 261.60, 325.34, 407.11, 512.84, 650.67, 831.99,  # 40-49
    1072.80,                                                             # 50
]


def terzaghi_Nq(phi_deg: float) -> float:
    """Terzaghi Nq = a^2 / (2 cos^2(45 + phi/2)), a = exp((0.75 pi - phi/2) tan phi). Das Eq. 3.5."""
    phi = phi_deg * _DEG
    a = math.exp((0.75 * math.pi - phi / 2) * math.tan(phi))
    return a * a / (2 * math.cos(math.pi / 4 + phi / 2) ** 2)


def terzaghi_Nc(phi_deg: float) -> float:
    """Terzaghi Nc = (Nq - 1) cot phi; 5.70 at phi = 0. Das Eq. 3.4."""
    if phi_deg <= 0:
        return 5.70
    return (terzaghi_Nq(phi_deg) - 1.0) / math.tan(phi_deg * _DEG)


def terzaghi_Ngamma(phi_deg: float) -> float:
    """Terzaghi N_gamma per Kumbhojkar (1993), Das Table 3.1; log-linear interpolation between
    1-degree table points. Valid 0 <= phi <= 50."""
    if not 0 <= phi_deg <= 50:
        raise ValueError("phi must be within 0..50 deg")
    i = int(math.floor(phi_deg))
    if i >= 50:
        return _TERZAGHI_NGAMMA[50]
    lo, hi = _TERZAGHI_NGAMMA[i], _TERZAGHI_NGAMMA[i + 1]
    f = phi_deg - i
    if lo <= 0:
        return lo + f * (hi - lo)
    return lo * (hi / lo) ** f


def Nq(phi_deg: float) -> float:
    """General bearing capacity Nq = tan^2(45 + phi/2) e^(pi tan phi) (Reissner/Prandtl). Das Eq. 3.21."""
    phi = phi_deg * _DEG
    return math.tan(math.pi / 4 + phi / 2) ** 2 * math.exp(math.pi * math.tan(phi))


def Nc(phi_deg: float) -> float:
    """General Nc = (Nq - 1) cot phi; 5.14 (pi + 2) at phi = 0. Das Eq. 3.22."""
    if phi_deg <= 0:
        return math.pi + 2.0
    return (Nq(phi_deg) - 1.0) / math.tan(phi_deg * _DEG)


def Ngamma(phi_deg: float, method: str = "vesic") -> float:
    """N_gamma: Vesic (1973) 2(Nq+1) tan phi (Das Eq. 3.23, default) or Meyerhof (1963)
    (Nq-1) tan(1.4 phi)."""
    phi = phi_deg * _DEG
    if method == "vesic":
        return 2.0 * (Nq(phi_deg) + 1.0) * math.tan(phi)
    if method == "meyerhof":
        return (Nq(phi_deg) - 1.0) * math.tan(1.4 * phi)
    raise ValueError("method must be 'vesic' or 'meyerhof'")


# ---------------------------------------------------------------- ultimate bearing capacity
def terzaghi_qult(c: float, phi_deg: float, gamma: float, B: float, Df: float,
                  shape: str = "strip", L: float | None = None,
                  q: float | None = None, gamma_eff: float | None = None) -> float:
    """Terzaghi ultimate bearing capacity, general shear (Das Eqs. 3.3, 3.7, 3.8).

    strip:   qu = c Nc + q Nq + 0.5 gamma B Ngamma
    square:  qu = 1.3 c Nc + q Nq + 0.4 gamma B Ngamma
    circle:  qu = 1.3 c Nc + q Nq + 0.3 gamma B Ngamma   (B = diameter)
    rectangle (interpolated): (1 + 0.3 B/L) c Nc + q Nq + 0.5 (1 - 0.2 B/L) gamma B Ngamma
    ``q`` = effective overburden at footing base (default gamma*Df); ``gamma_eff`` = unit weight
    for the N_gamma term (default gamma) -- pass values from :func:`groundwater_correction`.
    Units: stress = c, q; unit weight * length consistent with it.
    """
    q = gamma * Df if q is None else q
    g3 = gamma if gamma_eff is None else gamma_eff
    nc, nq, ng = terzaghi_Nc(phi_deg), terzaghi_Nq(phi_deg), terzaghi_Ngamma(phi_deg)
    if shape == "strip":
        sc, sg = 1.0, 0.5
    elif shape == "square":
        sc, sg = 1.3, 0.4
    elif shape == "circle":
        sc, sg = 1.3, 0.3
    elif shape == "rectangle":
        if not L:
            raise ValueError("L required for rectangle")
        sc, sg = 1.0 + 0.3 * B / L, 0.5 * (1.0 - 0.2 * B / L)
    else:
        raise ValueError("shape must be strip, square, circle or rectangle")
    return sc * c * nc + q * nq + sg * g3 * B * ng


def shape_factors(phi_deg: float, B: float, L: float | None) -> dict:
    """De Beer (1970) shape factors, Das Table 3.4: Fcs = 1 + (B/L)(Nq/Nc), Fqs = 1 + (B/L) tan phi,
    Fgs = 1 - 0.4 B/L. L=None means strip (all 1.0)."""
    if L is None:
        return {"Fcs": 1.0, "Fqs": 1.0, "Fgs": 1.0}
    r = B / L
    return {"Fcs": 1.0 + r * Nq(phi_deg) / Nc(phi_deg),
            "Fqs": 1.0 + r * math.tan(phi_deg * _DEG),
            "Fgs": 1.0 - 0.4 * r}


def depth_factors(phi_deg: float, B: float, Df: float) -> dict:
    """Hansen (1970) depth factors, Das Table 3.4. For Df/B > 1 the ratio is replaced by
    atan(Df/B) in radians. Fgd = 1. phi=0: Fcd = 1 + 0.4 (Df/B), Fqd = 1."""
    r = Df / B
    r = r if r <= 1.0 else math.atan(r)
    phi = phi_deg * _DEG
    if phi_deg <= 0:
        return {"Fcd": 1.0 + 0.4 * r, "Fqd": 1.0, "Fgd": 1.0}
    fqd = 1.0 + 2.0 * math.tan(phi) * (1.0 - math.sin(phi)) ** 2 * r
    fcd = fqd - (1.0 - fqd) / (Nc(phi_deg) * math.tan(phi))
    return {"Fcd": fcd, "Fqd": fqd, "Fgd": 1.0}


def inclination_factors(phi_deg: float, beta_deg: float) -> dict:
    """Meyerhof (1963)/Hanna & Meyerhof (1981) inclination factors, Das Table 3.4:
    Fci = Fqi = (1 - beta/90)^2, Fgi = (1 - beta/phi)^2 (0 if beta >= phi); beta = load angle
    from vertical."""
    fci = (1.0 - beta_deg / 90.0) ** 2
    if beta_deg <= 0:
        fgi = 1.0
    elif phi_deg <= 0 or beta_deg >= phi_deg:
        fgi = 0.0
    else:
        fgi = (1.0 - beta_deg / phi_deg) ** 2
    return {"Fci": fci, "Fqi": fci, "Fgi": fgi}


def meyerhof_qult(c: float, phi_deg: float, gamma: float, B: float, Df: float,
                  L: float | None = None, beta_deg: float = 0.0, q: float | None = None,
                  gamma_eff: float | None = None, ngamma_method: str = "vesic") -> float:
    """General bearing capacity equation (Meyerhof 1963 form, Das Eq. 3.19):
    qu = c Nc Fcs Fcd Fci + q Nq Fqs Fqd Fqi + 0.5 gamma B Ngamma Fgs Fgd Fgi
    with Prandtl/Reissner Nc, Nq and Vesic (default) or Meyerhof Ngamma, De Beer shape, Hansen
    depth and Meyerhof inclination factors. L=None -> strip. ``q``/``gamma_eff`` as in
    :func:`terzaghi_qult`."""
    q = gamma * Df if q is None else q
    g3 = gamma if gamma_eff is None else gamma_eff
    s, d, i = shape_factors(phi_deg, B, L), depth_factors(phi_deg, B, Df), \
        inclination_factors(phi_deg, beta_deg)
    return (c * Nc(phi_deg) * s["Fcs"] * d["Fcd"] * i["Fci"]
            + q * Nq(phi_deg) * s["Fqs"] * d["Fqd"] * i["Fqi"]
            + 0.5 * g3 * B * Ngamma(phi_deg, ngamma_method) * s["Fgs"] * d["Fgd"] * i["Fgi"])


vesic_qult = meyerhof_qult


def allowable_bearing(qult: float, FS: float, q: float = 0.0, net: bool = False) -> float:
    """Allowable bearing pressure. Gross: qult/FS (Das Eq. 3.11). Net: (qult - q)/FS where q is
    the overburden at the base (Das Eq. 3.13)."""
    if FS <= 0:
        raise ValueError("FS must be > 0")
    return (qult - q) / FS if net else qult / FS


def groundwater_correction(Df: float, B: float, water_depth: float, gamma: float,
                           gamma_sat: float, gamma_w: float = 9.81) -> tuple[float, float]:
    """Water-table effect on the bearing capacity terms (Das Sec. 3.5, Cases I-III).

    Returns (q, gamma_eff): the effective overburden at the base and the unit weight to use
    in the 0.5 gamma B Ngamma term. ``water_depth`` is measured from the ground surface.
    Case I  (water above base, depth D1): q = D1 gamma + (Df - D1) gamma', gamma_eff = gamma'.
    Case II (0 <= d <= B below base):     q = gamma Df, gamma_eff = gamma' + (d/B)(gamma - gamma').
    Case III (d > B):                     no correction. Pass gamma_w = 62.4 for pcf.
    """
    gp = gamma_sat - gamma_w
    if water_depth <= Df:
        d1 = max(water_depth, 0.0)
        return d1 * gamma + (Df - d1) * gp, gp
    d = water_depth - Df
    if d <= B:
        return gamma * Df, gp + (d / B) * (gamma - gp)
    return gamma * Df, gamma


# ---------------------------------------------------------------- consolidation settlement
def _layer_settlement(H: float, e0: float, Cc: float, Cr: float, s0: float, sp: float,
                      ds: float) -> float:
    """One (sub)layer, Das Eqs. 11.37-11.39; sp = preconsolidation pressure (>= s0)."""
    sp = max(sp, s0)
    k = H / (1.0 + e0)
    sf = s0 + ds
    if sf <= s0:
        return 0.0
    if sp <= s0 * (1 + 1e-9):                      # normally consolidated
        return k * Cc * math.log10(sf / s0)
    if sf <= sp:                                   # overconsolidated, stays on recompression line
        return k * Cr * math.log10(sf / s0)
    return k * (Cr * math.log10(sp / s0) + Cc * math.log10(sf / sp))


def consolidation_settlement(layers: list[dict], dsigma: float | Callable[[float], float],
                             n_sub: int = 1) -> float:
    """Primary consolidation settlement of layered clay (Das Sec. 11.9).

    Each layer dict: ``H`` thickness, ``e0``, ``Cc``, optional ``Cr`` (recompression index,
    default 0; only used when sigma_p > sigma0), ``sigma0`` effective overburden at mid-layer,
    optional ``sigma_p`` (default sigma0 -> normally consolidated), optional ``z_top`` (depth of
    the layer top in the datum used by a callable ``dsigma``; default: layers stacked from z=0)
    and optional ``gamma_eff`` (effective unit weight used to vary sigma0 within sublayers;
    default 0 -> sigma0 constant). ``dsigma`` is a constant stress increase or a function of
    depth z (evaluated at each sublayer mid-depth). ``n_sub`` splits every layer into equal
    sublayers. Returns settlement in the length unit of H.
    """
    total, z_cursor = 0.0, 0.0
    f = dsigma if callable(dsigma) else (lambda _z: float(dsigma))
    for lay in layers:
        H, e0, Cc = lay["H"], lay["e0"], lay["Cc"]
        Cr = lay.get("Cr", 0.0)
        s0_mid, sp = lay["sigma0"], lay.get("sigma_p", lay["sigma0"])
        z_top = lay.get("z_top", z_cursor)
        ge = lay.get("gamma_eff", 0.0)
        z_mid = z_top + H / 2
        h = H / n_sub
        for j in range(n_sub):
            z = z_top + (j + 0.5) * h
            s0 = s0_mid + ge * (z - z_mid)
            total += _layer_settlement(h, e0, Cc, Cr, s0, sp + ge * (z - z_mid), f(z))
        z_cursor = z_top + H
    return total


def time_factor(cv: float, t: float, Hdr: float) -> float:
    """Tv = cv t / Hdr^2 (Das Eq. 11.55). Hdr = longest drainage path (H/2 for double drainage)."""
    return cv * t / Hdr ** 2


def avg_degree_of_consolidation(Tv: float) -> float:
    """Average degree of consolidation U (%) from Tv (Das Eqs. 11.57/11.58):
    U <= 60%: Tv = (pi/4)(U/100)^2 ; U > 60%: Tv = 1.781 - 0.933 log10(100 - U%)."""
    if Tv <= 0:
        return 0.0
    u = 100.0 * math.sqrt(4.0 * Tv / math.pi)
    if u <= 60.0:
        return u
    return 100.0 - 10 ** ((1.781 - Tv) / 0.933)


def time_factor_for_U(U_pct: float) -> float:
    """Tv for a target average degree of consolidation U (%), inverse of
    :func:`avg_degree_of_consolidation`."""
    if not 0 <= U_pct < 100:
        raise ValueError("U must be in [0, 100)")
    if U_pct <= 60.0:
        return math.pi / 4.0 * (U_pct / 100.0) ** 2
    return 1.781 - 0.933 * math.log10(100.0 - U_pct)


def time_for_consolidation(U_pct: float, cv: float, Hdr: float) -> float:
    """t = Tv Hdr^2 / cv for a target U (%). Units: Hdr length, cv length^2/time -> time."""
    return time_factor_for_U(U_pct) * Hdr ** 2 / cv


# ---------------------------------------------------------------- elastic (immediate) settlement
def influence_factor(L_over_B: float, position: str = "center", rigid: bool = False) -> float:
    """Elastic influence factor alpha for a uniformly loaded rectangle on an elastic half-space
    (Das Eq. 5.34 / Harr 1966): centre of a flexible footing
    alpha = (1/pi)[ln((sqrt(1+m^2)+m)/(sqrt(1+m^2)-m)) + m ln((sqrt(1+m^2)+1)/(sqrt(1+m^2)-1))],
    m = L/B; corner = alpha/2; average ~ 0.848 alpha; rigid ~ 0.93 x flexible centre (Das)."""
    m = L_over_B
    r = math.sqrt(1.0 + m * m)
    a = (math.log((r + m) / (r - m)) + m * math.log((r + 1.0) / (r - 1.0))) / math.pi
    if position == "corner":
        a *= 0.5
    elif position == "average":
        a *= 0.848
    elif position != "center":
        raise ValueError("position must be center, corner or average")
    return 0.93 * a if rigid else a


def elastic_settlement(q: float, B: float, Es: float, nu: float, If: float) -> float:
    """Immediate settlement Se = q B (1 - nu^2) If / Es (Das Eq. 5.33, Timoshenko & Goodier).
    q and Es in the same stress unit; result in the unit of B. Get If from
    :func:`influence_factor`."""
    return q * B * (1.0 - nu * nu) * If / Es


# ---------------------------------------------------------------- stress increase
def stress_increase_2to1(q: float, B: float, L: float, z: float) -> float:
    """2:1 approximate stress increase under a B x L footing at depth z below the base:
    dsigma = q B L / ((B + z)(L + z)) (Das Sec. 5.4, "2:1 method")."""
    return q * B * L / ((B + z) * (L + z))


def boussinesq_I(m: float, n: float) -> float:
    """Boussinesq influence factor at the corner of a uniformly loaded rectangle,
    m = B/z, n = L/z (Newmark 1935; Das Eq. 10.33). Symmetric in m, n."""
    m2, n2 = m * m, n * n
    s = math.sqrt(m2 + n2 + 1.0)
    t1 = (2.0 * m * n * s / (m2 + n2 + m2 * n2 + 1.0)) * (m2 + n2 + 2.0) / (m2 + n2 + 1.0)
    den = m2 + n2 + 1.0 - m2 * n2
    t2 = math.atan(2.0 * m * n * s / den) if den != 0 else math.pi / 2
    if den < 0:
        t2 += math.pi
    return (t1 + t2) / (4.0 * math.pi)


def stress_increase_rect_corner(q: float, B: float, L: float, z: float) -> float:
    """Boussinesq stress increase below the corner of a B x L uniformly loaded area at depth z."""
    if z <= 0:
        return q
    return q * boussinesq_I(B / z, L / z)


def stress_increase_rect_center(q: float, B: float, L: float, z: float) -> float:
    """Boussinesq stress increase below the centre of a B x L area: 4 x corner of (B/2 x L/2)
    (Das Eq. 10.34)."""
    return 4.0 * stress_increase_rect_corner(q, B / 2.0, L / 2.0, z)


# ---------------------------------------------------------------- aggregate (stone) piers
def aggregate_pier_composite_modulus(Es_matrix: float, Es_pier: float, area_ratio: float) -> float:
    """Equal-strain composite modulus of the reinforced zone:
    E_comp = Ra E_pier + (1 - Ra) E_matrix (unit-cell / stiffness-ratio method, Lawton & Fox 1994;
    Barksdale & Bachus 1983 FHWA/RD-83/026)."""
    if not 0 < area_ratio < 1:
        raise ValueError("area_ratio must be in (0, 1)")
    return area_ratio * Es_pier + (1.0 - area_ratio) * Es_matrix


def aggregate_pier_stress_split(q: float, Es_matrix: float, Es_pier: float,
                                area_ratio: float) -> tuple[float, float]:
    """Stress on pier and matrix under a rigid footing by the stiffness-ratio method
    (Lawton & Fox 1994): Rs = E_pier/E_matrix, q_pier = q Rs / (Ra Rs - Ra + 1),
    q_matrix = q / (Ra Rs - Ra + 1). Satisfies Ra q_pier + (1 - Ra) q_matrix = q."""
    rs = Es_pier / Es_matrix
    den = area_ratio * rs - area_ratio + 1.0
    return q * rs / den, q / den


def aggregate_pier_settlement(q: float, B: float, Es_matrix: float, Es_pier: float,
                              area_ratio: float, depth: float, L: float | None = None,
                              spread: bool = True, Es_lower: float | None = None,
                              lower_thickness: float | None = None, n_sub: int = 20) -> dict:
    """Footing settlement on aggregate piers by the unit-cell / stiffness-ratio method.

    SIMPLIFICATION (documented): the reinforced "upper zone" (pier length = ``depth``) is treated as
    an equal-strain composite with modulus :func:`aggregate_pier_composite_modulus`; the stress
    at depth z is q (``spread=False``) or the 2:1 spread stress (``spread=True``); upper-zone
    settlement = sum(dsigma(z) dz / E_comp). The "lower zone" below the pier tips (thickness
    ``lower_thickness``, default 2B) is elastic with ``Es_lower`` (None -> ignored) using 2:1
    stress from the footing base. Pier bulging, the stress concentration at the pier top and
    time-dependent matrix consolidation are not modelled; for proprietary systems use the
    supplier's stiffness-modulus (k_p from a modulus test) design. Refs: Lawton & Fox 1994;
    Fox & Cowell 1998 (Geopier reference manual); Barksdale & Bachus 1983.
    Units: q and E in one stress unit, lengths in one length unit. Returns dict with
    ``E_comp``, ``q_pier``, ``q_matrix``, ``upper``, ``lower``, ``total``.
    """
    L = B if L is None else L
    ec = aggregate_pier_composite_modulus(Es_matrix, Es_pier, area_ratio)
    qp, qm = aggregate_pier_stress_split(q, Es_matrix, Es_pier, area_ratio)

    def ds(z: float) -> float:
        return stress_increase_2to1(q, B, L, z) if spread else q

    h = depth / n_sub
    upper = sum(ds((j + 0.5) * h) * h for j in range(n_sub)) / ec
    lower = 0.0
    if Es_lower:
        lt = 2.0 * B if lower_thickness is None else lower_thickness
        hl = lt / n_sub
        lower = sum(stress_increase_2to1(q, B, L, depth + (j + 0.5) * hl) * hl
                    for j in range(n_sub)) / Es_lower
    return {"E_comp": ec, "q_pier": qp, "q_matrix": qm, "upper": upper, "lower": lower,
            "total": upper + lower}


# ---------------------------------------------------------------- compaction acceptance
def dry_density_from_wet(wet_density: float, w_pct: float) -> float:
    """gamma_d = gamma_wet / (1 + w), w in percent (basic phase relation, Das Ch. 3 / Ch. 6)."""
    return wet_density / (1.0 + w_pct / 100.0)


def proctor_acceptance(field_dry_density: float, max_dry_density: float, spec_pct: float = 95.0,
                       w_field: float | None = None, w_opt: float | None = None,
                       w_window: tuple[float, float] = (-2.0, 2.0)) -> dict:
    """Field compaction acceptance against a Proctor reference (ASTM D698 / D1557 max dry density;
    ASTM D6938 nuclear or D1556 sand-cone field density).

    Relative compaction % = field dry density / max dry density x 100 >= ``spec_pct``.
    Moisture check (if ``w_field`` and ``w_opt`` given, both in %): w_opt + window[0] <= w_field
    <= w_opt + window[1]. Returns dict ``pct, density_ok, moisture_ok, ok``.
    """
    pct = 100.0 * field_dry_density / max_dry_density
    density_ok = pct >= spec_pct - 1e-9
    if w_field is None or w_opt is None:
        moisture_ok = True
    else:
        moisture_ok = w_opt + w_window[0] - 1e-9 <= w_field <= w_opt + w_window[1] + 1e-9
    return {"pct": pct, "density_ok": density_ok, "moisture_ok": moisture_ok,
            "ok": density_ok and moisture_ok}


def lift_thickness_ok(loose_thickness: float, max_loose: float) -> bool:
    """Loose lift thickness within the specified maximum (typically 8 in / 200 mm loose for
    fine-grained fill, 12 in for granular with heavy rollers)."""
    return loose_thickness <= max_loose + 1e-9


def tests_required(quantity: float, quantity_per_test: float, lifts: int = 1,
                   minimum_per_lift: int = 1) -> int:
    """Number of field density tests: lifts x max(minimum, ceil(quantity / quantity_per_test)).
    ``quantity`` may be volume (cy, m3) or area per lift (sf, m2) as long as the spec's
    frequency uses the same basis."""
    per_lift = max(minimum_per_lift, math.ceil(quantity / quantity_per_test - 1e-9))
    return lifts * per_lift


# ---------------------------------------------------------------- uplift and basal stability
def uplift_check(area: float, weight: float, head_above_base: float, gamma_w: float = 9.81,
                 friction: float = 0.0, FS_req: float = 1.1) -> dict:
    """Hydrostatic uplift on a buried slab/structure: U = gamma_w x head x area;
    FS = (weight + friction) / U (ASCE 7-22 Sec. 2.4.1 / IBC 1807.1 practice, FS >= 1.1 typical
    with dead load only). Units: gamma_w 9.81 kN/m3 or 62.4 pcf."""
    u = gamma_w * head_above_base * area
    fs = math.inf if u <= 0 else (weight + friction) / u
    return {"uplift": u, "FS": fs, "ok": fs >= FS_req}


def blowin_check(t_plug: float, gamma_plug: float, head_above_plug_base: float,
                 gamma_w: float = 9.81, FS_req: float = 1.2) -> dict:
    """Bottom blow-in (uplift) of an excavation whose base is a low-permeability plug over a
    confined aquifer: FS = gamma_plug t / (gamma_w h_p), h_p = piezometric head above the base
    of the plug (NAVFAC DM-7.2 / Terzaghi 1943). Dewater or thicken the plug if FS < FS_req."""
    u = gamma_w * head_above_plug_base
    fs = math.inf if u <= 0 else gamma_plug * t_plug / u
    return {"uplift_pressure": u, "resisting_pressure": gamma_plug * t_plug, "FS": fs,
            "ok": fs >= FS_req}


def basal_heave_check(su: float, gamma: float, H: float, B: float, L: float | None = None,
                      q: float = 0.0, FS_req: float = 1.5) -> dict:
    """Basal heave of a braced excavation in clay (Terzaghi 1943 / Bjerrum & Eide 1956 form):
    FS = Nc su / (gamma H + q), with Skempton's Nc = 5 (1 + 0.2 B/L)(1 + 0.2 H/B), H/B capped
    at 2.5 (NAVFAC DM-7.2 Ch. 1; Nc max 7.5 for a strip). H = excavation depth, B = width,
    L = length (None -> strip), q = surcharge. Typical FS_req 1.5."""
    bl = 0.0 if L is None else B / L
    hb = min(H / B, 2.5)
    nc = 5.0 * (1.0 + 0.2 * bl) * (1.0 + 0.2 * hb)
    drive = gamma * H + q
    fs = nc * su / drive
    return {"Nc": nc, "FS": fs, "ok": fs >= FS_req}


# ---------------------------------------------------------------- Rankine and cantilever sheet pile
def rankine_Ka(phi_deg: float) -> float:
    """Rankine active coefficient tan^2(45 - phi/2), level backfill (Das Eq. 7.12)."""
    return math.tan((45.0 - phi_deg / 2.0) * _DEG) ** 2


def rankine_Kp(phi_deg: float) -> float:
    """Rankine passive coefficient tan^2(45 + phi/2), level backfill (Das Eq. 7.22)."""
    return math.tan((45.0 + phi_deg / 2.0) * _DEG) ** 2


def cantilever_sheetpile_embedment(H: float, phi_deg: float, gamma: float,
                                   FS_passive: float = 1.5, q: float = 0.0,
                                   increase: float = 0.20) -> dict:
    """Embedment of a cantilever sheet pile in homogeneous dry cohesionless soil by the
    *simplified* free-earth method (USS Steel Sheet Piling Design Manual; Das Sec. 9.5 "approximate
    method"): moments about the toe of Rankine active pressure on the retained side over (H + D)
    (including surcharge q) and passive pressure reduced by FS_passive over D:

        Ka [gamma (H+D)^3 / 6 + q (H+D)^2 / 2]  =  (Kp / FS) gamma D^3 / 6

    solved by bisection for D; D_design = (1 + increase) D (20-40% customary to cover the toe
    reaction that the simplified method ignores). Groundwater and layering are not included --
    use the full method for final design. Returns dict ``D, D_design, Ka, Kp``."""
    ka, kp = rankine_Ka(phi_deg), rankine_Kp(phi_deg)
    kpd = kp / FS_passive
    if kpd <= ka:
        raise ValueError("Kp/FS must exceed Ka for a solution")

    def resid(D: float) -> float:
        return ka * (gamma * (H + D) ** 3 / 6.0 + q * (H + D) ** 2 / 2.0) - kpd * gamma * D ** 3 / 6.0

    lo, hi = 0.0, H
    while resid(hi) > 0:
        hi *= 2.0
        if hi > 1e4 * H:
            raise ValueError("no embedment found")
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if resid(mid) > 0:
            lo = mid
        else:
            hi = mid
    D = 0.5 * (lo + hi)
    return {"D": D, "D_design": (1.0 + increase) * D, "Ka": ka, "Kp": kp}
