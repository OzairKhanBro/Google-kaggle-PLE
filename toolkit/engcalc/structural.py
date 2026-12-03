"""Structural helpers: ASCE 7-22 seismic/wind, diaphragms, shear walls, load combinations,
AISC 360-22 beam flexure, steel deck diaphragm capacity, footing bearing, ACI 318-19 shear/bearing.

All functions take plain floats in US customary units stated in the parameter names
(kip, ft, in, ksi, psi, psf, plf). Convert with ``toolkit.engcalc.units`` when needed.
Every function returns either a float or a dict of named results so the caller can cite
intermediate values in a calculation memo.
"""

from __future__ import annotations

import csv
import math
from functools import lru_cache
from pathlib import Path

_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
_RISK = ("I", "II", "III", "IV")


def _risk_index(risk_category: str) -> int:
    rc = str(risk_category).strip().upper()
    if rc not in _RISK:
        raise ValueError(f"risk_category must be one of {_RISK}, got {risk_category!r}")
    return _RISK.index(rc)


# ============================================================================ ASCE 7-22 seismic
def importance_factors(risk_category: str) -> dict:
    """Importance factors by risk category, ASCE 7-22 Table 1.5-2.

    Returns ``{"Ie": seismic, "Is": snow, "Ii_thickness": ice thickness, "Ii_wind": wind-on-ice}``.
    ASCE 7-16/22 have no wind importance factor (wind speed maps are per risk category).
    """
    i = _risk_index(risk_category)
    return {
        "Ie": (1.00, 1.00, 1.25, 1.50)[i],
        "Is": (0.80, 1.00, 1.10, 1.20)[i],
        "Ii_thickness": (0.80, 1.00, 1.15, 1.25)[i],
        "Ii_wind": 1.00,
    }


def seismic_design_category(SDS: float, SD1: float, risk_category: str, S1: float | None = None) -> str:
    """Seismic design category per ASCE 7-22 §11.6, Tables 11.6-1 (SDS) and 11.6-2 (SD1).

    The more severe of the two tables governs. If ``S1`` (mapped MCE_R 1-s value, g) is given and
    S1 >= 0.75, the category is E (RC I-III) or F (RC IV) per §11.6. SDS, SD1 in g.
    """
    i = _risk_index(risk_category)
    if S1 is not None and S1 >= 0.75:
        return "F" if i == 3 else "E"
    high = i == 3  # risk category IV column

    def from_sds(v: float) -> str:
        if v < 0.167:
            return "A"
        if v < 0.33:
            return "C" if high else "B"
        if v < 0.50:
            return "D" if high else "C"
        return "D"

    def from_sd1(v: float) -> str:
        if v < 0.067:
            return "A"
        if v < 0.133:
            return "C" if high else "B"
        if v < 0.20:
            return "D" if high else "C"
        return "D"

    return max(from_sds(SDS), from_sd1(SD1))


def asce7_approximate_period(hn_ft: float, structure_type: str = "other") -> float:
    """Approximate fundamental period Ta = Ct*hn^x, ASCE 7-22 Eq. 12.8-8 / Table 12.8-2.

    ``structure_type``: ``steel_mrf`` (0.028, 0.8), ``concrete_mrf`` (0.016, 0.9),
    ``steel_ebf`` or ``steel_brb`` (0.03, 0.75), ``other`` (0.02, 0.75). hn in ft; returns seconds.
    """
    table = {"steel_mrf": (0.028, 0.8), "concrete_mrf": (0.016, 0.9), "steel_ebf": (0.03, 0.75),
             "steel_brb": (0.03, 0.75), "other": (0.02, 0.75)}
    if structure_type not in table:
        raise ValueError(f"structure_type must be one of {sorted(table)}")
    Ct, x = table[structure_type]
    return Ct * hn_ft**x


