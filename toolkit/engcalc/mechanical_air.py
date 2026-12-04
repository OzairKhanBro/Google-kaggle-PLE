"""Air-side helpers: duct static-pressure build-up with a simplified fitting loss-coefficient table (ASHRAE Duct
Fitting Database / Handbook-Fundamentals Ch. 21), fan curve interpolation and selection, ASHRAE 62.1-2022
ventilation rate procedure (Table 6-1 values for common occupancies), ASHRAE 55-2020 comfort basics (operative
temperature, PMV/PPD, comfort-zone check) and ASHRAE 90.1-2022 economizer high-limit shutoff (Table 6.5.1.1.3).

US customary units unless the name says otherwise (cfm, in. w.g., fpm, ft2, F); comfort functions are SI.
"""
from __future__ import annotations

import math
from typing import Sequence

from . import mechanical as _m

__all__ = ["velocity_pressure_inwg", "DUCT_FITTING_K", "fitting_loss_inwg", "duct_static_pressure",
           "fan_curve_point", "select_fan", "fan_operating_point", "VENTILATION_TABLE_6_1", "EZ_TABLE_6_4",
           "zone_air_distribution_effectiveness", "zone_outdoor_air", "system_ventilation_efficiency",
           "system_outdoor_air", "operative_temperature_C", "pmv_ppd", "comfort_check",
           "ECONOMIZER_HIGH_LIMIT", "economizer_high_limit", "economizer_allowed"]


# --- duct static pressure -----------------------------------------------------------------------
def velocity_pressure_inwg(v_fpm: float, rho_lb_ft3: float = 0.075) -> float:
    """Velocity pressure Pv = rho (V/1097)^2 in. w.g. (ASHRAE Fundamentals Ch. 21 eq. 8); at standard air
    Pv = (V/4005)^2. 2000 fpm -> 0.249 in. w.g."""
    return rho_lb_ft3 * (v_fpm / 1097.0) ** 2


# Simplified local loss coefficients C (loss = C x Pv), representative entries from the ASHRAE Duct Fitting
# Database (DFDB) / Handbook-Fundamentals Ch. 21 Table 9-13. Final design: use the DFDB or manufacturer data.
DUCT_FITTING_K: dict[str, float] = {
    "elbow_90_round_smooth": 0.11,        # CD3-1, r/D = 1.5
    "elbow_90_round_5piece": 0.15,        # CD3-9, 5-gore, r/D = 1.5
    "elbow_90_round_mitered": 1.2,        # CD3-17 (no vanes)
    "elbow_45_round_smooth": 0.07,        # CD3-1 at 45 deg (0.6 x 90 deg value)
    "elbow_90_rect_smooth": 0.21,         # CR3-1, r/W = 1.0, H/W = 1.0
    "elbow_90_rect_mitered": 1.2,         # CR3-6, H/W = 1.0, no vanes
    "elbow_90_rect_mitered_vanes": 0.33,  # CR3-10, single-thickness vanes (0.12-0.33)
    "tee_branch": 1.0,                    # SD5/SR5 branch, typical at Qb/Qc ~ 0.5
    "tee_main": 0.10,                     # SD5/SR5 straight-through
    "wye_45_branch": 0.5,                 # SD5-1 45 deg branch
    "transition_contraction": 0.05,       # SD4/ED4, theta <= 30 deg
    "transition_expansion": 0.35,         # SR4/ED5, theta ~ 20 deg, A1/A0 ~ 2
    "entrance_bellmouth": 0.03,           # ED1-1, r/D >= 0.2
    "entrance_sharp": 0.5,                # ED1-3
    "exit": 1.0,                          # one velocity pressure lost at an abrupt discharge
    "damper_butterfly_open": 0.2,         # CD9-1, blade at 0 deg
    "damper_parallel_blade_open": 0.5,    # CR9-4, blades open
    "fire_damper_curtain": 0.2,           # curtain type, blade out of airstream (mfr data governs)
}


