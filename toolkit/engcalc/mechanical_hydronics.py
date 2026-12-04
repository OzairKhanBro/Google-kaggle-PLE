"""Hydronic loop design helpers: chilled/condenser water loop sizing to dT / dP targets, pump selection from a
curve table, parallel pump operating points, expansion tank sizing (ASHRAE Handbook-HVAC Systems & Equipment
Ch. 13), NPSH checks (ANSI/HI 9.6.1), pipe insulation thickness (ASHRAE 90.1-2022 Table 6.8.3-1), flushing,
chemical treatment and glycol charge volumes.

All inputs are plain floats in US customary units (gpm, ft of head, psig, F, in). Builds on
:mod:`toolkit.engcalc.mechanical` for flow, pipe tables and Darcy-Weisbach losses.
"""
from __future__ import annotations

import math
from typing import Sequence

from . import mechanical as _m

__all__ = ["loop_sizing", "pump_head_ft", "system_head_ft", "pump_operating_point", "parallel_pump_head_ft",
           "parallel_pump_operating_point", "select_pump", "expansion_tank", "water_specific_volume_ratio",
           "npsh_available_from_temperature", "npsh_check", "pipe_insulation_thickness_in", "flush_plan",
           "treatment_volumes", "glycol_charge", "PIPE_INSULATION_TABLE", "GLYCOL_PROPS"]

Curve = Sequence[tuple[float, float]]


# --- loop sizing --------------------------------------------------------------------------------
def loop_sizing(tons: float, dT_F: float, L_ft: float, fittings: dict[str, int] | None = None,
                max_fps: float = 8.0, max_ft_per_100ft: float = 4.0, material: str = "steel",
                T_F: float = 60.0, condenser: bool = False, equipment_head_ft: float = 0.0) -> dict:
    """Size a chilled- or condenser-water loop for a load (tons) and loop dT (F), then compute the pump head.

    Flow: gpm = 24 tons / dT for chilled water (12,000 Btu/h per ton); condenser loops carry compressor heat too,
    so ``condenser=True`` uses 15,000 Btu/h per ton (3 gpm/ton at 10 F; ASHRAE HVAC Systems Ch. 40). Pipe: the
    smallest size meeting both ``max_fps`` and ``max_ft_per_100ft`` (ASHRAE Fundamentals Ch. 22: 4 ft/100 ft,
    8 ft/s above 2 in). Head = straight pipe + fittings (Crane TP-410 K) + ``equipment_head_ft`` (coils, chiller,
    control valve). ``L_ft`` is the total developed length of the critical circuit (supply + return).
    Returns gpm, nominal_in, ID_in, velocity_fps, ft_per_100ft, head_pipe_ft, head_fittings_ft, head_ft, dp_psi.
    """
    gpm = (15000.0 * tons / (500.0 * dT_F)) if condenser else _m.water_flow_gpm(tons, dT_F)
    size = _m.pipe_size_for_flow(gpm, max_fps=max_fps, max_ft_per_100ft=max_ft_per_100ft, material=material, T_F=T_F)
    K = _m.fittings_K_total(fittings or {}, size["ID_in"])
    dp = _m.pressure_drop(gpm, size["ID_in"], L_ft, T_F=T_F, material=material, K_total=K)
    head = dp["head_ft"] + equipment_head_ft
    return {"gpm": gpm, "tons": tons, "dT_F": dT_F, "nominal_in": size["nominal_in"], "ID_in": size["ID_in"],
            "velocity_fps": dp["velocity_fps"], "ft_per_100ft": dp["ft_per_100ft"], "K_total": K,
            "head_pipe_ft": dp["head_pipe_ft"], "head_fittings_ft": dp["head_fittings_ft"],
            "head_equipment_ft": equipment_head_ft, "head_ft": head, "dp_psi": head / _m.FT_PER_PSI}