def asce7_seismic_cs(SDS: float, SD1: float, T_s: float, R: float, Ie: float,
                     TL_s: float = 8.0, S1: float | None = None) -> dict:
    """Seismic response coefficient Cs, ASCE 7-22 §12.8.1.1 (Eq. 12.8-2 through 12.8-6).

    SDS, SD1, S1 in g; T_s = fundamental period (s); TL_s = long-period transition (s).
    Cs = SDS/(R/Ie) (12.8-2), capped by SD1/(T*R/Ie) for T <= TL (12.8-3) or
    SD1*TL/(T^2*R/Ie) for T > TL (12.8-4); floor max(0.044*SDS*Ie, 0.01) (12.8-5) and, when
    S1 >= 0.6 g, 0.5*S1/(R/Ie) (12.8-6). Returns dict with Cs, Cs_max, Cs_min and ``governing``.
    """
    if T_s <= 0 or R <= 0 or Ie <= 0:
        raise ValueError("T_s, R and Ie must be positive")
    r_ie = R / Ie
    cs_basic = SDS / r_ie
    if T_s <= TL_s:
        cs_max, eq_max = SD1 / (T_s * r_ie), "12.8-3"
    else:
        cs_max, eq_max = SD1 * TL_s / (T_s**2 * r_ie), "12.8-4"
    cs_min, eq_min = max(0.044 * SDS * Ie, 0.01), "12.8-5"
    if S1 is not None and S1 >= 0.6:
        cs_min_6 = 0.5 * S1 / r_ie
        if cs_min_6 > cs_min:
            cs_min, eq_min = cs_min_6, "12.8-6"
    if cs_basic <= cs_max:
        cs, governing = cs_basic, "12.8-2"
    else:
        cs, governing = cs_max, eq_max
    if cs < cs_min:
        cs, governing = cs_min, eq_min
    return {"Cs": cs, "Cs_basic": cs_basic, "Cs_max": cs_max, "Cs_min": cs_min,
            "governing": governing, "R_over_Ie": r_ie}


def asce7_base_shear(Cs: float, W_kip: float) -> float:
    """Seismic base shear V = Cs*W, ASCE 7-22 Eq. 12.8-1. W = effective seismic weight (kip)."""
    return Cs * W_kip


def asce7_vertical_distribution(V_kip: float, w_kip: list[float], h_ft: list[float], T_s: float) -> dict:
    """Equivalent lateral force vertical distribution, ASCE 7-22 §12.8.3 (Eq. 12.8-11, 12.8-12).

    Fx = Cvx*V with Cvx = wx*hx^k / sum(wi*hi^k); k = 1 for T <= 0.5 s, 2 for T >= 2.5 s,
    linear interpolation between. Levels are listed bottom to top. Returns ``Fx_kip`` (per level),
    ``Vx_kip`` (story shear just below each level, i.e. cumulative from the top) and ``k``.
    """
    if len(w_kip) != len(h_ft) or not w_kip:
        raise ValueError("w_kip and h_ft must be non-empty lists of equal length")
    if T_s <= 0.5:
        k = 1.0
    elif T_s >= 2.5:
        k = 2.0
    else:
        k = 1.0 + (T_s - 0.5) / 2.0
    wh = [w * h**k for w, h in zip(w_kip, h_ft)]
    total = sum(wh)
    Fx = [V_kip * x / total for x in wh]
    Vx, run = [], 0.0
    for f in reversed(Fx):
        run += f
        Vx.append(run)
    Vx.reverse()
    return {"k": k, "Cvx": [x / total for x in wh], "Fx_kip": Fx, "Vx_kip": Vx}


# ============================================================================ ASCE 7 wind
def wind_qz(V_mph: float, Kz: float, Kzt: float, Kd: float = 1.0, Ke: float = 1.0) -> float:
    """Velocity pressure qz = 0.00256*Kz*Kzt*Kd*Ke*V^2 (psf), ASCE 7-16 Eq. 26.10-1.

    ASCE 7-22 moved Kd out of qz (Eq. 26.10-1 is 0.00256*Kz*Kzt*Ke*V^2) and into the pressure
    equations; leave ``Kd=1.0`` here and pass it to :func:`wind_design_pressure` for the 7-22 form.
    Apply Kd in only one of the two places.
    """
    return 0.00256 * Kz * Kzt * Kd * Ke * V_mph**2