def fitting_loss_inwg(kind: str, v_fpm: float, rho_lb_ft3: float = 0.075) -> float:
    """Loss of one fitting = C x Pv (ASHRAE Fundamentals Ch. 21 eq. 32), C from DUCT_FITTING_K."""
    return DUCT_FITTING_K[kind] * velocity_pressure_inwg(v_fpm, rho_lb_ft3)


def duct_static_pressure(segments: Sequence[dict], components: dict[str, float] | None = None,
                         rho_lb_ft3: float = 0.075) -> dict:
    """Static-pressure build-up along the critical path (ASHRAE Fundamentals Ch. 21, eq. 20: total loss =
    sum of friction f L/D Pv + sum of fitting C Pv + component drops).

    Each segment dict: cfm, L_ft, either D_in (round) or w_in + h_in (rectangular, converted by the equal-friction
    equivalent-round relation), optional fittings {kind: count} and material. ``components`` = {name: in. w.g.}
    for coils, filters, dampers, diffusers, louvres from catalogue data. Returns per-segment velocity_fpm, Pv,
    friction_inwg, fittings_inwg, total_inwg and the path total (fan external static pressure, before system
    effect; add a fan system effect factor per AMCA 201 if the inlet/outlet is obstructed).
    """
    rows = []
    for s in segments:
        if "D_in" in s:
            De, area = float(s["D_in"]), math.pi * (float(s["D_in"]) / 12) ** 2 / 4
        else:
            De = _m.equivalent_round_duct_in(float(s["w_in"]), float(s["h_in"]))
            area = float(s["w_in"]) * float(s["h_in"]) / 144.0
        cfm = float(s["cfm"])
        fr = _m.duct_pressure_drop(cfm, De, float(s["L_ft"]), s.get("material", "galvanized"))
        v = cfm / area
        pv = velocity_pressure_inwg(v, rho_lb_ft3)
        K = sum(n * DUCT_FITTING_K[k] for k, n in (s.get("fittings") or {}).items())
        row = {"cfm": cfm, "De_in": De, "L_ft": float(s["L_ft"]), "velocity_fpm": v, "Pv_inwg": pv,
               "friction_inwg": fr["inwg"] * rho_lb_ft3 / 0.075, "friction_inwg_per_100ft": fr["inwg_per_100ft"] * rho_lb_ft3 / 0.075,
               "K_total": K, "fittings_inwg": K * pv}
        row["total_inwg"] = row["friction_inwg"] + row["fittings_inwg"]
        rows.append(row)
    comp = sum(float(v) for v in (components or {}).values())
    return {"segments": rows, "duct_inwg": sum(r["total_inwg"] for r in rows), "components_inwg": comp,
            "total_inwg": sum(r["total_inwg"] for r in rows) + comp}


# --- fans ---------------------------------------------------------------------------------------
def fan_curve_point(curve: Sequence[tuple[float, float, float]], cfm: float) -> dict:
    """Linear interpolation on a fan curve of (cfm, sp_inwg, bhp) points at a given cfm (ends extrapolated)."""
    pts = sorted((float(q), float(p), float(b)) for q, p, b in curve)
    seg = None
    for p0, p1 in zip(pts, pts[1:]):
        if p0[0] <= cfm <= p1[0]:
            seg = (p0, p1)
            break
    if seg is None:
        seg = (pts[0], pts[1]) if cfm < pts[0][0] else (pts[-2], pts[-1])
    (q0, s0, b0), (q1, s1, b1) = seg
    x = (cfm - q0) / (q1 - q0)
    return {"cfm": cfm, "sp_inwg": s0 + x * (s1 - s0), "bhp": b0 + x * (b1 - b0)}