# --- pump curves --------------------------------------------------------------------------------
def pump_head_ft(curve: Curve, gpm: float) -> float:
    """Head (ft) from a manufacturer curve given as (gpm, head_ft) points, linear interpolation; the end segments
    are extrapolated linearly (catalogue curves, ASHRAE HVAC Systems Ch. 44 Fig. 2)."""
    pts = sorted((float(q), float(h)) for q, h in curve)
    if len(pts) < 2:
        raise ValueError("curve needs at least two points")
    for (q0, h0), (q1, h1) in zip(pts, pts[1:]):
        if q0 <= gpm <= q1:
            return h0 + (h1 - h0) * (gpm - q0) / (q1 - q0)
    (q0, h0), (q1, h1) = (pts[0], pts[1]) if gpm < pts[0][0] else (pts[-2], pts[-1])
    return h0 + (h1 - h0) * (gpm - q0) / (q1 - q0)


def system_head_ft(gpm: float, gpm_design: float, head_design_ft: float, static_ft: float = 0.0) -> float:
    """System curve H = static + (H_design - static) (Q / Q_design)^2 (ASHRAE HVAC Systems Ch. 44, "system
    curve"; friction varies with the square of flow). Closed loops have static_ft = 0 (control-valve/dP-setpoint
    head is modelled as part of the design head)."""
    return static_ft + (head_design_ft - static_ft) * (gpm / gpm_design) ** 2


def _intersect(curve_head, gpm_design: float, head_design_ft: float, static_ft: float, q_max: float) -> dict:
    lo, hi = 0.0, q_max
    g = lambda q: curve_head(q) - system_head_ft(q, gpm_design, head_design_ft, static_ft)
    if g(lo) <= 0:
        raise ValueError("pump shutoff head below system static head")
    if g(hi) > 0:
        raise ValueError("no intersection within the curve range; extend the curve")
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if g(mid) > 0 else (lo, mid)
    q = 0.5 * (lo + hi)
    return {"gpm": q, "head_ft": curve_head(q)}


def pump_operating_point(curve: Curve, gpm_design: float, head_design_ft: float, static_ft: float = 0.0) -> dict:
    """Intersection of a pump curve with the system curve (bisection). Returns gpm, head_ft and the
    percent of design flow (ASHRAE HVAC Systems Ch. 44 "operating point")."""
    q_max = max(q for q, _ in curve) * 1.5
    op = _intersect(lambda q: pump_head_ft(curve, q), gpm_design, head_design_ft, static_ft, q_max)
    op["pct_of_design_flow"] = 100.0 * op["gpm"] / gpm_design
    return op


def parallel_pump_head_ft(curve: Curve, n_pumps: int, gpm_total: float) -> float:
    """Combined curve of n identical pumps in parallel: each pump carries Q/n at the same head
    (ASHRAE HVAC Systems Ch. 44 "parallel pumping"; HI Engineering Data Book)."""
    return pump_head_ft(curve, gpm_total / n_pumps)


def parallel_pump_operating_point(curve: Curve, n_pumps: int, gpm_design: float, head_design_ft: float,
                                  static_ft: float = 0.0) -> dict:
    """Operating point of n identical parallel pumps on the system curve, plus the flow with one pump running
    alone (the usual N+1 check: one pump typically delivers 75-90 % of the two-pump flow because it rides out
    on its curve). Returns gpm_total, gpm_each, head_ft, one_pump_gpm, one_pump_fraction."""
    q_max = max(q for q, _ in curve) * n_pumps * 1.5
    op = _intersect(lambda q: parallel_pump_head_ft(curve, n_pumps, q), gpm_design, head_design_ft, static_ft, q_max)
    one = pump_operating_point(curve, gpm_design, head_design_ft, static_ft)
    return {"gpm_total": op["gpm"], "gpm_each": op["gpm"] / n_pumps, "head_ft": op["head_ft"], "n_pumps": n_pumps,
            "one_pump_gpm": one["gpm"], "one_pump_head_ft": one["head_ft"], "one_pump_fraction": one["gpm"] / op["gpm"]}