def wind_design_pressure(q_psf: float, G: float, Cp: float, GCpi: float,
                         qi_psf: float | None = None, Kd: float = 1.0) -> float:
    """MWFRS design pressure p = Kd*(q*G*Cp - qi*(GCpi)) (psf), ASCE 7-22 Eq. 27.3-1.

    ``qi`` defaults to ``q`` (qh for enclosed buildings). Sign convention: positive acts toward
    the surface. Use ``Kd=1.0`` if Kd was already included in q (ASCE 7-16 form).
    """
    qi = q_psf if qi_psf is None else qi_psf
    return Kd * (q_psf * G * Cp - qi * GCpi)


# ============================================================================ diaphragms
def diaphragm_shear_simple_span(w_plf: float, L_ft: float, depth_ft: float) -> dict:
    """Simple-span diaphragm under uniform lateral load (beam analogy).

    R = wL/2 (lb), unit shear v = R/depth (plf), M = wL^2/8 (lb-ft), chord force T = M/depth (lb).
    """
    if L_ft <= 0 or depth_ft <= 0:
        raise ValueError("L_ft and depth_ft must be positive")
    R = w_plf * L_ft / 2
    M = w_plf * L_ft**2 / 8
    return {"R_lb": R, "v_plf": R / depth_ft, "M_lbft": M, "chord_lb": M / depth_ft}


def flexible_diaphragm_reactions(w_plf: float, line_positions_ft: list[float]) -> list[float]:
    """Reactions (lb) at vertical-element lines for a flexible diaphragm (ASCE 7-22 §12.3.1.1).

    The diaphragm is treated as simple spans between consecutive lines; each line gets half of
    the adjacent spans (tributary width). ``line_positions_ft`` must be sorted ascending.
    """
    xs = list(line_positions_ft)
    if len(xs) < 2 or any(b <= a for a, b in zip(xs, xs[1:])):
        raise ValueError("need >= 2 ascending line positions")
    R = []
    for i, _ in enumerate(xs):
        left = (xs[i] - xs[i - 1]) if i > 0 else 0.0
        right = (xs[i + 1] - xs[i]) if i < len(xs) - 1 else 0.0
        R.append(w_plf * (left + right) / 2)
    return R


def flexible_diaphragm_unit_shears(w_plf: float, line_positions_ft: list[float],
                                   depth_ft: float) -> list[tuple[float, float]]:
    """Diaphragm unit shear (plf) on the (left, right) side of each line, flexible diaphragm.

    Each side carries the simple-span reaction of the adjacent span, w*span/2, divided by depth.
    """
    xs = list(line_positions_ft)
    flexible_diaphragm_reactions(w_plf, xs)  # validation
    out = []
    for i, _ in enumerate(xs):
        left = w_plf * (xs[i] - xs[i - 1]) / 2 / depth_ft if i > 0 else 0.0
        right = w_plf * (xs[i + 1] - xs[i]) / 2 / depth_ft if i < len(xs) - 1 else 0.0
        out.append((left, right))
    return out


# ============================================================================ shear walls
def shear_wall_loads_by_length(V_line: float, wall_lengths_ft: list[float]) -> dict:
    """Distribute a line shear to walls on that line in proportion to wall length.

    Equal-unit-shear assumption used for wood/CFS walls of the same construction on one line
    (SDPWS 4.3.3.4 style). Returns wall forces (same unit as V) and unit shears (V-unit per ft).
    """
    total = sum(wall_lengths_ft)
    if total <= 0:
        raise ValueError("wall lengths must sum to a positive value")
    forces = [V_line * L / total for L in wall_lengths_ft]
    return {"wall_forces": forces, "unit_shears": [f / L for f, L in zip(forces, wall_lengths_ft)]}


def shear_wall_loads_by_stiffness(V: float, stiffnesses: list[float]) -> list[float]:
    """Rigid-diaphragm direct shear: F_i = V*k_i/sum(k), no torsion (ASCE 7-22 §12.3.1.2 context)."""
    K = sum(stiffnesses)
    if K <= 0:
        raise ValueError("stiffnesses must sum to a positive value")
    return [V * k / K for k in stiffnesses]