def select_fan(catalog: Sequence[dict], cfm: float, sp_inwg: float, min_margin_pct: float = 0.0) -> dict:
    """Choose the fan (dicts with name, curve [(cfm, sp, bhp)]) whose curve at the duty cfm delivers at least the
    required SP x (1 + margin) with the least bhp (ASHRAE HVAC Systems Ch. 21; AMCA 201 fan selection). The
    operating point then rides the system curve, see :func:`fan_operating_point`."""
    need = sp_inwg * (1 + min_margin_pct / 100.0)
    ok = []
    for f in catalog:
        pt = fan_curve_point(f["curve"], cfm)
        if pt["sp_inwg"] >= need:
            ok.append({**f, "sp_at_cfm_inwg": pt["sp_inwg"], "bhp_at_cfm": pt["bhp"],
                       "margin_pct": 100.0 * (pt["sp_inwg"] - sp_inwg) / sp_inwg})
    if not ok:
        raise ValueError(f"no fan in catalog meets {cfm} cfm at {need:.2f} in. w.g.")
    best = min(ok, key=lambda f: f["bhp_at_cfm"])
    return {**best, "candidates": [f["name"] for f in ok]}


def fan_operating_point(curve: Sequence[tuple[float, float, float]], cfm_design: float, sp_design_inwg: float) -> dict:
    """Intersection of the fan curve with the system curve SP = SP_design (Q/Q_design)^2 (ASHRAE HVAC Systems
    Ch. 21 Fig. 10). Returns cfm, sp_inwg, bhp at the intersection (bisection)."""
    g = lambda q: fan_curve_point(curve, q)["sp_inwg"] - sp_design_inwg * (q / cfm_design) ** 2
    lo, hi = 0.0, max(q for q, _, _ in curve) * 1.5
    if g(hi) > 0:
        raise ValueError("no intersection within the curve range")
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if g(mid) > 0 else (lo, mid)
    pt = fan_curve_point(curve, 0.5 * (lo + hi))
    pt["pct_of_design_cfm"] = 100.0 * pt["cfm"] / cfm_design
    return pt


# --- ASHRAE 62.1-2022 ventilation rate procedure ------------------------------------------------
# Table 6-1 minimum ventilation rates in breathing zone: (Rp cfm/person, Ra cfm/ft2, default occupants/1000 ft2).
VENTILATION_TABLE_6_1: dict[str, tuple[float, float, float]] = {
    "office_space": (5, 0.06, 5), "reception_areas": (5, 0.06, 30), "conference_meeting": (5, 0.06, 50),
    "main_entry_lobbies": (5, 0.06, 10), "corridors": (0, 0.06, 0), "storage_rooms": (0, 0.12, 0),
    "classrooms_age_9_plus": (10, 0.12, 35), "classrooms_age_5_8": (10, 0.12, 25), "lecture_classroom": (7.5, 0.06, 65),
    "computer_lab": (10, 0.12, 25), "science_laboratories": (10, 0.18, 25), "auditorium_seating": (5, 0.06, 150),
    "retail_sales": (7.5, 0.12, 15), "restaurant_dining": (7.5, 0.18, 70), "kitchen_cooking": (7.5, 0.12, 20),
    "health_club_exercise": (20, 0.06, 40), "hotel_bedroom": (5, 0.06, 10), "hotel_lobby": (7.5, 0.06, 30),
    "residential_dwelling": (5, 0.06, 0), "warehouse": (10, 0.06, 0), "electrical_equipment_room": (0, 0.06, 0),
    "telephone_closet": (0, 0.0, 0), "pharmacy": (5, 0.18, 10), "bank_vault": (5, 0.06, 5),
}
# Table 6-4 zone air distribution effectiveness Ez.
EZ_TABLE_6_4: dict[str, float] = {
    "ceiling_supply_cool_air": 1.0, "ceiling_supply_warm_air_floor_return": 1.0,
    "ceiling_supply_warm_air_ceiling_return": 0.8, "floor_supply_cool_air_ceiling_return_displacement": 1.2,
    "floor_supply_cool_air_ceiling_return_mixing": 1.0, "floor_supply_warm_air_floor_return": 1.0,
    "floor_supply_warm_air_ceiling_return": 0.7, "makeup_air_opposite_side_from_exhaust": 0.8,
    "makeup_air_same_side_as_exhaust": 0.5,
}