def select_pump(catalog: Sequence[dict], gpm: float, head_ft: float, min_margin_pct: float = 0.0,
                sg: float = 1.0, motor_eff: float = 0.90) -> dict:
    """Pick the pump from ``catalog`` (dicts with name, curve [(gpm, head_ft)], optional eff) whose curve head at
    the duty flow covers ``head_ft`` x (1 + margin) with the least brake hp (ASHRAE HVAC Systems Ch. 44: select
    near best-efficiency point; avoid oversizing). Returns the chosen entry plus head_at_gpm_ft, margin_pct,
    brake_hp, input_kW, and ``candidates`` (all that pass). Raises ValueError when none passes."""
    need = head_ft * (1 + min_margin_pct / 100.0)
    ok = []
    for p in catalog:
        h = pump_head_ft(p["curve"], gpm)
        if h >= need:
            eff = float(p.get("eff", 0.70))
            pw = _m.pump_power(gpm, h, eff, sg=sg, motor_eff=motor_eff)
            ok.append({**p, "head_at_gpm_ft": h, "margin_pct": 100.0 * (h - head_ft) / head_ft,
                       "brake_hp": pw["brake_hp"], "input_kW": pw["input_kW"]})
    if not ok:
        raise ValueError(f"no pump in catalog meets {gpm} gpm at {need:.1f} ft")
    best = min(ok, key=lambda p: p["brake_hp"])
    return {**best, "candidates": [p["name"] for p in ok]}


# --- expansion tanks ------------------------------------------------------------------------------
def water_specific_volume_ratio(T_cold_F: float, T_hot_F: float) -> float:
    """v2/v1 = rho_cold / rho_hot from the water property table in :mod:`mechanical` (40-200 F)."""
    return _m.water_properties(T_cold_F)["rho_lb_ft3"] / _m.water_properties(T_hot_F)["rho_lb_ft3"]


def expansion_tank(V_system_gal: float, T_cold_F: float, T_hot_F: float, P_fill_psig: float, P_max_psig: float,
                   alpha_per_F: float = 6.5e-6, kind: str = "diaphragm", P_atm_psia: float = 14.7) -> dict:
    """Expansion tank volume (gal), ASHRAE Handbook-HVAC Systems & Equipment Ch. 13 eqs. (1)-(3):

    acceptance = Vs [(v2/v1 - 1) - 3 alpha dT]; open tank Vt = 2 x acceptance; closed tank with air-water
    interface Vt = acceptance / [(Pa/P1) - (Pa/P2)]; diaphragm/bladder tank Vt = acceptance / [1 - P1/P2].
    P1 = fill (minimum) pressure, P2 = maximum pressure at the tank (relief setting less margin), both absolute.
    alpha = linear expansion of the pipe (steel 6.5e-6/F; copper 9.5e-6/F; 0 to ignore). The diaphragm result
    is the minimum tank volume; the acceptance volume is what the bladder must hold.
    1000 gal, 40 -> 200 F, 12/30 psig, alpha 0 -> 95.0 gal diaphragm, 172.6 closed, 76.5 open.
    """
    if P_max_psig <= P_fill_psig:
        raise ValueError("P_max_psig must exceed P_fill_psig")
    if T_hot_F <= T_cold_F:
        raise ValueError("T_hot_F must exceed T_cold_F")
    P1, P2 = P_fill_psig + P_atm_psia, P_max_psig + P_atm_psia
    expansion = water_specific_volume_ratio(T_cold_F, T_hot_F) - 1.0 - 3.0 * alpha_per_F * (T_hot_F - T_cold_F)
    acceptance = V_system_gal * expansion
    if kind == "diaphragm":
        Vt = acceptance / (1.0 - P1 / P2)
    elif kind == "closed":
        Vt = acceptance / (P_atm_psia / P1 - P_atm_psia / P2)
    elif kind == "open":
        Vt = 2.0 * acceptance
    else:
        raise ValueError("kind must be diaphragm, closed or open")
    return {"tank_gal": Vt, "acceptance_gal": acceptance, "expansion_fraction": expansion, "kind": kind,
            "P1_psia": P1, "P2_psia": P2}