def rigid_diaphragm_wall_forces(V: float, x_load: float, walls: list[tuple[float, float]]) -> dict:
    """Rigid diaphragm with torsion, walls parallel to the load only (one-direction simplification).

    ``walls`` = [(x_ft, k)]. Centre of rigidity x_cr = sum(k x)/sum(k); e = x_load - x_cr;
    T = V*e; J = sum(k (x - x_cr)^2); F_i = V k_i/K + T k_i (x_i - x_cr)/J.
    Walls perpendicular to the load (which also resist torsion) are ignored, so the torsional
    share is conservative. Accidental torsion (§12.8.4.2) must be added to ``x_load`` by the caller.
    """
    K = sum(k for _, k in walls)
    if K <= 0:
        raise ValueError("stiffnesses must sum to a positive value")
    x_cr = sum(x * k for x, k in walls) / K
    e = x_load - x_cr
    T = V * e
    J = sum(k * (x - x_cr) ** 2 for x, k in walls)
    direct = [V * k / K for _, k in walls]
    torsional = [T * k * (x - x_cr) / J if J > 0 else 0.0 for x, k in walls]
    return {"x_cr": x_cr, "e": e, "T": T, "J": J, "direct": direct, "torsional": torsional,
            "forces": [d + t for d, t in zip(direct, torsional)]}


# ============================================================================ load combinations
def load_combinations(D: float = 0.0, L: float = 0.0, Lr: float = 0.0, S: float = 0.0, R: float = 0.0,
                      W: float = 0.0, Eh: float = 0.0, Ev: float = 0.0, method: str = "LRFD") -> dict:
    """Basic load combinations, ASCE 7-22 §2.3.1/2.3.6 (LRFD) and §2.4.1/2.4.5 (ASD).

    Inputs are load *effects* of the same kind (e.g. kip, kip-ft, ksf) with their signs; W and Eh
    may be negative to represent uplift/reversal. ``Eh`` = horizontal seismic effect (rho*QE) and
    ``Ev`` = vertical seismic effect (0.2*SDS*D, §12.4.2.2), passed separately so the 0.9D/0.6D
    combinations subtract Ev correctly. "(Lr or S or R)" is taken as the largest of the three.
    Returns ``combinations`` (list of {name, value}), ``max``/``governing`` and ``min``/``governing_min``.
    """
    m = method.upper()
    LSR = max(Lr, S, R)
    if m == "LRFD":
        combos = [
            ("1.4D", 1.4 * D),
            ("1.2D + 1.6L + 0.5(Lr or S or R)", 1.2 * D + 1.6 * L + 0.5 * LSR),
            ("1.2D + 1.6(Lr or S or R) + (L or 0.5W)", 1.2 * D + 1.6 * LSR + max(L, 0.5 * W)),
            ("1.2D + 1.0W + L + 0.5(Lr or S or R)", 1.2 * D + 1.0 * W + L + 0.5 * LSR),
            ("0.9D + 1.0W", 0.9 * D + 1.0 * W),
            ("1.2D + Ev + Eh + L + 0.2S", 1.2 * D + Ev + Eh + L + 0.2 * S),
            ("0.9D - Ev + Eh", 0.9 * D - Ev + Eh),
        ]
    elif m == "ASD":
        combos = [
            ("D", D),
            ("D + L", D + L),
            ("D + (Lr or S or R)", D + LSR),
            ("D + 0.75L + 0.75(Lr or S or R)", D + 0.75 * L + 0.75 * LSR),
            ("D + 0.6W", D + 0.6 * W),
            ("D + 0.75L + 0.75(0.6W) + 0.75(Lr or S or R)", D + 0.75 * L + 0.75 * 0.6 * W + 0.75 * LSR),
            ("0.6D + 0.6W", 0.6 * D + 0.6 * W),
            ("D + 0.7Ev + 0.7Eh", D + 0.7 * Ev + 0.7 * Eh),
            ("D + 0.525Ev + 0.525Eh + 0.75L + 0.75S", D + 0.525 * Ev + 0.525 * Eh + 0.75 * L + 0.75 * S),
            ("0.6D - 0.7Ev + 0.7Eh", 0.6 * D - 0.7 * Ev + 0.7 * Eh),
        ]
    else:
        raise ValueError("method must be 'LRFD' or 'ASD'")
    rows = [{"name": n, "value": v} for n, v in combos]
    hi = max(rows, key=lambda r: r["value"])
    lo = min(rows, key=lambda r: r["value"])
    return {"method": m, "combinations": rows, "max": hi["value"], "governing": hi["name"],
            "min": lo["value"], "governing_min": lo["name"]}