def zone_air_distribution_effectiveness(configuration: str) -> float:
    """Ez from ASHRAE 62.1-2022 Table 6-4 (keys in EZ_TABLE_6_4); warm air = supply > 15 F above space."""
    return EZ_TABLE_6_4[configuration]


def zone_outdoor_air(occupancy: str, area_ft2: float, people: float | None = None, Ez: float = 1.0) -> dict:
    """Breathing-zone and zone outdoor airflow, ASHRAE 62.1-2022 eqs. 6-1 and 6-2: Vbz = Rp Pz + Ra Az,
    Voz = Vbz / Ez, with Rp, Ra and the default occupant density from Table 6-1 (VENTILATION_TABLE_6_1).
    Office, 1000 ft2, 5 people -> Vbz = 5 x 5 + 0.06 x 1000 = 85 cfm."""
    Rp, Ra, dens = VENTILATION_TABLE_6_1[occupancy]
    Pz = float(people) if people is not None else dens * area_ft2 / 1000.0
    Vbz = Rp * Pz + Ra * area_ft2
    return {"occupancy": occupancy, "Rp": Rp, "Ra": Ra, "people": Pz, "area_ft2": area_ft2, "Vbz_cfm": Vbz,
            "Ez": Ez, "Voz_cfm": Vbz / Ez, "people_component_cfm": Rp * Pz, "area_component_cfm": Ra * area_ft2}


def system_ventilation_efficiency(Zp_max: float) -> float:
    """Ev from ASHRAE 62.1-2022 Table 6-3 (default method) by the maximum zone primary outdoor air fraction Zp:
    <= 0.15 -> 1.0, <= 0.25 -> 0.9, <= 0.35 -> 0.8, <= 0.45 -> 0.7, <= 0.55 -> 0.6; above 0.55 use Appendix A."""
    for lim, ev in ((0.15, 1.0), (0.25, 0.9), (0.35, 0.8), (0.45, 0.7), (0.55, 0.6)):
        if Zp_max <= lim + 1e-9:
            return ev
    raise ValueError("Zp > 0.55: use 62.1 Appendix A (eq. A-1..A-6) or increase zone primary airflow")


def system_outdoor_air(zones: Sequence[dict], Ps: float | None = None, recirculating: bool = True) -> dict:
    """System outdoor air intake Vot, ASHRAE 62.1-2022 §6.2.4-6.2.5.

    Each zone dict: occupancy, area_ft2, optional people, Ez, Vpz_cfm (zone primary airflow). Single zone:
    Vot = Voz (eq. 6-3). 100 % outdoor air (recirculating=False): Vot = sum Voz (eq. 6-4). Multiple-zone
    recirculating: Zp = Voz/Vpz (eq. 6-5), Vou = D sum(Rp Pz) + sum(Ra Az) (eq. 6-6) with occupant diversity
    D = Ps / sum Pz (eq. 6-7; D = 1 when ``Ps`` is None), Ev from Table 6-3, Vot = Vou / Ev (eq. 6-8)."""
    zs = [zone_outdoor_air(z["occupancy"], float(z["area_ft2"]), z.get("people"), float(z.get("Ez", 1.0))) for z in zones]
    for z, src in zip(zs, zones):
        z["Vpz_cfm"] = float(src["Vpz_cfm"]) if "Vpz_cfm" in src else None
        z["Zp"] = z["Voz_cfm"] / z["Vpz_cfm"] if z["Vpz_cfm"] else None
    sum_voz = sum(z["Voz_cfm"] for z in zs)
    if len(zs) == 1:
        return {"method": "single_zone", "Vot_cfm": sum_voz, "zones": zs}
    if not recirculating:
        return {"method": "100pct_outdoor_air", "Vot_cfm": sum_voz, "zones": zs}
    if any(z["Zp"] is None for z in zs):
        raise ValueError("multiple-zone systems need Vpz_cfm for every zone")
    sum_pz = sum(z["people"] for z in zs)
    D = (Ps / sum_pz) if (Ps is not None and sum_pz > 0) else 1.0
    Vou = D * sum(z["people_component_cfm"] for z in zs) + sum(z["area_component_cfm"] for z in zs)
    Zp_max = max(z["Zp"] for z in zs)
    Ev = system_ventilation_efficiency(Zp_max)
    return {"method": "multiple_zone_recirculating", "D": D, "Vou_cfm": Vou, "Zp_max": Zp_max, "Ev": Ev,
            "Vot_cfm": Vou / Ev, "sum_Voz_cfm": sum_voz, "zones": zs}