# --- NPSH -----------------------------------------------------------------------------------------
def npsh_available_from_temperature(T_F: float, z_static_ft: float, h_friction_ft: float,
                                    P_atm_psia: float = 14.696, sg: float | None = None) -> float:
    """NPSHa (ft) with the vapour pressure taken at the pumped water temperature (ASHRAE Fundamentals Ch. 1
    saturation equation): (Pa - Pv) 2.31/sg + z_static - h_friction (ANSI/HI 9.6.1; ASHRAE HVAC Systems Ch. 44).
    ``z_static_ft`` is positive for liquid above the impeller, negative for a suction lift."""
    sg = (_m.water_properties(T_F)["rho_lb_ft3"] / 62.37) if sg is None else sg
    return _m.npsh_available_ft(P_atm_psia, _m._psat_psia(T_F), z_static_ft, h_friction_ft, sg=sg)


def npsh_check(npsha_ft: float, npshr_ft: float, min_margin_ratio: float = 1.1, min_margin_ft: float = 3.0) -> dict:
    """NPSH margin check per ANSI/HI 9.6.1-2017 (NPSH margin): pass when NPSHa/NPSHr >= ratio (1.1 for
    general HVAC, 1.3+ for high-energy pumps) AND NPSHa - NPSHr >= ``min_margin_ft`` (3 ft typical)."""
    ratio = npsha_ft / npshr_ft if npshr_ft > 0 else math.inf
    margin = npsha_ft - npshr_ft
    return {"ok": ratio >= min_margin_ratio and margin >= min_margin_ft, "margin_ratio": ratio, "margin_ft": margin,
            "npsha_ft": npsha_ft, "npshr_ft": npshr_ft}


# --- insulation ----------------------------------------------------------------------------------
# ASHRAE 90.1-2022 Table 6.8.3-1 "Minimum Pipe Insulation Thickness" (in), insulation conductivity
# 0.21-0.34 Btu-in/(h-ft2-F) at the rated mean temperature. Columns = nominal pipe size bands:
# < 1 in, 1 to < 1.5, 1.5 to < 4, 4 to < 8, >= 8 in. Rows = fluid operating temperature range (F).
PIPE_INSULATION_TABLE: list[tuple[float, float, tuple[float, ...]]] = [
    (350.001, math.inf, (4.5, 5.0, 5.0, 5.0, 5.0)),  # > 350 F
    (251.0, 350.0, (3.0, 4.0, 4.5, 4.5, 4.5)),
    (201.0, 250.0, (2.5, 2.5, 2.5, 3.0, 3.0)),
    (141.0, 200.0, (1.5, 1.5, 2.0, 2.0, 2.0)),
    (105.0, 140.0, (1.0, 1.0, 1.5, 1.5, 1.5)),
    (40.0, 60.0, (0.5, 0.5, 1.0, 1.0, 1.0)),         # cooling systems 40-60 F
    (-math.inf, 39.999, (0.5, 1.0, 1.0, 1.0, 1.5)),  # < 40 F
]
_SIZE_BANDS = (1.0, 1.5, 4.0, 8.0)


def pipe_insulation_thickness_in(fluid_T_F: float, nominal_in: float) -> float:
    """Minimum pipe insulation thickness (in) from ASHRAE 90.1-2022 Table 6.8.3-1 (same values as 90.1-2016/2019
    Tables 6.8.3-1/-2) for a fluid design operating temperature (F) and nominal pipe size (in). Raises for fluids
    between 60 and 105 F (not regulated) ; adjust per Table footnotes for other conductivities (eq. 6.8.3-1)."""
    col = sum(nominal_in >= b for b in _SIZE_BANDS)
    for lo, hi, row in PIPE_INSULATION_TABLE:
        if lo <= fluid_T_F <= hi:
            return row[col]
    raise ValueError(f"{fluid_T_F} F is outside the regulated ranges (<= 60 F cooling, >= 105 F heating)")


