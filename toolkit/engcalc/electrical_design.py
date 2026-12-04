"""Electrical design helpers beyond :mod:`toolkit.engcalc.electrical`: panel schedules (NEC 220), feeder
OCPD (215/240), MV cable selection (placeholder table), arc flash (IEEE 1584-2018, 600 V class), distribution
feeder regulation, PV interconnection (NEC 705/690, IEEE 1547), hosting-capacity screens, transformer loading
(IEEE C57.91), cable tray fill (NEC 392.22) and series short-circuit impedance.

Units: VA / kVA, A, V line-to-line unless noted, ohm, mm (arc flash), inches (tray), degrees C. Each public
function cites its clause. Results that rest on placeholder tables or simplified models carry an explicit
``placeholder`` / ``estimate`` flag or ``note``; utility tariffs and AHJ rules override anything here.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .electrical import STANDARD_OCPD_A, conduit_fill, standard_ocpd
from .electrical_tables import TableLookupError, cell, is_placeholder, load_table, normalize_size, size_index

__all__ = ["lighting_demand_VA", "receptacle_demand_VA", "kitchen_demand_VA", "panel_schedule",
           "FeederOCPD", "feeder_ocpd", "MVCableSelection", "mv_cable_select", "ArcFlashResult",
           "arc_flash_incident_energy", "ppe_category_70E", "voltage_regulation_feeder",
           "pv_interconnection_checks", "hosting_capacity_screen", "transformer_loading",
           "conduit_and_tray_fill", "short_circuit_series"]


# ================================================================= NEC 220 Part III demand factors
#: NEC 2023 Table 220.42(A) (2020: Table 220.42) lighting demand factors: (VA upper bound, factor) tiers.
_LIGHTING_TIERS: dict[str, tuple[tuple[float, float], ...]] = {
    "dwelling": ((3_000, 1.00), (120_000, 0.35), (math.inf, 0.25)),
    "hospital": ((50_000, 0.40), (math.inf, 0.20)),
    "hotel": ((20_000, 0.60), (100_000, 0.50), (math.inf, 0.35)),
    "warehouse": ((12_500, 1.00), (math.inf, 0.50)),
    "other": ((math.inf, 1.00),),
}
_LIGHTING_ALIASES = {"motel": "hotel", "dwelling_unit": "dwelling", "residential": "dwelling", "storage": "warehouse"}


def _tiered(VA: float, tiers) -> float:
    out, lo = 0.0, 0.0
    for hi, f in tiers:
        out += max(0.0, min(VA, hi) - lo) * f
        lo = hi
    return out


def lighting_demand_VA(connected_VA: float, occupancy: str = "other") -> float:
    """General lighting demand load, NEC 2023 Table 220.42(A) (2020 Table 220.42), VA.

    Dwelling units: first 3000 VA at 100 %, 3001-120,000 at 35 %, remainder 25 %. Hospitals 40 %/20 % about
    50 kVA; hotels/motels 60 %/50 %/35 % at 20 kVA and 100 kVA; warehouses 100 %/50 % about 12.5 kVA; all
    others 100 %. The demand factors do not apply to areas with lighting likely to be on at once (220.42(A)
    exception for hospital/hotel assembly spaces): pass ``occupancy="other"`` for those.
    """
    key = occupancy.strip().lower().replace(" ", "_")
    key = _LIGHTING_ALIASES.get(key, key)
    if key not in _LIGHTING_TIERS:
        key = "other"
    return _tiered(connected_VA, _LIGHTING_TIERS[key])


def receptacle_demand_VA(connected_VA: float) -> float:
    """Nondwelling receptacle demand, NEC 220.44 / Table 220.44: first 10 kVA at 100 %, remainder at 50 %."""
    return _tiered(connected_VA, ((10_000, 1.0), (math.inf, 0.5)))


def kitchen_demand_VA(unit_VA: list[float]) -> float:
    """Commercial kitchen equipment demand, NEC 220.56 / Table 220.56, VA.

    Factor by number of units: 1-2 at 100 %, 3 at 90 %, 4 at 80 %, 5 at 70 %, 6 or more at 65 %; the demand
    load shall not be less than the sum of the two largest units (220.56 last sentence).
    """
    n = len(unit_VA)
    if n == 0:
        return 0.0
    f = {1: 1.0, 2: 1.0, 3: 0.9, 4: 0.8, 5: 0.7}.get(n, 0.65)
    two_largest = sum(sorted(unit_VA, reverse=True)[:2])
    return max(f * sum(unit_VA), two_largest)


def panel_schedule(loads: list[dict], V_LL: float = 480.0, phases: int = 3) -> dict:
    """Panel/feeder load summary with NEC 220 Part III demand factors and greedy phase balancing.

    Each load dict: ``VA`` (connected), optional ``name``, ``category`` in {lighting, receptacle, kitchen,
    motor, other} (default other), ``occupancy`` for lighting (Table 220.42(A)), ``continuous`` (bool),
    ``poles`` 1/2/3 (default 1). Demand: lighting per :func:`lighting_demand_VA`, receptacles per
    :func:`receptacle_demand_VA` (220.44), kitchen per :func:`kitchen_demand_VA` (220.56), motors 125 % of the
    largest plus 100 % of the others (430.24), other at 100 %. ``design_VA`` adds the 125 % continuous
    factor of 215.2(A)(1)/210.19(A) to the demand share of loads flagged ``continuous`` (motors excluded:
    430.24 already carries the 125 %). Phase balancing: loads sorted by VA descending are assigned to the
    least-loaded phase (1-pole), the two least-loaded phases (2-pole, half each) or all phases (3-pole);
    ``phase_VA`` is connected VA. ``imbalance_pct`` = (max phase - average) / average * 100 (NEMA MG 1
    unbalance definition). ``phases=1`` models a single-phase 3-wire panel with phases A and B.
    Current: I = VA / (sqrt(3) V_LL) for 3-phase, VA / V_LL for single-phase.
    """
    phase_names = ["A", "B", "C"] if phases == 3 else ["A", "B"]
    cats: dict[str, dict] = {}
    for ld in loads:
        c = str(ld.get("category", "other")).lower()
        cats.setdefault(c, {"connected_VA": 0.0, "demand_VA": 0.0, "continuous_VA": 0.0, "items": []})
        cats[c]["connected_VA"] += float(ld["VA"])
        cats[c]["items"].append(ld)
    design = 0.0
    for c, d in cats.items():
        items, conn = d["items"], d["connected_VA"]
        if c == "lighting":
            occ = {str(i.get("occupancy", "other")) for i in items}
            d["demand_VA"] = sum(lighting_demand_VA(sum(float(i["VA"]) for i in items if str(i.get("occupancy", "other")) == o), o)
                                 for o in occ)
        elif c == "receptacle":
            d["demand_VA"] = receptacle_demand_VA(conn)
        elif c == "kitchen":
            d["demand_VA"] = kitchen_demand_VA([float(i["VA"]) for i in items])
        elif c == "motor":
            va = sorted((float(i["VA"]) for i in items), reverse=True)
            d["demand_VA"] = 1.25 * va[0] + sum(va[1:]) if va else 0.0
        else:
            d["demand_VA"] = conn
        cont_conn = sum(float(i["VA"]) for i in items if i.get("continuous"))
        d["continuous_VA"] = 0.0 if c == "motor" or conn == 0 else d["demand_VA"] * cont_conn / conn
        design += d["demand_VA"] + 0.25 * d["continuous_VA"]
        del d["items"]
    # greedy phase balance on connected VA
    phase_VA = {p: 0.0 for p in phase_names}
    assignments = []
    for ld in sorted(loads, key=lambda x: float(x["VA"]), reverse=True):
        poles = int(ld.get("poles", 1))
        k = min(max(poles, 1), len(phase_names))
        chosen = sorted(phase_names, key=lambda p: (phase_VA[p], p))[:k]
        chosen = [p for p in phase_names if p in chosen]
        for p in chosen:
            phase_VA[p] += float(ld["VA"]) / k
        assignments.append({"name": ld.get("name", ""), "VA": float(ld["VA"]), "poles": poles, "phases": "".join(chosen)})
    avg = sum(phase_VA.values()) / len(phase_VA)
    imbalance = 0.0 if avg == 0 else 100 * (max(phase_VA.values()) - avg) / avg
    connected = sum(d["connected_VA"] for d in cats.values())
    demand = sum(d["demand_VA"] for d in cats.values())
    k = math.sqrt(3) if phases == 3 else 1.0
    return {"connected_kVA": connected / 1000, "demand_kVA": demand / 1000, "design_kVA": design / 1000,
            "I_demand_A": demand / (k * V_LL), "I_design_A": design / (k * V_LL), "V_LL": V_LL, "phases": phases,
            "phase_VA": phase_VA, "imbalance_pct": imbalance, "by_category": cats, "assignments": assignments,
            "basis": "NEC 220.42(A)/220.44/220.56/430.24 demand; 215.2(A)(1) 125 % continuous in design_kVA"}


# ================================================================= feeder OCPD (215.2, 215.3, 240.6)
@dataclass(frozen=True)
class FeederOCPD:
    I_calc_A: float
    continuous_frac: float
    min_ampacity_A: float    #: 1.25 * continuous + 1.00 * noncontinuous (215.2(A)(1))
    ocpd_A: int              #: next standard rating per 240.6(A) (240.4(B) permits conductor rounding up to 800 A)
    note: str


def feeder_ocpd(I_calc_A: float, continuous_frac: float = 1.0) -> FeederOCPD:
    """Feeder OCPD rating: 125 % of continuous plus 100 % of noncontinuous load (NEC 215.2(A)(1), 215.3),
    rounded up to the next standard rating of 240.6(A). ``continuous_frac`` = continuous share of ``I_calc_A``.

    Conductors must then have an allowable ampacity (after 310.15 correction) of at least ``min_ampacity_A``,
    or at least the OCPD rating unless 240.4(B) next-size-up applies (ratings <= 800 A).
    """
    if not 0.0 <= continuous_frac <= 1.0:
        raise ValueError("continuous_frac must be between 0 and 1")
    I_min = 1.25 * I_calc_A * continuous_frac + I_calc_A * (1 - continuous_frac)
    ocpd = standard_ocpd(I_min, True)
    return FeederOCPD(I_calc_A, continuous_frac, I_min, ocpd,
                      "NEC 215.2(A)(1)/215.3: 125 % continuous + 100 % noncontinuous; 240.6(A) standard rating")


# ================================================================= MV cable (placeholder table)
@dataclass(frozen=True)
class MVCableSelection:
    size: str
    kV: float
    insulation: str
    temp_C: int
    install: str
    I_A: float
    derating: float
    ampacity_A: float        #: table value (before derating)
    derated_A: float         #: ampacity * derating, the value compared with I_A
    placeholder: bool
    note: str


def mv_cable_select(kV: float, I_A: float, insulation: str = "epr", install: str = "uq_duct",
                    temp_C: int = 90, derating: float = 1.0) -> MVCableSelection:
    """Smallest 15 kV class copper cable from the PLACEHOLDER table ``mv_ampacity_15kv.csv`` with
    ampacity * ``derating`` >= ``I_A``.

    ``insulation`` ``"epr"`` or ``"xlpe"`` (MV-90 at ``temp_C=90``, MV-105 at 105 where listed); ``install``
    ``"uq_duct"`` (three single conductors in underground ducts, NEC Table 310.60(C)(77) style, rho 90, 20 C
    earth, 100 % LF) or ``"air"`` (310.60(C)(69) style, 40 C). ``derating`` combines ambient, duct-bank
    (:func:`~toolkit.engcalc.electrical.duct_bank_derating`) and load-factor adjustments. Covers 2.4-15 kV
    (5 kV cables have slightly higher ampacity; the 15 kV value is conservative). Every result is
    ``placeholder=True``: the table must be replaced by the manufacturer's / Neher-McGrath ampacity.
    Feeder sizing at 125 % of continuous load (NEC 215.2) is the caller's responsibility (pass ``I_A``
    already factored).
    """
    if not 2.4 <= kV <= 15.0:
        raise ValueError(f"mv_ampacity_15kv table covers 2.4-15 kV class cable, not {kV} kV")
    ins = insulation.strip().lower()
    if ins not in ("epr", "xlpe"):
        raise ValueError("insulation must be 'epr' or 'xlpe'")
    if install not in ("uq_duct", "air"):
        raise ValueError("install must be 'uq_duct' or 'air'")
    col = f"cu_{int(temp_C)}C_{install}_A"
    rows = sorted(load_table("mv_ampacity_15kv"), key=lambda r: size_index(r["size"]))
    for r in rows:
        amp = cell(r, col, "mv_ampacity_15kv", f"{r['size']} at {temp_C} C {install}")
        if amp * derating >= I_A:
            return MVCableSelection(r["size"], kV, ins, int(temp_C), install, I_A, derating, amp, amp * derating,
                                    is_placeholder(r), "PLACEHOLDER MV ampacity (approximate NEC 310.60 style "
                                    "values): replace with manufacturer / Neher-McGrath ampacity for the design")
    raise TableLookupError(f"no single 15 kV cable up to {rows[-1]['size']} kcmil carries {I_A} A at derating "
                           f"{derating}; use parallel sets")


# ================================================================= arc flash (IEEE 1584-2018, 600 V model)
# IEEE 1584-2018 coefficients for the 600 V model, VCB (vertical conductors in a box) electrode configuration.
_K_IARC_600_VCB = (-0.04287, 1.035, -0.083, 0.0, 0.0, -4.783e-09, 1.962e-06, -0.000229, 0.003141, 1.092)
_K_E_600_VCB = (0.753364, 0.566, 1.752636, 0.0, 0.0, -4.783e-09, 1.962e-06, -0.000229, 0.003141, 1.092,
                0.0, -1.598, 0.957)
_K_VARCF_VCB = (0.0, -0.0000014269, 0.000083137, -0.0019382, 0.022366, -0.12645, 0.30226)
_J_PER_CAL = 4.184


@dataclass(frozen=True)
class ArcFlashResult:
    I_bf_kA: float
    V_LL: float
    gap_mm: float
    D_mm: float
    t_clear_s: float
    t_clear_min_s: float
    I_arc_kA: float               #: arcing current at full Ibf (eq. 1, 600 V VCB)
    I_arc_min_kA: float           #: reduced arcing current, Iarc * (1 - 0.5 VarCf) (eq. 2)
    E_full_cal_cm2: float         #: incident energy at I_arc with t_clear_s
    E_min_cal_cm2: float          #: incident energy at I_arc_min with t_clear_min_s
    E_cal_cm2: float              #: max of the two (the value to label)
    arc_flash_boundary_mm: float  #: distance at which E = 1.2 cal/cm2 (5.0 J/cm2) for the governing case
    min_arc_rating_cal_cm2: float  #: NFPA 70E 130.5(G): PPE arc rating >= incident energy
    ppe_category: int | None      #: 70E Table 130.7(C)(15)(c) equivalent level (0..4); None = > 40 cal/cm2
    estimate: bool
    note: str


def _iarc_600(I_bf: float, G: float) -> float:
    k = _K_IARC_600_VCB
    poly = (k[3] * I_bf**6 + k[4] * I_bf**5 + k[5] * I_bf**4 + k[6] * I_bf**3 + k[7] * I_bf**2 + k[8] * I_bf + k[9])
    return 10 ** (k[0] + k[1] * math.log10(I_bf) + k[2] * math.log10(G)) * poly


def _energy_exponent(I_bf: float, I_arc: float, G: float, CF: float) -> float:
    """Exponent of the 600 V incident-energy equation without the lg(D) term (eq. 3 of IEEE 1584-2018)."""
    k = _K_E_600_VCB
    den = (k[3] * I_bf**7 + k[4] * I_bf**6 + k[5] * I_bf**5 + k[6] * I_bf**4 + k[7] * I_bf**3 + k[8] * I_bf**2
           + k[9] * I_bf)
    return (k[0] + k[1] * math.log10(G) + k[2] * I_arc / den + k[10] * math.log10(I_bf)
            + k[12] * math.log10(I_arc) + math.log10(1 / CF))


def _energy_J(I_bf: float, I_arc: float, G: float, D: float, T_ms: float, CF: float) -> float:
    return 12.552 / 50 * T_ms * 10 ** (_energy_exponent(I_bf, I_arc, G, CF) + _K_E_600_VCB[11] * math.log10(D))


def _boundary_mm(I_bf: float, I_arc: float, G: float, T_ms: float, CF: float, E_J: float = 1.2 * _J_PER_CAL) -> float:
    """Solve eq. 3 for D at E_J (default 5.0 J/cm2 = 1.2 cal/cm2), NFPA 70E arc flash boundary basis."""
    lgD = (math.log10(E_J / (12.552 / 50 * T_ms)) - _energy_exponent(I_bf, I_arc, G, CF)) / _K_E_600_VCB[11]
    return 10 ** lgD


def ppe_category_70E(E_cal_cm2: float) -> int | None:
    """Arc-rated PPE level for an incident energy: 0 (<= 1.2 cal/cm2, no arc-rated PPE required, NFPA 70E
    130.5(G)), 1 (<= 4), 2 (<= 8), 3 (<= 25), 4 (<= 40) per the Table 130.7(C)(15)(c) category arc ratings;
    None above 40 cal/cm2 (de-energize or engineered controls; 70E Informational Note)."""
    for cat, limit in ((0, 1.2), (1, 4.0), (2, 8.0), (3, 25.0), (4, 40.0)):
        if E_cal_cm2 <= limit:
            return cat
    return None


def arc_flash_incident_energy(I_bf_kA: float, V_LL: float, gap_mm: float = 32.0, D_mm: float = 457.2,
                              t_clear_s: float = 0.2, t_clear_min_s: float | None = None,
                              enclosure_CF: float = 1.0) -> ArcFlashResult:
    """Incident energy (cal/cm2) and arc-flash boundary using the 600 V model from IEEE 1584-2018. VCB electrode
    configuration, simplified for 208-600 V three-phase equipment. ESTIMATE: see simplifications below.

    Inputs: ``I_bf_kA`` bolted three-phase fault current at the bus (kA rms sym), ``V_LL`` open-circuit
    voltage (V, 208-600), ``gap_mm`` electrode gap G (typ. 25 mm panelboards, 32 mm MCC/LV switchgear),
    ``D_mm`` working distance (455 mm = 18 in panels/MCCs, 610 mm = 24 in LV switchgear), ``t_clear_s``
    upstream device clearing time at ``I_arc`` (s, from its TCC), ``t_clear_min_s`` clearing time at the
    reduced arcing current ``I_arc_min`` (defaults to ``t_clear_s``; look it up on the TCC for a real study -
    the slower trip at the lower current often governs), ``enclosure_CF`` enclosure-size correction factor
    (1.0 for the typical 508 mm x 508 mm x 508 mm box; IEEE 1584-2018 4.8 for other sizes).

    Equations: I_arc (eq. 1 at 600 V, coefficients Table 1 VCB); I_arc_min = I_arc (1 - 0.5 VarCf) with VarCf
    from eq. 2 / Table 2; E = 12.552/50 * T * 10^(k1 + k2 lg G + k3 I_arc / (...) + k11 lg I_bf + k12 lg D
    + k13 lg I_arc + lg(1/CF)) in J/cm2 (eq. 3 at 600 V, Table 3 VCB); boundary from eq. 3 solved for D at
    5.0 J/cm2 (1.2 cal/cm2). Simplifications versus the full 2018 method: (1) 600 V coefficients used
    directly for any 208-600 V bus (the standard does the same for <= 600 V; no 2700/14300 V interpolation);
    (2) VCB configuration only (VCBB and HCB give higher energy; VOA/HOA lower); (3) enclosure correction is an
    input, not computed from dimensions; (4) sustainability of arcs below 240 V with I_bf < 2 kA is not
    screened (1584-2018 4.3 permits treating those as 1.2 cal/cm2 class). Not a substitute for a study per
    NFPA 70E 130.5 with actual device TCCs and system X/R. PPE: 70E 130.5(G) requires an arc rating >=
    the incident energy; the numeric category is the Table 130.7(C)(15)(c) level with that rating.
    """
    if not 208 <= V_LL <= 600:
        raise ValueError("this simplified IEEE 1584-2018 model covers 208-600 V three-phase only")
    if not 0.5 <= I_bf_kA <= 106:
        raise ValueError("IEEE 1584-2018 600 V model range: 0.5 kA <= Ibf <= 106 kA")
    if not 6.35 <= gap_mm <= 76.2:
        raise ValueError("IEEE 1584-2018 gap range 6.35-76.2 mm")
    V_kV = V_LL / 1000
    k = _K_VARCF_VCB
    varcf = (k[0] * V_kV**6 + k[1] * V_kV**5 + k[2] * V_kV**4 + k[3] * V_kV**3 + k[4] * V_kV**2 + k[5] * V_kV + k[6])
    I_arc = _iarc_600(I_bf_kA, gap_mm)
    I_arc_min = I_arc * (1 - 0.5 * varcf)
    t_min = t_clear_s if t_clear_min_s is None else t_clear_min_s
    E_full = _energy_J(I_bf_kA, I_arc, gap_mm, D_mm, t_clear_s * 1000, enclosure_CF) / _J_PER_CAL
    E_min = _energy_J(I_bf_kA, I_arc_min, gap_mm, D_mm, t_min * 1000, enclosure_CF) / _J_PER_CAL
    if E_full >= E_min:
        E, afb = E_full, _boundary_mm(I_bf_kA, I_arc, gap_mm, t_clear_s * 1000, enclosure_CF)
    else:
        E, afb = E_min, _boundary_mm(I_bf_kA, I_arc_min, gap_mm, t_min * 1000, enclosure_CF)
    return ArcFlashResult(I_bf_kA, V_LL, gap_mm, D_mm, t_clear_s, t_min, I_arc, I_arc_min, E_full, E_min, E, afb,
                          E, ppe_category_70E(E), True,
                          "ESTIMATE: IEEE 1584-2018 600 V VCB model with fixed enclosure CF; verify with a full "
                          "study using device TCCs (NFPA 70E 130.5)")


# ================================================================= distribution feeder regulation
def voltage_regulation_feeder(V_LL_kV: float, R_ohm_per_mi: float, X_ohm_per_mi: float, L_mi: float,
                              kVA_end: float = 0.0, kVA_distributed: float = 0.0, pf: float = 0.9,
                              lagging: bool = True, ansi_limit_pu: float = 0.95) -> dict:
    """Per-unit voltage drop along a three-phase distribution feeder with lumped and uniformly distributed load.

    Approximate line-to-neutral drop VD = I (R cos(phi) +/- X sin(phi)) per unit length (IEEE Std 141 / Kersting
    *Distribution System Modeling* 3.x); a uniformly distributed load of total current I_d produces the drop
    of the same current lumped at the midpoint, i.e. VD_d = I_d Z L / 2 (Kersting eq. 3.24). ``kVA_end`` is
    lumped at the far end; ``kVA_distributed`` is spread evenly over ``L_mi``. ``lagging=False`` (leading pf,
    e.g. capacitor-corrected or PV export) subtracts the reactive term. ``V_end_pu`` is compared with
    ``ansi_limit_pu`` (ANSI C84.1 Range A service voltage, 0.95 pu; Range B 0.917 pu) and the result is the
    end-of-feeder voltage before regulator/capacitor action. Load pf applied to both load components.
    """
    V_LN = V_LL_kV * 1000 / math.sqrt(3)
    sin_phi = math.sqrt(max(0.0, 1 - pf * pf)) * (1 if lagging else -1)
    z_eff = (R_ohm_per_mi * pf + X_ohm_per_mi * sin_phi) * L_mi
    I_end = kVA_end * 1000 / (math.sqrt(3) * V_LL_kV * 1000)
    I_dist = kVA_distributed * 1000 / (math.sqrt(3) * V_LL_kV * 1000)
    vd_V = I_end * z_eff + 0.5 * I_dist * z_eff
    vd_pu = vd_V / V_LN
    return {"I_A": I_end + I_dist, "I_end_A": I_end, "I_distributed_A": I_dist, "vd_V_LN": vd_V, "vd_pu": vd_pu,
            "vd_pct": 100 * vd_pu, "V_end_pu": 1 - vd_pu, "V_end_kV_LL": V_LL_kV * (1 - vd_pu),
            "ansi_c84_range_a_ok": (1 - vd_pu) >= ansi_limit_pu,
            "basis": "VD = I(R cos + X sin) L; distributed load = half the lumped drop (Kersting 3.24); "
                     "ANSI C84.1 Range A 0.95 pu"}


# ================================================================= PV interconnection (705, 690, IEEE 1547)
IEEE_1547_CHECKLIST: dict[str, str] = {
    "listing": "Inverter listed to UL 1741 (SB supplement for IEEE 1547-2018 / 1547.1-2020) - NEC 705.6, 690.4(B)",
    "anti_islanding": "Unintentional islanding: cease to energize within 2 s of island formation (IEEE 1547-2018 8.1)",
    "ride_through_voltage": "Voltage ride-through per utility-assigned abnormal performance Category I/II/III (1547-2018 6.4.2)",
    "ride_through_frequency": "Frequency ride-through 56.5-61.8 Hz zones per Table 18/19 (1547-2018 6.5.2)",
    "voltage_regulation": "Normal performance Category A/B: volt-var / volt-watt / constant pf settings per utility (1547-2018 5.3)",
    "trip_settings": "Over/under voltage and frequency trip settings per Tables 11-13 (1547-2018 6.4.1, 6.5.1)",
    "enter_service": "Enter-service criteria: V 0.917-1.05 pu, f 59.5-60.1 Hz, randomized/ramp delay 300 s default (1547-2018 4.10)",
    "power_quality": "Harmonics TRD <= 5 % (Table 26), DC injection < 0.5 %, flicker limits (1547-2018 7)",
    "interoperability": "Communication interface (SunSpec Modbus / DNP3 / IEEE 2030.5) if required by utility (1547-2018 10)",
    "disconnect": "Visible, lockable AC disconnect accessible to the utility if tariff requires (NEC 705.20, 690.13)",
}


def pv_interconnection_checks(bus_rating_A: float, main_ocpd_A: float, inverter_output_A: float,
                              V_LL: float = 480.0, phases: int = 3, other_ocpd_A: list[float] | None = None,
                              existing_pv_ocpd_A: float = 0.0) -> dict:
    """Load-side interconnection checks for an interactive inverter, NEC 2023 705.12(B)(3) and 690.8/705.28.

    - Inverter continuous output ``inverter_output_A`` (A, from the nameplate at ``V_LL``): the maximum circuit
      current (705.28(A)/690.8(A)(1)(c)); conductors and OCPD >= 125 % (705.28(B), 705.30(B), 690.9(B)),
      ``inverter_ocpd_A`` = next standard rating (240.6(A)).
    - 120 % rule, 705.12(B)(3)(2): sum of the main OCPD + all source OCPDs <= 120 % of the busbar rating, with
      the PV breaker at the opposite end of the bus from the main feed. ``max_pv_ocpd_A_120pct`` =
      1.2 * bus - main - existing PV.
    - Sum rule, 705.12(B)(3)(1): sum of all OCPDs on the bus (load + source, excluding the main) <= bus rating;
      ``other_ocpd_A`` lists the existing load breakers (None = not evaluated, ``ok_sum_rule`` is None).
      Either (1), (2) or the 705.12(B)(3)(3)-(6) options may be used; ``ok`` is True when (1) or (2) passes.
    - If neither passes: supply-side connection per 705.11 or a bus/main upgrade (``recommendation``).
    Also returns the IEEE 1547-2018 / UL 1741 SB checklist (``ieee_1547_checklist``) as items to confirm
    with the utility interconnection agreement; the utility's requirements govern.
    """
    I_max = inverter_output_A
    I_cond = 1.25 * I_max
    ocpd = standard_ocpd(I_cond, True)
    max_pv_120 = 1.2 * bus_rating_A - main_ocpd_A - existing_pv_ocpd_A
    ok_120 = ocpd <= max_pv_120
    sum_all = None if other_ocpd_A is None else sum(other_ocpd_A) + existing_pv_ocpd_A + ocpd
    ok_sum = None if sum_all is None else sum_all <= bus_rating_A
    ok = ok_120 or bool(ok_sum)
    if ok_120:
        rec = (f"Load-side connection per 705.12(B)(3)(2): {ocpd} A PV breaker at the opposite end of the "
               f"{bus_rating_A} A bus from the {main_ocpd_A} A main; label per 705.12(B)(3)(2).")
    elif ok_sum:
        rec = f"Load-side connection per 705.12(B)(3)(1): sum of breakers {sum_all} A <= {bus_rating_A} A bus."
    else:
        rec = (f"{ocpd} A PV breaker exceeds the 120 % allowance ({max_pv_120:.0f} A) and the sum rule; use a "
               f"supply-side connection per 705.11, reduce the main breaker (705.12(B)(3)(2) with a "
               f"{standard_ocpd(1.2 * bus_rating_A - ocpd - existing_pv_ocpd_A, False)} A main) or upgrade the bus.")
    k = math.sqrt(3) if phases == 3 else 1.0
    return {"inverter_output_A": I_max, "inverter_kW_at_unity": I_max * V_LL * k / 1000,
            "conductor_min_A": I_cond, "inverter_ocpd_A": ocpd, "max_pv_ocpd_A_120pct": max_pv_120,
            "ok_120pct": ok_120, "sum_of_ocpd_A": sum_all, "ok_sum_rule": ok_sum, "ok": ok,
            "recommendation": rec, "ieee_1547_checklist": dict(IEEE_1547_CHECKLIST),
            "basis": "NEC 2023 705.12(B)(3)(1)-(2), 705.28(B), 705.30(B), 690.8(A)/(B), 240.6(A); IEEE 1547-2018"}


# ================================================================= hosting capacity screens
def hosting_capacity_screen(feeder_kVA: float, existing_DG_kVA: float, proposed_kVA: float,
                            min_load_kVA: float | None = None) -> dict:
    """Common utility DG screening (FERC SGIP Fast Track screens 2.2.1.2/2.2.1.3; CA Rule 21 screen M/N;
    FERC Order 792 supplemental review). ``feeder_kVA`` = line-section peak load (kVA, or kW at unity).

    15 % screen: aggregate generation (existing + proposed) on the line section <= 15 % of peak load.
    100 % minimum-load screen (supplemental review): aggregate generation <= 100 % of the minimum daytime
    load on the line section (``min_load_kVA``; None = not evaluated). Outcome: ``fast_track`` when the 15 %
    screen passes; ``supplemental_review`` when it fails but the minimum-load screen passes; otherwise
    ``detailed_study``. These are COMMON screens for a first look; the interconnecting utility's tariff,
    hosting-capacity maps and other screens (short-circuit contribution, voltage flicker, transformer rating)
    override this result.
    """
    agg = existing_DG_kVA + proposed_kVA
    lim15 = 0.15 * feeder_kVA
    p15 = agg <= lim15
    p100 = None if min_load_kVA is None else agg <= min_load_kVA
    outcome = "fast_track" if p15 else ("supplemental_review" if p100 else "detailed_study")
    return {"aggregate_DG_kVA": agg, "limit_15pct_kVA": lim15, "pass_15pct_peak": p15,
            "limit_100pct_min_load_kVA": min_load_kVA, "pass_100pct_min_load": p100,
            "penetration_of_peak_pct": 100 * agg / feeder_kVA if feeder_kVA else math.inf, "outcome": outcome,
            "note": "Common screens (FERC SGIP 2.2.1.2 15 % of peak; Order 792 supplemental review 100 % of "
                    "minimum load); utility tariff rules override"}


# ================================================================= transformer loading (IEEE C57.91)
def transformer_loading(kVA_rated: float, loads_kVA: list[float], ambient_C: float = 30.0,
                        cooling: str = "liquid") -> dict:
    """Transformer loading vs. nameplate with the IEEE C57.91 average-ambient adjustment.

    ``loads_kVA`` are the connected/demand loads summed arithmetically (conservative; use a 24 h profile and
    the C57.91 clause 7 thermal model for cyclic loading). Capability = kVA_rated * (1 + 0.01 (30 - Ta)) for
    Ta < 30 C and * (1 - 0.015 (Ta - 30)) for Ta > 30 C: liquid-immersed self-cooled units, C57.91-2011
    clause 4.2 / Table 1 (1 % per C below, 1.5 % per C above 30 C average ambient, up to 50 C). Dry-type
    (IEEE C57.96) uses 0.6 %/C below and 1.0 %/C above 30 C (clause 4.2.2) - pass ``cooling="dry"``. Only
    the simple ambient rule is applied; short-time overloads, loss-of-life and hottest-spot limits require the
    full C57.91 model.
    """
    if not -30 <= ambient_C <= 50:
        raise ValueError("C57.91 ambient adjustment applies between -30 C and 50 C average ambient")
    load = float(sum(loads_kVA))
    inc, dec = (0.01, 0.015) if cooling == "liquid" else (0.006, 0.010)
    f = 1 + inc * (30 - ambient_C) if ambient_C < 30 else 1 - dec * (ambient_C - 30)
    cap = kVA_rated * f
    return {"load_kVA": load, "kVA_rated": kVA_rated, "loading_pct": 100 * load / kVA_rated,
            "ambient_C": ambient_C, "ambient_factor": f, "capability_kVA": cap,
            "loading_pct_of_capability": 100 * load / cap, "ok": load <= cap,
            "note": f"IEEE C57.91 clause 4.2 ambient adjustment ({'liquid' if cooling == 'liquid' else 'dry, C57.96'}): "
                    f"{inc * 100:g} %/C below and {dec * 100:g} %/C above 30 C; no short-time overload credit"}


# ================================================================= cable tray fill (NEC 392.22)
#: NEC Table 392.22(A) column 1 (multiconductor cables all < 4/0, ladder/ventilated trough), in2 by tray width.
_T392_22_A_COL1 = {2: 2.5, 4: 4.5, 6: 7.0, 8: 9.5, 9: 10.5, 12: 14.0, 16: 18.5, 18: 21.0, 20: 23.5, 24: 28.0,
                   30: 35.0, 36: 42.0}
#: NEC Table 392.22(B)(1) column 1 (single conductors 250-900 kcmil, ladder/ventilated trough), in2.
_T392_22_B1_COL1 = {2: 2.0, 4: 4.5, 6: 6.5, 8: 8.5, 9: 9.5, 12: 13.0, 16: 17.5, 18: 19.5, 20: 21.5, 24: 26.0,
                    30: 32.5, 36: 39.0}


def _tray_col1(table: dict, width_in: float, name: str) -> float:
    if width_in not in table:
        raise TableLookupError(f"{name} has no column for a {width_in} in tray (have {sorted(table)})")
    return table[width_in]


def conduit_and_tray_fill(cables, tray_width_in: float | None = None, cable_type: str = "multi",
                          conduit_type: str = "emt", trade_size: str | None = None, nipple: bool = False):
    """Cable tray fill per NEC 392.22 (ladder / ventilated trough tray), or conduit fill via
    :func:`~toolkit.engcalc.electrical.conduit_fill` (Chapter 9 Tables 1, 4, 5) when ``tray_width_in`` is None.

    Tray: ``cables`` = [{"d_in": outer diameter, "n": count, "size": conductor size (largest conductor for a
    multiconductor cable), optional "area_in2"}]. Multiconductor (``cable_type="multi"``): 392.22(A)(1)(a) all
    4/0 and larger - single layer, sum of diameters <= tray width; (b) all smaller than 4/0 - sum of areas <=
    Table 392.22(A) column 1; (c) mixed - the 4/0-and-larger cables in one layer and the smaller cables'
    area <= column 2 = column 1 - 1.2 Sd (Sd = sum of diameters of the large cables). Single conductors
    (``cable_type="single"``): 392.22(B)(1)(a) 1000 kcmil and larger - sum of diameters <= width; (b) 250-900
    kcmil - sum of areas <= Table 392.22(B)(1) column 1; (c) mixed - column 2 = column 1 - 1.1 Sd; single
    conductors smaller than 250 kcmil are not permitted in tray except as 392.10(B)(1) allows (raises).
    Solid-bottom tray (392.22(A)(3)) and signal/control tray (392.22(A)(2), 50 %) are not covered.
    Returns ``{"rule", "used", "allowed", "fill_pct", "ok", "units", ...}``.
    """
    if tray_width_in is None:
        return conduit_fill(cables, conduit_type=conduit_type, trade_size=trade_size, nipple=nipple)
    big_cut = "4/0" if cable_type == "multi" else "1000"
    big, small = [], []
    for c in cables:
        d, n = float(c["d_in"]), int(c.get("n", 1))
        area = float(c.get("area_in2", math.pi * d * d / 4))
        idx = size_index(c["size"])
        if cable_type == "single" and idx < size_index("250"):
            raise ValueError(f"392.10(B): single conductors in tray must be 1/0 AWG or larger and, for 392.22(B), "
                             f"250 kcmil or larger (got {normalize_size(c['size'])})")
        (big if idx >= size_index(big_cut) else small).append((d, n, area))
    sum_d_big = sum(d * n for d, n, _ in big)
    sum_a_small = sum(a * n for _, n, a in small)
    if cable_type == "multi":
        sub, table, name, k = "A", _T392_22_A_COL1, "Table 392.22(A)", 1.2
    else:
        sub, table, name, k = "B", _T392_22_B1_COL1, "Table 392.22(B)(1)", 1.1
    base = {"tray_width_in": tray_width_in, "cable_type": cable_type, "sum_dia_large_in": sum_d_big,
            "sum_area_small_in2": sum_a_small}
    if big and not small:
        allowed, used, unit, rule = tray_width_in, sum_d_big, "in (sum of diameters, single layer)", f"392.22({sub})(1)(a)"
    elif small and not big:
        allowed, used, unit, rule = _tray_col1(table, tray_width_in, name), sum_a_small, "in2", f"392.22({sub})(1)(b)"
    elif small and big:
        allowed = _tray_col1(table, tray_width_in, name) - k * sum_d_big
        used, unit, rule = sum_a_small, "in2 (column 2, large cables in one layer)", f"392.22({sub})(1)(c)"
        base["large_single_layer_ok"] = sum_d_big <= tray_width_in
    else:
        raise ValueError("no cables given")
    ok = used <= allowed and base.get("large_single_layer_ok", True)
    return {**base, "rule": rule, "used": used, "allowed": allowed, "units": unit,
            "fill_pct": 100 * used / allowed if allowed > 0 else math.inf, "ok": ok}


# ================================================================= series short circuit
def short_circuit_series(V_LL: float, impedances: list[complex], phases: int = 3) -> dict:
    """Bolted fault current through series impedances: Z_total = sum(Z_i) (all in ohm referred to ``V_LL``);
    I = V_LL / (sqrt(3) |Z|) for three-phase, V / |Z| for a single-phase loop (IEEE Std 141 ch. 4 ohmic method).

    Typical chain: utility source (Z = V^2 / (MVA_sc * 1e6)), transformer (Z% / 100 * V^2 / (kVA * 1000),
    split into R + jX by X/R), feeder cables (:func:`~toolkit.engcalc.electrical.cable_impedance_ohm`).
    Returns the total impedance, its X/R (for asymmetry / breaker rating per IEEE C37.010) and the symmetrical
    current. Motor contribution is not included (add in parallel per IEEE 141 4.5).
    """
    if not impedances:
        raise ValueError("at least one series impedance is required")
    z = sum(complex(zi) for zi in impedances)
    if abs(z) == 0:
        raise ValueError("total impedance is zero")
    I = V_LL / (math.sqrt(3) * abs(z)) if phases == 3 else V_LL / abs(z)
    return {"Z_total_ohm": z, "Z_mag_ohm": abs(z), "X_over_R": (z.imag / z.real) if z.real else math.inf,
            "I_sc_A": I, "phases": phases, "basis": "IEEE 141 ohmic method, series sum of R + jX"}


# standard ratings re-exported for convenience in design memos
STANDARD_OCPD = STANDARD_OCPD_A