# --- ASHRAE 55 ----------------------------------------------------------------------------------
def operative_temperature_C(ta_C: float, tr_C: float, v_m_s: float = 0.1) -> float:
    """Operative temperature to = A ta + (1 - A) tr with A = 0.5 (v < 0.2 m/s), 0.6 (0.2-0.6), 0.7 (0.6-1.0)
    (ASHRAE 55-2020 §5.3.1 / App. A; ISO 7726)."""
    A = 0.5 if v_m_s < 0.2 else 0.6 if v_m_s < 0.6 else 0.7
    return A * ta_C + (1 - A) * tr_C


def pmv_ppd(ta_C: float, tr_C: float, v_m_s: float, RH: float, met: float, clo: float, wme: float = 0.0) -> dict:
    """Fanger PMV/PPD, ASHRAE 55-2020 Normative Appendix B / ISO 7730:2005 Annex D (same code). RH 0-1, met
    (1 met = 58.15 W/m2), clo (1 clo = 0.155 m2K/W). Validation row: 22/22 C, 0.1 m/s, 60 %, 1.2 met, 0.5 clo
    -> PMV -0.75, PPD 17 %."""
    pa = RH * 100 * 10 * math.exp(16.6536 - 4030.183 / (ta_C + 235))  # water vapour pressure, Pa (RH in %)
    icl = 0.155 * clo
    m = met * 58.15
    w = wme * 58.15
    mw = m - w
    fcl = 1 + 1.29 * icl if icl <= 0.078 else 1.05 + 0.645 * icl
    hcf = 12.1 * math.sqrt(v_m_s)
    taa, tra = ta_C + 273, tr_C + 273
    tcla = taa + (35.5 - ta_C) / (3.5 * icl + 0.1)
    p1 = icl * fcl
    p2 = p1 * 3.96
    p3 = p1 * 100
    p4 = p1 * taa
    p5 = 308.7 - 0.028 * mw + p2 * (tra / 100) ** 4
    xn = tcla / 100
    xf = tcla / 50
    hc = hcf
    for _ in range(150):
        xf = (xf + xn) / 2
        hcn = 2.38 * abs(100 * xf - taa) ** 0.25
        hc = max(hcf, hcn)
        xn = (p5 + p4 * hc - p2 * xf**4) / (100 + p3 * hc)
        if abs(xn - xf) <= 0.00015:
            break
    tcl = 100 * xn - 273
    hl1 = 3.05 * 0.001 * (5733 - 6.99 * mw - pa)
    hl2 = 0.42 * (mw - 58.15) if mw > 58.15 else 0.0
    hl3 = 1.7 * 0.00001 * m * (5867 - pa)
    hl4 = 0.0014 * m * (34 - ta_C)
    hl5 = 3.96 * fcl * (xn**4 - (tra / 100) ** 4)
    hl6 = fcl * hc * (tcl - ta_C)
    ts = 0.303 * math.exp(-0.036 * m) + 0.028
    pmv = ts * (mw - hl1 - hl2 - hl3 - hl4 - hl5 - hl6)
    ppd = 100 - 95 * math.exp(-0.03353 * pmv**4 - 0.2179 * pmv**2)
    return {"PMV": pmv, "PPD": ppd, "t_clothing_C": tcl, "ok": abs(pmv) <= 0.5}