# ============================================================================ AISC shapes
_NUMERIC = ("W", "A", "d", "bf", "tw", "tf", "Ix", "Sx", "rx", "Zx", "Iy", "Sy", "ry", "Zy", "J", "Cw", "C", "xbar")


def _normalise_shape(name: str) -> str:
    return name.replace(" ", "").upper()


@lru_cache(maxsize=1)
def aisc_shapes() -> dict[str, dict]:
    """All shapes in ``toolkit/data/aisc_shapes_v16.csv`` keyed by normalised name (e.g. ``W12X26``).

    Source: AISC Shapes Database v16.0 (Manual 16th ed., Table 1-1 W, 1-5 C, 1-11/1-12/1-13 HSS),
    values at manual precision. Units: in, in2, in3, in4, in6, lb/ft. Missing cells are ``None``.
    """
    path = _DATA_DIR / "aisc_shapes_v16.csv"
    with path.open(newline="") as fh:
        reader = csv.DictReader(line for line in fh if not line.startswith("#"))
        out = {}
        for row in reader:
            rec = {"type": row["type"], "shape": row["shape"]}
            for k in _NUMERIC:
                v = row.get(k, "")
                rec[k] = float(v) if v not in ("", None) else None
            out[_normalise_shape(row["shape"])] = rec
    return out


def aisc_shape(name: str) -> dict:
    """Section properties for one AISC shape (case/space-insensitive, e.g. ``"W12x26"``).

    Raises KeyError if the shape is not in the shipped subset (W8-W36, common HSS and C).
    """
    key = _normalise_shape(name)
    try:
        return dict(aisc_shapes()[key])
    except KeyError:
        raise KeyError(f"{name!r} not in toolkit/data/aisc_shapes_v16.csv") from None