# --- flushing, treatment, glycol ----------------------------------------------------------------
def flush_plan(system_volume_gal: float, flush_gpm: float, turnovers: float = 3.0) -> dict:
    """Dynamic flush quantities: water = volume x turnovers, duration = water / flush gpm (ASHRAE Handbook-HVAC
    Applications, Water Treatment ch.; BSRIA BG 29/2021 recommends >= 3 system volumes at >= design velocity)."""
    gal = system_volume_gal * turnovers
    return {"flush_gal": gal, "duration_min": gal / flush_gpm, "turnovers": turnovers, "flush_gpm": flush_gpm}


def treatment_volumes(system_volume_gal: float, cleaner_pct_by_volume: float = 1.0, passivator_ppm: float = 0.0,
                      inhibitor_ppm: float = 0.0, chem_sg: float = 1.0) -> dict:
    """Chemical quantities for clean / passivate / inhibit of a closed loop (ASHRAE HVAC Applications, Water
    Treatment ch.; CSA/ASTM D-series guidance): cleaner dosed in % by volume, passivator and inhibitor in ppm by
    weight via :func:`mechanical.chemical_dose_gal`. drain_and_refill_gal = one system volume per step."""
    return {"cleaner_gal": system_volume_gal * cleaner_pct_by_volume / 100.0,
            "passivator_gal": _m.chemical_dose_gal(system_volume_gal, passivator_ppm, chem_sg),
            "inhibitor_gal": _m.chemical_dose_gal(system_volume_gal, inhibitor_ppm, chem_sg),
            "drain_and_refill_gal": system_volume_gal}


# ASHRAE Handbook-Fundamentals Ch. 31 (physical properties of secondary coolants), by % volume, approx. near 40 F:
# freeze point (F), cp ratio to water, specific gravity.
GLYCOL_PROPS = {
    "ethylene": {"freeze_F": {0: 32, 10: 26, 20: 16, 30: 4, 40: -12, 50: -34},
                 "cp": {0: 1.0, 10: 0.96, 20: 0.92, 30: 0.87, 40: 0.83, 50: 0.79},
                 "sg": {0: 1.0, 10: 1.015, 20: 1.03, 30: 1.045, 40: 1.06, 50: 1.075}},
    "propylene": {"freeze_F": {0: 32, 10: 26, 20: 19, 30: 8, 40: -6, 50: -27},
                  "cp": {0: 1.0, 10: 0.98, 20: 0.95, 30: 0.92, 40: 0.89, 50: 0.85},
                  "sg": {0: 1.0, 10: 1.01, 20: 1.02, 30: 1.03, 40: 1.035, 50: 1.04}},
}


def _interp_table(tab: dict[int, float], x: float) -> float:
    ks = sorted(tab)
    x = min(max(x, ks[0]), ks[-1])
    for k0, k1 in zip(ks, ks[1:]):
        if k0 <= x <= k1:
            return tab[k0] + (tab[k1] - tab[k0]) * (x - k0) / (k1 - k0)
    return tab[ks[-1]]  # pragma: no cover


def glycol_charge(system_volume_gal: float, pct_by_volume: float, glycol: str = "propylene") -> dict:
    """Glycol charge and performance corrections (ASHRAE Fundamentals Ch. 31; values interpolated from
    GLYCOL_PROPS): glycol_gal = V x %, freeze_point_F, flow_factor = 1/(cp sg) (extra flow for the same heat at
    the same dT), head_factor ~ sg x viscosity effect (approximated as (1 + 0.7 pct/100)) for pump selection."""
    if glycol not in GLYCOL_PROPS:
        raise ValueError("glycol must be ethylene or propylene")
    p = GLYCOL_PROPS[glycol]
    cp, sg = _interp_table(p["cp"], pct_by_volume), _interp_table(p["sg"], pct_by_volume)
    return {"glycol_gal": system_volume_gal * pct_by_volume / 100.0, "water_gal": system_volume_gal * (1 - pct_by_volume / 100.0),
            "freeze_point_F": _interp_table(p["freeze_F"], pct_by_volume), "cp_ratio": cp, "sg": sg,
            "flow_factor": 1.0 / (cp * sg), "head_factor": sg * (1.0 + 0.7 * pct_by_volume / 100.0), "glycol": glycol}