def comfort_check(top_C: float, RH: float, clo: float, P_kPa: float = 101.325) -> dict:
    """Simplified ASHRAE 55-2020 §5.3.1 graphic-method check for 1.0-1.3 met and air speed of 0.1 m/s: operative temperature
    inside the comfort zone (1.0 clo: 20.0-24.5 C; 0.5 clo: 24.5-28.0 C; linear between/at 50 % RH) and humidity
    ratio <= 0.012 kg/kg (§5.3.3). Use :func:`pmv_ppd` for the analytical method."""
    lo = 20.0 + (24.5 - 20.0) * (1.0 - min(max(clo, 0.5), 1.0)) / 0.5
    hi = 24.5 + (28.0 - 24.5) * (1.0 - min(max(clo, 0.5), 1.0)) / 0.5
    W = _m.psychro_state_si(top_C, RH=RH, P_kPa=P_kPa)["W"]
    return {"ok": lo <= top_C <= hi and W <= 0.012, "range_C": (lo, hi), "W_kg_kg": W, "W_limit": 0.012}


# --- 90.1-2022 Table 6.5.1.1.3 economizer high-limit shutoff ------------------------------------
_DB75 = {"1B", "2B", "3B", "3C", "4B", "4C", "5B", "5C", "6B", "7", "8"}
_DB70 = {"5A", "6A"}
_DB65 = {"1A", "2A", "3A", "4A"}
ECONOMIZER_HIGH_LIMIT = {
    "fixed_dry_bulb": {"75": sorted(_DB75), "70": sorted(_DB70), "65": sorted(_DB65)},
    "differential_dry_bulb": sorted(_DB75 | _DB70),
    "fixed_enthalpy_fixed_dry_bulb": {"h_btu_lb": 28, "T_F": 75},
    "differential_enthalpy_fixed_dry_bulb": {"T_F": 75},
}


def economizer_high_limit(climate_zone: str, control: str) -> dict:
    """High-limit shutoff setting for air economizers, ASHRAE 90.1-2022 Table 6.5.1.1.3 (same as 90.1-2016/2019):
    fixed dry-bulb 75 F (dry zones), 70 F (5A, 6A), 65 F (1A-4A); differential dry-bulb not allowed in
    1A-4A; fixed enthalpy 28 Btu/lb with 75 F dry-bulb (all zones); differential enthalpy with 75 F dry-bulb."""
    cz = climate_zone.upper()
    if control == "fixed_dry_bulb":
        for T, zones in ECONOMIZER_HIGH_LIMIT[control].items():
            if cz in zones:
                return {"T_F": float(T)}
        raise ValueError(f"unknown climate zone {climate_zone}")
    if control == "differential_dry_bulb":
        if cz not in ECONOMIZER_HIGH_LIMIT[control]:
            raise ValueError(f"differential dry-bulb control is not allowed in climate zone {climate_zone}")
        return {"T_F": "T_ra"}
    if control in ("fixed_enthalpy_fixed_dry_bulb", "differential_enthalpy_fixed_dry_bulb"):
        return dict(ECONOMIZER_HIGH_LIMIT[control])
    raise ValueError(f"unknown control {control}")


def economizer_allowed(climate_zone: str, control: str, T_oa_F: float, T_ra_F: float | None = None,
                       h_oa_btu_lb: float | None = None, h_ra_btu_lb: float | None = None) -> bool:
    """True when outdoor air is below the 90.1-2022 Table 6.5.1.1.3 high limit for the control type, i.e.
    economizer operation is permitted at these conditions."""
    lim = economizer_high_limit(climate_zone, control)
    if control == "fixed_dry_bulb":
        return T_oa_F <= lim["T_F"]
    if control == "differential_dry_bulb":
        return T_oa_F <= T_ra_F
    if control == "fixed_enthalpy_fixed_dry_bulb":
        return h_oa_btu_lb <= lim["h_btu_lb"] and T_oa_F <= lim["T_F"]
    return h_oa_btu_lb <= h_ra_btu_lb and T_oa_F <= lim["T_F"]