# ============================================================================ AISC 360-22 flexure
def steel_beam_flexure(shape: str | dict, Fy_ksi: float, Lb_ft: float, Cb: float = 1.0,
                       E_ksi: float = 29000.0) -> dict:
    """Nominal flexural strength of a doubly symmetric W-shape bent about its strong axis.

    AISC 360-22 Chapter F: F2 (compact) yielding Mp = Fy*Zx (F2-1) and lateral-torsional buckling
    (F2-2, F2-3) with Lp (F2-5), Lr (F2-6), rts (F2-7), c = 1; F3 flange local buckling for
    noncompact flanges (F3-1). Compactness per Table B4.1b (cases 10 and 15). Slender flanges or
    noncompact/slender webs raise ValueError (not covered). ``shape`` is a name or an
    :func:`aisc_shape` dict. Returns kip-ft: Mp, Mn, phiMn (phi = 0.90), Mn/Omega (Omega = 1.67),
    plus Lp_ft, Lr_ft, rts_in, ho_in, ``limit_state`` and ``compact``.
    """
    s = aisc_shape(shape) if isinstance(shape, str) else shape
    if s["type"] != "W":
        raise ValueError("steel_beam_flexure covers W-shapes only")
    for k in ("Zx", "Sx", "Iy", "ry", "J", "Cw", "d", "tf", "bf", "tw"):
        if s.get(k) is None:
            raise ValueError(f"shape {s['shape']} lacks {k}")
    Fy, E = Fy_ksi, E_ksi
    Zx, Sx, Iy, ry, J, Cw, d, tf, bf, tw = (s[k] for k in ("Zx", "Sx", "Iy", "ry", "J", "Cw", "d", "tf", "bf", "tw"))
    sqrtEFy = math.sqrt(E / Fy)
    lam_f = bf / (2 * tf)
    lam_pf, lam_rf = 0.38 * sqrtEFy, 1.0 * sqrtEFy
    h_over_tw = (d - 2 * tf) / tw  # h without fillets: slightly conservative vs tabulated h/tw
    if h_over_tw > 3.76 * sqrtEFy:
        raise ValueError("web is not compact; F4/F5 not implemented")
    if lam_f > lam_rf:
        raise ValueError("flange is slender; F3 Eq. F3-2 not implemented")
    compact = lam_f <= lam_pf

    Mp = Fy * Zx  # kip-in
    ho = d - tf
    rts = math.sqrt(math.sqrt(Iy * Cw) / Sx)
    Lp = 1.76 * ry * sqrtEFy
    c = 1.0
    term = 0.7 * Fy / E * Sx * ho / (J * c)
    Lr = 1.95 * rts * E / (0.7 * Fy) * math.sqrt(J * c / (Sx * ho)) * math.sqrt(1 + math.sqrt(1 + 6.76 * term**2))
    Lb = Lb_ft * 12.0

    if Lb <= Lp:
        Mn_ltb, state = Mp, "yielding"
    elif Lb <= Lr:
        Mn_ltb = Cb * (Mp - (Mp - 0.7 * Fy * Sx) * (Lb - Lp) / (Lr - Lp))
        state = "inelastic_LTB"
        if Mn_ltb >= Mp:
            Mn_ltb, state = Mp, "yielding"
    else:
        slr = Lb / rts
        Fcr = Cb * math.pi**2 * E / slr**2 * math.sqrt(1 + 0.078 * J * c / (Sx * ho) * slr**2)
        Mn_ltb, state = Fcr * Sx, "elastic_LTB"
        if Mn_ltb >= Mp:
            Mn_ltb, state = Mp, "yielding"
    Mn = Mn_ltb
    if not compact:
        Mn_flb = Mp - (Mp - 0.7 * Fy * Sx) * (lam_f - lam_pf) / (lam_rf - lam_pf)
        if Mn_flb < Mn:
            Mn, state = Mn_flb, "flange_local_buckling"
    return {"shape": s["shape"], "Mp_kipft": Mp / 12, "Mn_kipft": Mn / 12, "phiMn_kipft": 0.9 * Mn / 12,
            "Mn_over_Omega_kipft": Mn / 1.67 / 12, "Lp_ft": Lp / 12, "Lr_ft": Lr / 12, "rts_in": rts,
            "ho_in": ho, "Cb": Cb, "limit_state": state, "compact": compact,
            "bf_2tf": lam_f, "h_tw": h_over_tw}


# ============================================================================ steel deck diaphragm
# Allowable (ASD) diaphragm shear, plf, at the 5 ft reference span, for 1.5 in deep 1.5B/1.5F
# roof deck with #12 screws at supports and #10 side-lap screws. Keys: gage -> pattern -> side-lap
# spacing (in). SIMPLIFIED APPROXIMATION representative of manufacturer/SDI DDM04-style tables;
# it is NOT a published table and must be replaced by the project deck's ICC-ES/SDI values for
# final design.
_DECK_TABLE = {
    22: {"36/4": {36: 185, 24: 250, 12: 385}, "36/5": {36: 240, 24: 300, 12: 440}, "36/7": {36: 330, 24: 390, 12: 530}},
    20: {"36/4": {36: 230, 24: 310, 12: 470}, "36/5": {36: 295, 24: 370, 12: 540}, "36/7": {36: 410, 24: 480, 12: 650}},
    18: {"36/4": {36: 290, 24: 390, 12: 590}, "36/5": {36: 370, 24: 465, 12: 675}, "36/7": {36: 515, 24: 605, 12: 815}},
}
_DECK_REF_SPAN_FT = 5.0
_DECK_OMEGA, _DECK_PHI = 2.0, 0.70


def deck_diaphragm_capacity(gage: int, support_pattern: str, sidelap_spacing_in: int, span_ft: float,
                            deck_type: str = "1.5B") -> dict:
    """Allowable steel roof deck diaphragm shear (plf), simplified SDI-style table lookup.

    SIMPLIFIED APPROXIMATION: the embedded table (:data:`_DECK_TABLE`) is representative of
    published catalog values (SDI Diaphragm Design Manual DDM04 / manufacturer ICC-ES reports)
    for 1.5B and 1.5F deck, 22/20/18 ga, #12 support screws in 36/4, 36/5 or 36/7 patterns and
    #10 side-lap screws at 36, 24 or 12 in o.c. Values are scaled from the 5 ft reference span by
    sqrt(5/span) for 4 ft <= span <= 8 ft (fastener-governed shear falls with span). The LRFD value
    assumes Omega = 2.0 and phi = 0.70 (AISI S310 screw-fastened order of magnitude), so
    q_design_lrfd = 1.4*q_allow. Diaphragm stiffness G' is not provided. Use for preliminary
    sizing and memos only; cite the real table in the deliverable.
    """
    if deck_type.upper() not in ("1.5B", "1.5F"):
        raise ValueError("deck_type must be '1.5B' or '1.5F'")
    try:
        q_ref = _DECK_TABLE[int(gage)][support_pattern][int(sidelap_spacing_in)]
    except KeyError:
        raise ValueError("table covers gage 22/20/18, patterns 36/4, 36/5, 36/7, side-laps 36/24/12 in") from None
    if not 4.0 <= span_ft <= 8.0:
        raise ValueError("span_ft must be within 4 to 8 ft for this simplified table")
    factor = math.sqrt(_DECK_REF_SPAN_FT / span_ft)
    q_allow = q_ref * factor
    return {"q_allow_plf": q_allow, "q_nominal_plf": q_allow * _DECK_OMEGA,
            "q_design_lrfd_plf": q_allow * _DECK_OMEGA * _DECK_PHI, "span_factor": factor,
            "q_ref_plf": q_ref, "Omega": _DECK_OMEGA, "phi": _DECK_PHI,
            "source": "Simplified approximation of SDI DDM04-style tables for 1.5B/1.5F deck; verify "
                      "against the specified deck's ICC-ES report before final design."}


# ============================================================================ footings
def footing_bearing_check(P_kip: float, M_kipft: float, B_ft: float, L_ft: float, q_allow_ksf: float) -> dict:
    """Bearing pressure under a rectangular footing with uniaxial moment about the B axis.

    e = M/P. Inside the kern (e <= L/6): q = P/(BL)*(1 +/- 6e/L). Outside the kern a triangular
    distribution is assumed with no tension: contact length 3(L/2 - e), q_max = 2P/(3B(L/2 - e))
    (e.g. Das, Principles of Foundation Engineering, §4.4). e >= L/2 means the resultant falls
    outside the footing (``stable`` False). P in kip (include footing/soil weight if required by the
    check), M in kip-ft, B/L in ft, q in ksf. ``ratio`` = q_max/q_allow; ``ok`` = ratio <= 1 and stable.
    """
    if P_kip <= 0 or B_ft <= 0 or L_ft <= 0:
        raise ValueError("P_kip, B_ft, L_ft must be positive")
    e = abs(M_kipft) / P_kip
    kern = L_ft / 6
    out = {"e_ft": e, "kern_ft": kern, "in_kern": e <= kern, "stable": e < L_ft / 2}
    if e <= kern:
        q_avg = P_kip / (B_ft * L_ft)
        q_max, q_min, contact = q_avg * (1 + 6 * e / L_ft), q_avg * (1 - 6 * e / L_ft), L_ft
    elif e < L_ft / 2:
        contact = 3 * (L_ft / 2 - e)
        q_max, q_min = 2 * P_kip / (3 * B_ft * (L_ft / 2 - e)), 0.0
    else:
        q_max, q_min, contact = math.inf, 0.0, 0.0
    ratio = q_max / q_allow_ksf if q_allow_ksf > 0 else math.inf
    out.update({"q_max_ksf": q_max, "q_min_ksf": q_min, "contact_length_ft": contact,
                "ratio": ratio, "ok": bool(out["stable"] and ratio <= 1.0)})
    return out


# ============================================================================ ACI 318-19
def concrete_one_way_shear(Vu_kip: float, bw_in: float, d_in: float, fc_psi: float, rho_w: float | None = None,
                           lambda_: float = 1.0, Av_min_provided: bool = False, Nu_kip: float = 0.0,
                           Ag_in2: float | None = None, phi: float = 0.75) -> dict:
    """One-way shear strength of nonprestressed concrete, ACI 318-19 Table 22.5.5.1.

    With Av >= Av,min: Vc = [2*lambda*sqrt(f'c) + Nu/(6Ag)]*bw*d (a) or
    [8*lambda*rho_w^(1/3)*sqrt(f'c) + Nu/(6Ag)]*bw*d (b) (the larger is reported when rho_w is
    given). Without Av,min: Vc = [8*lambda_s*lambda*rho_w^(1/3)*sqrt(f'c) + Nu/(6Ag)]*bw*d (c) with
    size effect lambda_s = sqrt(2/(1 + d/10)) <= 1 (Eq. 22.5.5.1.3); rho_w is then required.
    Limits: Vc <= 5*lambda*sqrt(f'c)*bw*d (22.5.5.1.1); sqrt(f'c) <= 100 psi (22.5.3.1);
    Nu/(6Ag) <= 0.05 f'c (22.5.5.1.2), Nu positive in compression. phi = 0.75 (Table 21.2.1).
    Units: kip, in, psi. Returns Vc_kip, phiVc_kip, lambda_s, equation, ok (phiVc >= Vu).
    """
    sqrt_fc = min(math.sqrt(fc_psi), 100.0)
    axial = 0.0
    if Nu_kip:
        if not Ag_in2:
            raise ValueError("Ag_in2 required when Nu_kip is given")
        axial = min(Nu_kip * 1000 / (6 * Ag_in2), 0.05 * fc_psi)
    lambda_s = min(math.sqrt(2 / (1 + d_in / 10)), 1.0)
    if Av_min_provided:
        vc, eq = 2 * lambda_ * sqrt_fc, "22.5.5.1(a)"
        if rho_w is not None:
            vb = 8 * lambda_ * rho_w ** (1 / 3) * sqrt_fc
            if vb > vc:
                vc, eq = vb, "22.5.5.1(b)"
    else:
        if rho_w is None:
            raise ValueError("rho_w (As/(bw d)) is required when Av < Av,min (Table 22.5.5.1 eq. c)")
        vc, eq = 8 * lambda_s * lambda_ * rho_w ** (1 / 3) * sqrt_fc, "22.5.5.1(c)"
    vc = min(vc + axial, 5 * lambda_ * sqrt_fc)
    Vc = vc * bw_in * d_in / 1000
    return {"vc_psi": vc, "Vc_kip": Vc, "phiVc_kip": phi * Vc, "lambda_s": lambda_s, "equation": eq,
            "ok": phi * Vc >= Vu_kip, "ratio": Vu_kip / (phi * Vc) if Vc > 0 else math.inf}


def concrete_bearing(Pu_kip: float, A1_in2: float, fc_psi: float, A2_in2: float | None = None,
                     phi: float = 0.65) -> dict:
    """Concrete bearing strength, ACI 318-19 §22.8.3.2 (Table 22.8.3.2).

    Bn = 0.85*f'c*A1*min(sqrt(A2/A1), 2); A2 = supporting area geometrically similar to and
    concentric with A1 (omit for no confinement benefit). phi = 0.65 (Table 21.2.1, bearing).
    Units: kip, in2, psi. Returns Bn_kip, phiBn_kip, confinement factor and ok (phiBn >= Pu).
    """
    factor = 1.0 if A2_in2 is None else min(math.sqrt(A2_in2 / A1_in2), 2.0)
    Bn = 0.85 * fc_psi / 1000 * A1_in2 * factor
    return {"Bn_kip": Bn, "phiBn_kip": phi * Bn, "confinement_factor": factor, "ok": phi * Bn >= Pu_kip}
